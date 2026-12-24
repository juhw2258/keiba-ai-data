#!/usr/bin/env python3
"""Build the independent method's qualitative Stage 2 opponent-level table.

Workflow-triggered validation enabled for this standalone Stage 2 module.

Uses only the JRA-derived race-field and pre-race history evidence already
collected by jra_opponent_tracker.py. It does not import the legacy numeric
opponent scorer and never emits scores, averages, peaks, or rankings.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

LEVELS = ["最上位", "かなり高い", "高い", "標準", "低い", "とても低い", "評価材料不足"]
TIER_ORDER = {"DEBUT": 0, "MAIDEN": 1, "1WIN": 2, "2WIN": 3, "3WIN": 4,
              "OPEN": 5, "LISTED": 6, "G3": 7, "G2": 8, "G1": 9}
TIER_LABEL = {"DEBUT": "新馬", "MAIDEN": "未勝利", "1WIN": "1勝クラス",
              "2WIN": "2勝クラス", "3WIN": "3勝クラス", "OPEN": "オープン",
              "LISTED": "リステッド", "G3": "G3", "G2": "G2", "G1": "G1"}

def class_tier(value: object) -> str | None:
    s = str(value or "").upper().replace("Ｇ", "G").replace("Ⅰ", "I").replace("Ⅱ", "II").replace("Ⅲ", "III")
    for token, tier in ((r"G\s*(?:1|I)(?![A-Z0-9])", "G1"),
                        (r"G\s*(?:2|II)(?![A-Z0-9])", "G2"),
                        (r"G\s*(?:3|III)(?![A-Z0-9])", "G3")):
        if re.search(token, s):
            return tier
    if "リステッド" in s or re.search(r"(?<![A-Z])L(?![A-Z])", s): return "LISTED"
    if "オープン" in s or re.search(r"(?<![A-Z])OP(?![A-Z])", s): return "OPEN"
    if re.search(r"3勝クラス|3勝ク|1600万", s): return "3WIN"
    if re.search(r"2勝クラス|2勝ク|1000万", s): return "2WIN"
    if re.search(r"1勝クラス|1勝ク|500万", s): return "1WIN"
    if "未勝利" in s: return "MAIDEN"
    if "新馬" in s: return "DEBUT"
    return None

def placing(value: object) -> int | None:
    m = re.search(r"(\d+)\s*着", str(value or ""))
    if not m: m = re.fullmatch(r"\s*(\d+)\s*", str(value or ""))
    return int(m.group(1)) if m else None

def prior_achievement(field: list[dict]) -> dict:
    """Summarize only verified starts before the reference race."""
    horses = []
    for row in field:
        runs = row.get("prior_races") or []
        best_tier = -1
        graded_top3 = 0
        graded_wins = 0
        upper_wins = 0
        class_wins = 0
        readable = 0
        for run in runs:
            tier = class_tier(run.get("race_summary"))
            pos = placing(run.get("result_summary"))
            if tier is None or pos is None:
                continue
            readable += 1
            best_tier = max(best_tier, TIER_ORDER[tier])
            if tier in {"G1", "G2", "G3"} and pos <= 3: graded_top3 += 1
            if tier in {"G1", "G2", "G3"} and pos == 1: graded_wins += 1
            if TIER_ORDER[tier] >= TIER_ORDER["OPEN"] and pos == 1: upper_wins += 1
            if pos == 1: class_wins += 1
        horses.append({
            "horse_name": row.get("horse_name"),
            "finish": row.get("finish"),
            "prior_start_count": len(runs),
            "readable_prior_start_count": readable,
            "best_prior_class": next((k for k, v in TIER_ORDER.items() if v == best_tier), None),
            "prior_graded_top3_count": graded_top3,
            "prior_graded_win_count": graded_wins,
            "prior_open_or_better_win_count": upper_wins,
            "prior_win_count": class_wins,
        })
    return {
        "field_horse_count": len(field),
        "horses_with_readable_prior_results": sum(x["readable_prior_start_count"] > 0 for x in horses),
        "horses_with_prior_graded_top3": sum(x["prior_graded_top3_count"] > 0 for x in horses),
        "horses_with_prior_graded_win": sum(x["prior_graded_win_count"] > 0 for x in horses),
        "horses_with_prior_open_or_better_win": sum(x["prior_open_or_better_win_count"] > 0 for x in horses),
        "horses_with_any_prior_win": sum(x["prior_win_count"] > 0 for x in horses),
        "horses": horses,
    }

def assess(reference: dict | None) -> dict:
    if not isinstance(reference, dict):
        return {"level": "評価材料不足", "reason": "参考レースの公式結果データを取得できていない。", "evidence_status": "missing"}
    field = reference.get("field") or reference.get("runners") or []
    if not field:
        return {"level": "評価材料不足", "reason": "参考レースの出走馬一覧が確認できない。", "evidence_status": "missing"}
    evidence = prior_achievement(field)
    known = evidence["horses_with_readable_prior_results"]
    count = evidence["field_horse_count"]
    graded = evidence["horses_with_prior_graded_top3"]
    graded_wins = evidence["horses_with_prior_graded_win"]
    upper_wins = evidence["horses_with_prior_open_or_better_win"]
    any_wins = evidence["horses_with_any_prior_win"]
    tier = class_tier(reference.get("race_summary") or reference.get("race_title"))
    tier_label = TIER_LABEL.get(tier, "格情報不明")
    # Evidence-led categorical rules. Race title/class alone cannot produce
    # either of the two highest labels.
    if known == 0:
        level = "評価材料不足"
        reason = "出走馬の過去実績を確認できず、相手水準を判定できない。"
    elif graded_wins >= 2 or (graded >= 4 and graded_wins >= 1):
        level = "最上位"
        reason = f"出走馬に重賞勝ち馬が{graded_wins}頭おり、重賞3着以内実績馬も{graded}頭確認できる。"
    elif graded >= 2 or upper_wins >= 2:
        level = "かなり高い"
        reason = f"出走馬に重賞3着以内実績馬{graded}頭、オープン以上の勝ち馬{upper_wins}頭が確認できる。"
    elif graded >= 1 or upper_wins >= 1 or (any_wins >= 4 and tier and TIER_ORDER[tier] >= TIER_ORDER["2WIN"]):
        level = "高い"
        reason = f"出走馬に上級条件での実績が確認できる（重賞3着以内{graded}頭、オープン以上勝ち{upper_wins}頭）。"
    elif any_wins >= max(2, (count + 2) // 3):
        level = "標準"
        reason = f"出走馬のうち{any_wins}頭に過去の勝利実績があり、平均的な相手構成と判断できる。"
    elif any_wins == 0 and known >= max(2, (count + 1) // 2) and tier in {"DEBUT", "MAIDEN", "1WIN"}:
        level = "とても低い"
        reason = f"確認できた過去実績が乏しく、勝利実績のある馬がいない（参考レース区分: {tier_label}）。"
    elif known >= max(2, (count + 1) // 2):
        level = "低い"
        reason = f"過去実績を確認できた出走馬の中で上級条件実績が乏しく、勝利実績は{any_wins}頭。"
    else:
        level = "評価材料不足"
        reason = f"過去実績を確認できた馬が{known}/{count}頭にとどまり、相手水準の判定根拠が不足。"
    return {
        "level": level,
        "reason": reason,
        "evidence_status": "assessed",
        "reference_race_class": tier_label,
        "evidence": evidence,
        "limitations": "JRA取得データで確認できた過去実績のみ。未取得・不明項目は推測していない。",
    }

def race_url_map(payload: dict) -> dict:
    result = {}
    for race in payload.get("reference_races", []) or []:
        for key in (race.get("race_url"), race.get("url")):
            if key: result[str(key)] = race
    return result

def build(ranking: dict, opponent_data: dict) -> dict:
    references = race_url_map(opponent_data)
    races_out = []
    total_runs = 0
    missing = 0
    for race in ranking.get("races", []) or []:
        horses_out = []
        for horse in race.get("ranking", []) or []:
            runs_out = []
            for index, run in enumerate((horse.get("past_runs") or [])[:4]):
                url = run.get("race_url")
                ref = references.get(str(url)) if url else None
                assessment = assess(ref)
                if assessment["level"] == "評価材料不足": missing += 1
                total_runs += 1
                runs_out.append({
                    "past_run": ["前走", "2走前", "3走前", "4走前"][index],
                    "race_summary": run.get("race_summary"),
                    "race_url": url,
                    "opponent_level": assessment,
                })
            horses_out.append({
                "horse_number": horse.get("horse_number"),
                "horse_name": horse.get("horse_name"),
                "past_races": runs_out,
            })
        races_out.append({
            "target_race": {k: race.get(k) for k in ("date", "venue", "race_number", "race_title", "runner_count")},
            "horses": horses_out,
        })
    return {
        "schema_version": "1.0.0",
        "system": "independent_prediction_stage2_qualitative_opponent_levels",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "GitHub repository JRA official-data collector output only",
        "numeric_scores": False,
        "averages_peaks_rankings": False,
        "levels": LEVELS,
        "reference_race_count": len(references),
        "past_run_count": total_runs,
        "insufficient_evidence_count": missing,
        "races": races_out,
    }

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ranking", default="jra_provisional_ranking.json")
    parser.add_argument("--opponent-data", default="jra_opponent_data.json")
    parser.add_argument("--output", default="independent_opponent_levels.json")
    args = parser.parse_args()
    ranking = json.loads(Path(args.ranking).read_text(encoding="utf-8"))
    opponent = json.loads(Path(args.opponent_data).read_text(encoding="utf-8"))
    if not ranking.get("races"):
        raise SystemExit("工程①の暫定能力ランキングがありません。")
    result = build(ranking, opponent)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "system": result["system"],
        "target_races": len(result["races"]),
        "horses": sum(len(x["horses"]) for x in result["races"]),
        "past_runs": result["past_run_count"],
        "insufficient_evidence": result["insufficient_evidence_count"],
        "numeric_scores": False,
        "output": args.output,
    }, ensure_ascii=False))

if __name__ == "__main__":
    main()
