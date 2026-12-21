#!/usr/bin/env python3
"""Score JRA reference-race strength using grade, whole-field prior class, and follow-up."""
from __future__ import annotations
import argparse, json, re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

# Race-grade baseline is deliberately substantial: a lower-class race cannot
# outrank a graded stakes solely because its top finishers won their next starts.
GRADE_POINTS = {
    "G1": 96.0, "G2": 91.0, "G3": 86.0, "LISTED": 82.0,
    "OPEN": 78.0, "3WIN": 73.0, "2WIN": 67.0, "1WIN": 61.0,
    "MAIDEN": 55.0, "DEBUT": 52.0, "UNKNOWN": 56.0,
}

def finish_position(value):
    m = re.search(r"(\d+)着", str(value or ""))
    if not m:
        m = re.fullmatch(r"\s*(\d+)\s*", str(value or ""))
    return int(m.group(1)) if m else None

def class_tier(summary):
    s = str(summary or "").upper().replace("Ｇ", "G")
    if re.search(r"G\s*I{1,3}\b|G[ⅠⅡⅢ]", s):
        if re.search(r"G\s*I\b|G[Ⅰ]", s): return "G1"
        if re.search(r"G\s*II\b|G[Ⅱ]", s): return "G2"
        return "G3"
    if "リステッド" in s or re.search(r"\bL\b", s): return "LISTED"
    if "オープン" in s or re.search(r"\bOP\b", s): return "OPEN"
    if "3勝クラス" in s or "1600万" in s: return "3WIN"
    if "2勝クラス" in s or "1000万" in s: return "2WIN"
    if "1勝クラス" in s or "500万" in s: return "1WIN"
    if "未勝利" in s: return "MAIDEN"
    if "新馬" in s: return "DEBUT"
    return "UNKNOWN"

def prior_best_class(prior_races):
    tiers = [class_tier(x.get("race_summary", "")) for x in prior_races or []]
    return max((GRADE_POINTS[t] for t in tiers), default=GRADE_POINTS["UNKNOWN"])

def followup_points(run):
    summary = str(run.get("result_summary", ""))
    pos = finish_position(summary)
    if pos is None: return None
    base = {1: 88.0, 2: 76.0, 3: 68.0, 4: 60.0, 5: 54.0}.get(pos, 45.0 if pos <= 9 else 35.0)
    tier = class_tier(run.get("race_summary", ""))
    return min(100.0, base + max(0.0, GRADE_POINTS[tier] - 56.0) * 0.25)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", default="jra_opponent_data.json")
    p.add_argument("--source", default="jra_week_data.json")
    p.add_argument("--output", default="jra_opponent_scored.json")
    args = p.parse_args()
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    source = json.loads(Path(args.source).read_text(encoding="utf-8"))
    scored, by_horse = [], defaultdict(list)
    for race in data.get("reference_races", []):
        tier = class_tier(race.get("race_summary", ""))
        grade_score = GRADE_POINTS[tier]
        field = race.get("field", [])
        field_rows = []
        for h in field:
            best = prior_best_class(h.get("prior_races", []))
            field_rows.append({"horse_name": h.get("horse_name"), "finish": h.get("finish"),
                               "best_prior_class_points": best, "prior_race_count": len(h.get("prior_races", []))})
        # All runners contribute; missing history is neutral, never treated as proof of weakness.
        field_score = sum(x["best_prior_class_points"] for x in field_rows) / len(field_rows) if field_rows else 56.0
        top3_rows = []
        for h in race.get("top3_followup", []):
            valid = [followup_points(x) for x in h.get("next_starts", [])[:2]]
            valid = [x for x in valid if x is not None]
            follow = valid[0] if valid else None
            top3_rows.append({"horse_name": h.get("horse_name"), "finish": h.get("finish"),
                              "followup_points": follow,
                              "evidence": h.get("next_starts", [])[:2]})
        vals = [x["followup_points"] for x in top3_rows if x["followup_points"] is not None]
        follow_score = sum(vals) / len(vals) if vals else grade_score
        # Blend official grade, full-field prior class profile, and top-three next-start evidence.
        raw = 0.45 * grade_score + 0.35 * field_score + 0.20 * follow_score
        # A high-grade race keeps a meaningful floor; next-start noise cannot erase its class.
        score = round(max(raw, grade_score - 6.0), 1)
        coverage = len(vals) / 3
        scored_race = {
            "race_url": race.get("race_url"), "race_summary": race.get("race_summary"),
            "race_date": race.get("race_date"), "grade_tier": tier,
            "grade_points": grade_score, "field_size": len(field_rows),
            "field_quality_points": round(field_score, 1), "field_evidence": field_rows,
            "top3_followup": top3_rows, "followup_coverage": round(coverage, 3),
            "followup_points": round(follow_score, 1), "strength_score": score,
            "strength_band": "最上位" if score >= 88 else "上位" if score >= 78 else "やや上位" if score >= 68 else "標準" if score >= 56 else "低め",
            "evidence_count": len(vals),
        }
        scored.append(scored_race)
        for app in race.get("appearances_in_target_field", []):
            name, number = app.get("horse_name"), app.get("horse_number")
            if name:
                by_horse[(name, number)].append({"race_summary": race.get("race_summary"),
                    "grade_tier": tier, "grade_points": grade_score,
                    "field_quality_points": round(field_score, 1),
                    "followup_points": round(follow_score, 1), "strength_score": score,
                    "strength_band": scored_race["strength_band"]})
    horses = []
    for (name, number), rows in by_horse.items():
        scores = [x["strength_score"] for x in rows]
        horses.append({"horse_name": name, "horse_number": number,
            "reference_race_count": len(rows),
            "opponent_level_average": round(sum(scores)/len(scores), 1),
            "opponent_level_peak": round(max(scores), 1), "reference_races": rows})
    horses.sort(key=lambda x: (x["opponent_level_average"], x["opponent_level_peak"]), reverse=True)
    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official website; race grade, full-field prior class records, top-three follow-up",
        "scoring_version": "0.2",
        "target_date": source.get("requested_date"),
        "target_runner_entries": source.get("runner_entries", 0),
        "unique_reference_races": len(scored),
        "reference_races_with_followup_evidence": sum(x["evidence_count"] > 0 for x in scored),
        "reference_races_without_followup_evidence": sum(x["evidence_count"] == 0 for x in scored),
        "horse_count_with_reference_scores": len(horses),
        "reference_races": scored, "horses": horses,
        "scoring_weights": {"race_grade": 0.45, "whole_field_prior_class": 0.35, "top3_followup": 0.20},
        "limitations": [
            "レース格を基礎点として先に反映し、次走成績だけで重賞評価が逆転しない下限を設定。",
            "出走全馬の過去最高クラス実績をメンバー構成点に反映。過去履歴がない馬は中立点。",
            "上位3頭の次走成績は補助材料。次走がない場合は重賞格を下げず、中立扱い。",
            "ラップ・展開・馬場・着差の詳細補正は未統合。能力ランキングの過去走100点評価とは別指標。",
        ],
    }
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"scoring_version": output["scoring_version"],
        "unique_reference_races": len(scored), "horse_count": len(horses),
        "full_field_races": sum(bool(x.get("field")) for x in data.get("reference_races", [])),
        "output": args.output}, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
