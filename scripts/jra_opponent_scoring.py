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
    if re.search(r"G\s*(?:1|I)\b|GⅠ", s): return "G1"
    if re.search(r"G\s*(?:2|II)\b|GⅡ", s): return "G2"
    if re.search(r"G\s*(?:3|III)\b|GⅢ", s): return "G3"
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
    """Score a later career result by class first, then placing."""
    pos = finish_position(run.get("result_summary", ""))
    if pos is None:
        return None
    tier = class_tier(run.get("race_summary", ""))
    class_base = GRADE_POINTS[tier]
    placing_bonus = {1: 8.0, 2: 4.0, 3: 1.0, 4: -3.0, 5: -6.0}.get(pos, -12.0)
    return max(20.0, min(100.0, class_base + placing_bonus))

def best_career_result(horse):
    career = horse.get("subsequent_career_results") or horse.get("next_starts", [])
    scored = [(followup_points(run), run) for run in career]
    scored = [(points, run) for points, run in scored if points is not None]
    if not scored:
        return None, None
    points, run = max(scored, key=lambda item: item[0])
    return points, run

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
        finish_weights = {1: 1.00, 2: 0.90, 3: 0.80}
        weighted_followups = []
        for h in race.get("top3_followup", []):
            career_score, best_result = best_career_result(h)
            next_scores = [followup_points(x) for x in h.get("next_starts", [])]
            next_scores = [x for x in next_scores if x is not None]
            pos = finish_position(h.get("finish"))
            weight = finish_weights.get(pos, 0.8)
            if career_score is not None:
                weighted_followups.append((career_score, weight))
            top3_rows.append({
                "horse_name": h.get("horse_name"), "finish": h.get("finish"),
                "career_best_points": career_score, "best_subsequent_result": best_result,
                "next_start_points": next_scores[0] if next_scores else None,
                "career_result_count": len(h.get("subsequent_career_results", [])),
                "evidence": h.get("subsequent_career_results", h.get("next_starts", [])),
            })
        follow_score = (
            sum(points * weight for points, weight in weighted_followups) /
            sum(weight for _, weight in weighted_followups)
            if weighted_followups else grade_score
        )
        vals = [x["career_best_points"] for x in top3_rows if x["career_best_points"] is not None]
        # Later G1/G2/G3 achievements by the original top-three finishers
        # are strong evidence of the reference race's actual depth.
        raw = 0.40 * grade_score + 0.25 * field_score + 0.35 * follow_score
        score = round(max(raw, grade_score - 5.0), 1)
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
        "scoring_version": "0.3",
        "target_date": source.get("requested_date"),
        "target_runner_entries": source.get("runner_entries", 0),
        "unique_reference_races": len(scored),
        "reference_races_with_followup_evidence": sum(x["evidence_count"] > 0 for x in scored),
        "reference_races_without_followup_evidence": sum(x["evidence_count"] == 0 for x in scored),
        "horse_count_with_reference_scores": len(horses),
        "reference_races": scored, "horses": horses,
        "scoring_weights": {"race_grade": 0.40, "whole_field_prior_class": 0.25, "top3_career_achievements": 0.35},
        "limitations": [
            "レース格を基礎点として先に反映し、次走成績だけで重賞評価が逆転しない下限を設定。",
            "出走全馬の過去最高クラス実績をメンバー構成点に反映。過去履歴がない馬は中立点。",
            "上位3頭は次走だけでなく、その後の全キャリア成績を追跡。後年のG1勝利などを強いレース水準の証拠として反映。",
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
