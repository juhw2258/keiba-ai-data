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
    if immutable.get("recalculated") is not False or immutable.get("source_file") != "jra_provisional_ranking.json":
        fail("Stage1の不変性メタデータが不正")
    if any(any(str(key).startswith("workout_") for key in row) for row in source_rows):
        fail("Stage1 ranking_rows に調教項目が混入しています")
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
    lines=["# 新オークスAI 最終予想","",f"- レース: {final['race_key']}",
           f"- レース自信度: {s11.get('race_confidence_grade','保留')}",
           f"- ペース・レース形状: {s11.get('race_shape','未記載')}","",
           "## 軸","",role_text(s11.get("axis")),"",
           "## 期待値S","",role_text(s11.get("expected_value_s")),"",
           "## 単勝評価","",role_text(s11.get("win_bet")),"",
           "## 能力ランキング（Stage1機械生成・変更なし）","",
           "|順位|馬番|馬名|能力点|","|---:|---:|---|---:|"]
    for row in stage1:
        lines.append(f"|{row.get('rank','')}|{row.get('horse_number','')}|{row.get('horse_name','')}|{row.get('score','')}|")
    lines += ["","## 調教ランキング（Stage9・独立評価）","",
              "|順位|馬番|馬名|調教点|信頼度|根拠状態|","|---:|---:|---|---:|---:|---|"]
    for row in workout_rows:
        lines.append(f"|{row.get('rank','')}|{row.get('horse_number','')}|{row.get('horse_name','')}|{row.get('score','')}|{row.get('confidence','')}|{row.get('evidence_status','')}|")
    lines += ["","## ピコ型","",role_text(s11.get("pico")),"",
              "## 穴S","",role_text(s11.get("hole_s")),"",
              
              f"- レース自信度: {s11.get('race_confidence_grade','保留')}",
              f"- 紐{len(s11.get('secondary') or [])}頭",
              "",
              "## 12 最終印（実際の購入順）",""]
    for i,no in enumerate(s12["purchase_order"],1):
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
    lines += ["","## 一変大穴","",role_text(s11.get("one_change_longshot")),"",
              "## 結論","",s12["conclusion"],"","## 買いライン","",
              ", ".join(map(str,s12.get("buy_line",[]))) or "該当なし","",
              "## 最終チェック","",
              f"- 全出走馬を購入順に1回ずつ掲載: {'OK' if s12.get('all_runners_included') else 'NG'}",
              f"- 購入上限6頭以内: {'OK' if s12['buy_cutoff_after'] <= 6 else 'NG'}",
              "- Stage1能力点・順位: 機械生成値をそのまま保持（再計算なし）",
              "- 調教評価: Stage1から分離してStage9に独立表示",
              "- Stage10〜12: 全頭照合・購入順・購入上限を検証済み",
              "- 有料API: 不使用"]
    Path(a.report).write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(json.dumps({"status":"finalized","race_key":final["race_key"],
                      "runner_count":len(s12["purchase_order"]),
                      "buy_count":s12["buy_cutoff_after"],
                      "outputs":[a.output,a.report]},ensure_ascii=False))
if __name__=="__main__": main()
