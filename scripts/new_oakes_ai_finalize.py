#!/usr/bin/env python3
"""Validate ChatGPT stages 10-12 against the immutable machine handoff and emit final artifacts."""
from __future__ import annotations
import argparse, json
from datetime import datetime, timezone
from pathlib import Path

ROLE_LIMITS = {"axis": (2, 4), "expected_value_s": (0, 1), "hole_s": (0, 1),
               "one_change_longshot": (0, 1), "pico": (0, 5), "secondary": (0, 6)}
ROLE_TAGS = {"軸", "期待値S", "穴S", "一変大穴", "ピコ"}

def fail(message: str) -> None:
    raise SystemExit("VALIDATION_ERROR: " + message)

def validate(payload: dict) -> tuple[dict, dict, dict]:
    packet = payload.get("source_packet")
    decision = payload.get("decision")
    if not isinstance(packet, dict) or not isinstance(decision, dict):
        fail("source_packet と decision が必要です")
    races = packet.get("races") or []
    if len(races) != 1:
        fail("source_packet は対象レース1件である必要があります")
    race = races[0]
    immutable = race.get("stage1_immutable") or {}
    source_rows = immutable.get("ranking_rows") or []
    source_numbers = [str(r.get("horse_number")) for r in source_rows]
    if not source_numbers or len(source_numbers) != len(set(source_numbers)):
        fail("機械生成Stage1の馬番が空または重複")
    if immutable.get("system_generated") is not True or immutable.get("recalculated") is not False or immutable.get("source_file") != "jra_provisional_ranking.json":
        fail("Stage1はjra_provisional_ranking.jsonのシステム生成結果である必要があります")
    if immutable.get("field_ranked_count") != len(source_rows):
        fail("Stage1のシステム生成全頭数メタデータが一致しません")
    if any(any(str(key).startswith("workout_") for key in row) for row in source_rows):
        fail("Stage1 ranking_rows に調教項目が混入しています")
    source_by_no = {str(row.get("horse_number")): row for row in source_rows}
    ability_rows = immutable.get("ability_ranking") or []
    ability_numbers = [str(row.get("horse_number")) for row in ability_rows]
    if len(ability_rows) != len(source_rows) or set(ability_numbers) != set(source_numbers) or len(set(ability_numbers)) != len(source_numbers):
        fail("①能力ランキングはシステム生成の全出走馬を一度ずつ含める必要があります")
    for row in ability_rows:
        source = source_by_no[str(row.get("horse_number"))]
        if row.get("rank") != source.get("stage1_rank") or row.get("score") != source.get("stage1_score"):
            fail("①能力ランキングの順位・能力点がシステム生成結果と一致しません")
    if sorted(row.get("rank") for row in ability_rows) != list(range(1, len(source_rows) + 1)):
        fail("①能力ランキングのシステム生成順位が不完全です")
    expected_key = race.get("race", {}).get("race_key")
    if decision.get("race_key") != expected_key:
        fail("race_key がhandoffと一致しない")
    timing = decision.get("pipeline_timing") or {}
    packet_timing = packet.get("pipeline_timing") or {}
    for key in ("started_at_utc", "machine_handoff_created_at_utc"):
        if timing.get(key) != packet_timing.get(key):
            fail(f"pipeline_timing.{key} がhandoffと一致しない")
    try:
        completed = datetime.fromisoformat(str(timing.get("assistant_judgment_completed_at_utc", "")).replace("Z","+00:00"))
        if completed.tzinfo is None:
            fail("assistant_judgment_completed_at_utc にタイムゾーンがありません")
    except ValueError:
        fail("assistant_judgment_completed_at_utc がISO-8601日時ではない")
    stage10 = decision.get("stage10") or {}
    integrated = stage10.get("integrated_ranking") or []
    integrated_numbers = [str(r.get("horse_number")) for r in integrated]
    if len(integrated_numbers) != len(source_numbers) or set(integrated_numbers) != set(source_numbers) or len(set(integrated_numbers)) != len(source_numbers):
        fail("Stage10は全出走馬を重複なく1回ずつ含める必要があります")
    if any(not isinstance(r.get("rank"), int) or not isinstance(r.get("score"), (int,float)) or not str(r.get("reason","")).strip() for r in integrated):
        fail("Stage10のrank/score/reasonが未入力")
    ranks = [r["rank"] for r in integrated]
    if sorted(ranks) != list(range(1, len(source_numbers)+1)):
        fail("Stage10順位が1位から全頭分そろっていない")
    stage11 = decision.get("stage11") or {}
    for role, (minimum, maximum) in ROLE_LIMITS.items():
        values = stage11.get(role)
        if role == "expected_value_s":
            count = 0 if values in (None, "", []) else 1
        elif role == "hole_s":
            count = 0 if values in (None, "", []) else 1
        elif role == "one_change_longshot":
            count = 0 if values in (None, "", []) else 1
        elif role == "axis":
            count = len(values or [])
        else:
            count = len(values or [])
        if count < minimum or count > maximum:
            fail(f"Stage11 {role} の頭数が上限/下限外")
        selected = values if isinstance(values, list) else ([] if values in (None,"") else [values])
        if any(str(v) not in source_numbers for v in selected):
            fail(f"Stage11 {role} に出走馬以外の馬番")
    stage12 = decision.get("stage12") or {}
    order = [str(x) for x in (stage12.get("purchase_order") or [])]
    expected_integrated_order = [
        str(row.get("horse_number"))
        for row in sorted(integrated, key=lambda row: row["rank"])
    ]
    if len(order) != len(source_numbers) or len(set(order)) != len(order) or set(order) != set(source_numbers):
        fail("Stage12 purchase_order は全出走馬を重複なく1回ずつ含める必要があります")
    cutoff = stage12.get("buy_cutoff_after")
    if not isinstance(cutoff, int) or cutoff < 0 or cutoff > min(6, len(source_numbers)):
        fail("buy_cutoff_after は0〜6頭")
    purchased = set(order[:cutoff])
    expected_nonpurchase_order = [str(row.get("horse_number")) for row in sorted(integrated, key=lambda row: row["rank"]) if str(row.get("horse_number")) not in purchased]
    if order[cutoff:] != expected_nonpurchase_order:
        fail("購入対象外はStage10総合評価順で並べる必要があります")
    marks = stage12.get("marks") or {}
    if set(marks) != set(source_numbers):
        fail("marks は全出走馬分が必要です")
    if any(mark not in {"◎", "○", "▲", "△", "☆", "消", ""} for mark in marks.values()):
        fail("marks に許可されていない印があります")
    buy_line = [str(x) for x in (stage12.get("buy_line") or [])]
    if buy_line != order[:cutoff]:
        fail("buy_line はpurchase_orderの購入上位と一致する必要があります")
    if not isinstance(stage12.get("all_runners_included"), bool) or stage12["all_runners_included"] is not True:
        fail("all_runners_included=true が必要です")
    if not str(stage11.get("integrated_assessment","")).strip() or not str(stage12.get("conclusion","")).strip():
        fail("総合評価または結論が未入力")
    required_reason_keys = ("axis", "expected_value_s", "win_bet", "hole_s",
                            "one_change_longshot", "pico", "secondary")
    reasons = stage11.get("selection_reasons") or {}
    if any(not str(reasons.get(key, "")).strip() for key in required_reason_keys):
        fail("⑪の軸・期待値S・単勝・穴S・一変大穴・ピコ・紐の選定理由をすべて記載してください")
    if not str(stage11.get("race_confidence_grade", "")).strip() or not str(stage11.get("race_shape", "")).strip():
        fail("レース自信度またはペース判断が未入力")
    # Keep the system-produced Stage 1 payload byte-for-byte equivalent in the final artifact.
    final = {
        "schema_version": "1.0.0",
        "framework": "新オークスAI",
        "race_key": expected_key,
        "stage1_immutable": immutable,
        "machine_stages_2_to_9": race.get("stages_2_to_9", []),
        "machine_context_stage10": race.get("machine_context_stage10", {}),
        "chatgpt_decision_stages_10_to_12": decision,
        "validation": {"passed": True, "validated_at_utc": datetime.now(timezone.utc).isoformat(),
                       "stage1_recalculated": False, "all_runners_included": True},
        "paid_api_used": False,
    }
    return final, race, decision

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--input", default="data/new_oakes_ai_decision.json")
    p.add_argument("--output", default="new_oakes_ai_final.json")
    p.add_argument("--report", default="new_oakes_ai_final_report.md")
    a=p.parse_args()
    payload=json.loads(Path(a.input).read_text(encoding="utf-8"))
    final,race,decision=validate(payload)
    Path(a.output).write_text(json.dumps(final,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    s11=decision["stage11"]; s12=decision["stage12"]
    stage1 = final["stage1_immutable"].get("ability_ranking", [])
    source_rows = final["stage1_immutable"].get("ranking_rows", [])
    horse_names = {str(row.get("horse_number")): str(row.get("horse_name") or "馬名未取得") for row in source_rows}
    role_tags = {
        "軸": [str(x) for x in (s11.get("axis") or [])],
        "期待値S": [str(s11.get("expected_value_s"))] if s11.get("expected_value_s") not in (None, "", []) else [],
        "穴S": [str(s11.get("hole_s"))] if s11.get("hole_s") not in (None, "", []) else [],
        "一変大穴": [str(s11.get("one_change_longshot"))] if s11.get("one_change_longshot") not in (None, "", []) else [],
        "ピコ": [str(x) for x in (s11.get("pico") or [])],
    }
    stage9 = next((item for item in final["machine_stages_2_to_9"] if item.get("stage") == 9), {})
    workout_rows = stage9.get("ranking", [])
    def role_text(value):
        if value in (None, "", []):
            return "該当なし"
        if isinstance(value, list):
            return ", ".join(map(str, value))
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False)
        return str(value)
    stages = {int(item.get("stage")): item for item in final.get("machine_stages_2_to_9", []) if item.get("stage") is not None}
    s2, s3, s4, s5, s6, s7, s8, s9 = (stages.get(n, {}) for n in range(2, 10))
    integrated = sorted(decision["stage10"]["integrated_ranking"], key=lambda row: row["rank"])
    ability_by_no = {str(row.get("horse_number")): row for row in stage1}
    opponent_rows = s8.get("ranking") or []
    workout_rows = s9.get("ranking") or []
    probability_rows = {str(row.get("horse_number")): row for row in (s5.get("probabilities") or [])}
    ev_rows = s6.get("ranking") or []
    win_rows = {str(row.get("horse_number")): row for row in (s7.get("assessments") or [])}
    race = race or {}
    race_meta = race.get("race") or {}
    race_name = " ".join(str(race_meta.get(k) or "") for k in ("date", "venue", "race_number", "race_title")).strip()
    lines = [
        "# 新オークスAI 最終予想", "", f"- レース: {race_name or final['race_key']}",
        "", "## 1 レース自信度",
        f"- {s11.get('race_confidence_grade','保留')}",
        "", "## 2 ペース",
        f"- 判定: {s11.get('race_shape','未記載')}",
        f"- 展開根拠: {json.dumps(s2.get('pace_forecast', {}), ensure_ascii=False)}",
        f"- 馬場・コース根拠: {s3.get('day_bias_note','未取得')} / 当日バイアス状態: {s3.get('day_bias_status','未取得')}",
        "", "## 3 軸", role_text(s11.get("axis")), "",
        "## 4 期待値S", role_text(s11.get("expected_value_s")), "",
        "## 5 単勝評価・勝率・3着以内率・期待値ランキング",
        f"- 単勝評価: {role_text(s11.get('win_bet'))}",
        f"- 勝率モデル: {s5.get('probability_model','未記載')} / 校正済み: {'はい' if s5.get('probability_calibrated') else 'いいえ'}",
        "", "|期待値順位|馬番|馬名|単勝オッズ|勝率|3着以内率|期待値|単勝判定|",
        "|---:|---:|---|---:|---:|---:|---:|---|",
    ]
    for item in ev_rows:
        no = str(item.get("horse_number"))
        prob = probability_rows.get(no, {})
        win = win_rows.get(no, {})
        lines.append(
            f"|{item.get('rank') if item.get('rank') is not None else '未算出'}|{no}|{item.get('horse_name') or horse_names.get(no,'馬名未取得')}|"
            f"{item.get('odds') if item.get('odds') is not None else '未取得'}|"
            f"{prob.get('win_probability') if prob.get('win_probability') is not None else '未算出'}|"
            f"{prob.get('top3_probability') if prob.get('top3_probability') is not None else '未算出'}|"
            f"{item.get('expected_value') if item.get('expected_value') is not None else '未算出'}|"
            f"{win.get('assessment','不可')}|"
        )
    lines += [
        "", "## 6 能力ランキング（①不変）",
        "|能力順位|馬番|馬名|能力点|過去走最高点|過去走平均点|直近点|安定感|成長傾向|",
        "|---:|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    ranking_by_no = {str(row.get("horse_number")): row for row in source_rows}
    for row in stage1:
        no = str(row.get("horse_number"))
        src = ranking_by_no.get(no, {})
        lines.append(
            f"|{row.get('rank','')}|{no}|{row.get('horse_name') or horse_names.get(no,'馬名未取得')}|"
            f"{row.get('score') if row.get('score') is not None else '未採点'}|"
            f"{src.get('past_run_peak','未取得')}|{src.get('past_run_average','未取得')}|"
            f"{src.get('recent_score',src.get('past_run_latest','未取得'))}|"
            f"{src.get('past_run_consistency','未取得')}|{src.get('trend',src.get('past_run_trend','未取得'))}|"
        )
    lines += [
        "", "### ⑩ 能力と今回条件の総合評価ランキング（①とは別順位）",
        "|総合順位|馬番|馬名|総合点|評価理由|",
        "|---:|---:|---|---:|---|",
    ]
    for row in integrated:
        no = str(row.get("horse_number"))
        lines.append(
            f"|{row.get('rank')}|{no}|{horse_names.get(no,'馬名未取得')}|"
            f"{row.get('score') if row.get('score') is not None else '未算出'}|{row.get('reason','根拠未記載')}|"
        )
    reference_rows = s4.get("per_horse") or []
    if reference_rows:
        lines += ["", "### ④ 参考レース再確認（過去走・最高点・平均点・安定性）",
                  "|馬番|馬名|参考レース数|採点数|最高点|平均点|直近|成長傾向|再確認|不足根拠|",
                  "|---:|---|---:|---:|---:|---:|---:|---:|---|---|"]
        for row in reference_rows:
            missing = "・".join(row.get("missing_evidence") or []) or "なし"
            lines.append(
                f"|{row.get('horse_number')}|{row.get('horse_name','馬名未取得')}|"
                f"{row.get('reference_race_count','-')}|{row.get('scored_run_count','-')}|"
                f"{row.get('peak') if row.get('peak') is not None else '未取得'}|"
                f"{row.get('average') if row.get('average') is not None else '未取得'}|"
                f"{row.get('recent') if row.get('recent') is not None else '未取得'}|"
                f"{row.get('trend') if row.get('trend') is not None else '未取得'}|"
                f"{'完了' if row.get('reference_review_complete') else '部分'}|{missing}|"
            )
    lines += [
        "", "### ⑧ 過去対戦レベルランキング（①への二重加算なし）",
        "|順位|馬番|馬名|対戦レベル点|水準|最高点|根拠状態|",
        "|---:|---:|---|---:|---|---:|---|",
    ]
    for row in opponent_rows:
        lines.append(
            f"|{row.get('rank') if row.get('rank') is not None else '未評価'}|{row.get('horse_number')}|{row.get('horse_name') or '馬名未取得'}|"
            f"{row.get('score') if row.get('score') is not None else '未評価'}|{row.get('opponent_level_grade','未評価')}|"
            f"{row.get('opponent_level_peak') if row.get('opponent_level_peak') is not None else '未取得'}|{row.get('evidence_status','未取得')}|"
        )
    lines += [
        "", "## 7 調教ランキング（①から分離・二重加算なし）",
        "|順位|馬番|馬名|調教点|信頼度|根拠状態|",
        "|---:|---:|---|---:|---:|---|",
    ]
    for row in workout_rows:
        lines.append(
            f"|{row.get('rank') if row.get('rank') is not None else '未評価'}|{row.get('horse_number')}|{row.get('horse_name') or '馬名未取得'}|"
            f"{row.get('score') if row.get('score') is not None else '未評価'}|{row.get('confidence') if row.get('confidence') is not None else '未取得'}|{row.get('evidence_status','未取得')}|"
        )
    lines += [
        "", "## 8 ピコ型", role_text(s11.get("pico")), "",
        "## 9 穴S", role_text(s11.get("hole_s")), "",
        f"- レース自信度: {s11.get('race_confidence_grade','保留')}",
        f"- 紐{len(s11.get('secondary') or [])}頭", "",
        "## 12 最終印（実際の購入順）", "",
    ]
    for i, no in enumerate(s12["purchase_order"], 1):
        tags = [tag for tag, horses in role_tags.items() if no in horses]
        mark = str((s12.get("marks") or {}).get(no) or "")
        horse_text = f"{mark} {no} {horse_names.get(no, '馬名未取得')}".strip()
        if tags:
            horse_text += "（" + "・".join(tags) + "）"
        if i <= s12["buy_cutoff_after"]:
            lines.append(f"<u>{horse_text}</u>")
        else:
            if i == s12["buy_cutoff_after"] + 1:
                lines += ["", "────────────", ""]
            lines.append(horse_text)
    reasons = s11.get("selection_reasons") or {}
    reason_labels = [
        ("axis", "軸"), ("expected_value_s", "期待値S"), ("win_bet", "単勝評価"),
        ("hole_s", "穴S"), ("one_change_longshot", "一変大穴"),
        ("pico", "ピコ"), ("secondary", "紐"),
    ]
    lines += ["", "## 11 結論", s12["conclusion"], "",
              f"- 総合評価: {s11.get('integrated_assessment','未記載')}", "",
              "### 役割ごとの選定理由"]
    for key, label in reason_labels:
        lines.append(f"- {label}: {reasons.get(key, '理由未記載')}")
    lines += ["", "## 12 買いライン", ""]
    buy_numbers = s12.get("buy_line", [])
    lines.append(", ".join(f"{no} {horse_names.get(no,'馬名未取得')}" for no in buy_numbers) or "該当なし")
    lines += ["", "## 13 最終チェック", ""]
    for n in range(2, 10):
        item = stages.get(n, {})
        lines.append(f"- ②〜⑨ {item.get('name',f'工程{n}')}: {item.get('status','未取得')}")
    lines += [
        f"- ⑩ 総合評価: 完了（全{len(integrated)}頭・独立順位）",
        "- ⑪ 役割選定: 完了（理由欄を確認）",
        f"- ⑫ 最終予想: 完了（全{len(s12['purchase_order'])}頭を1回ずつ掲載）",
        f"- 購入頭数: {s12['buy_cutoff_after']}頭 / 上限6頭",
        f"- 買いラインと下線付き購入馬: {'一致' if buy_numbers == s12['purchase_order'][:s12['buy_cutoff_after']] else '不一致'}",
        "- Stage1能力点・順位: 機械生成値を保持（再計算なし）",
        "- 調教点: Stage1に混入なし・Stage9で独立表示",
        "- 過去対戦レベル: Stage8で独立表示・二重加算なし",
        "- 有料API: 不使用",
    ]
    Path(a.report).write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(json.dumps({"status":"finalized","race_key":final["race_key"],
                      "runner_count":len(s12["purchase_order"]),
                      "buy_count":s12["buy_cutoff_after"],
                      "outputs":[a.output,a.report]},ensure_ascii=False))
if __name__=="__main__": main()
