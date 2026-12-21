#!/usr/bin/env python3
"""Score the actual strength of JRA reference races and feed it to each runner.

The score separates race quality from an individual horse's performance.
All values are evidence-based 0-100 estimates; missing evidence is neutral,
and coverage is always reported separately.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

# Class strength is an input, not the final answer. These values are normalized
# to a 0-100 scale and contribute only 15% of the total race score.
CLASS_POINTS = {
    "G1": 100.0, "G2": 92.0, "G3": 84.0, "LISTED": 76.0,
    "OPEN": 70.0, "3WIN": 64.0, "2WIN": 58.0, "1WIN": 52.0,
    "MAIDEN": 46.0, "DEBUT": 42.0, "UNKNOWN": 50.0,
}
GRADE_WEIGHT = 0.15
FIELD_PRE_WEIGHT = 0.25
TOP3_CAREER_WEIGHT = 0.30
FIELD_CAREER_WEIGHT = 0.20
RACE_CONTENT_WEIGHT = 0.10


def class_tier(summary: str) -> str:
    s = str(summary or "").upper().replace("Ｇ", "G").replace("Ⅰ", "I").replace("Ⅱ", "II").replace("Ⅲ", "III")
    # Match explicit grade tokens without confusing G1 with race numbers.
    if re.search(r"G\s*(?:1|I)(?![A-Z0-9])", s): return "G1"
    if re.search(r"G\s*(?:2|II)(?![A-Z0-9])", s): return "G2"
    if re.search(r"G\s*(?:3|III)(?![A-Z0-9])", s): return "G3"
    if "リステッド" in s or re.search(r"(?<![A-Z])L(?![A-Z])", s): return "LISTED"
    if "オープン" in s or re.search(r"(?<![A-Z])OP(?![A-Z])", s): return "OPEN"
    if "3勝クラス" in s or "1600万" in s: return "3WIN"
    if "2勝クラス" in s or "1000万" in s: return "2WIN"
    if "1勝クラス" in s or "500万" in s: return "1WIN"
    if "未勝利" in s: return "MAIDEN"
    if "新馬" in s: return "DEBUT"
    return "UNKNOWN"


def finish_position(value) -> int | None:
    s = str(value or "")
    m = re.search(r"(\d+)\s*着", s)
    if not m:
        m = re.fullmatch(r"\s*(\d+)\s*", s)
    return int(m.group(1)) if m else None


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, float(value)))


def performance_points(run: dict) -> float | None:
    """Later result quality: class is primary, placing differentiates achievement."""
    pos = finish_position(run.get("result_summary", ""))
    if pos is None:
        return None
    base = CLASS_POINTS[class_tier(run.get("race_summary", ""))]
    placing = {1: 10.0, 2: 7.0, 3: 4.0, 4: 1.0, 5: -1.0}.get(pos, -7.0)
    return round(clamp(base + placing), 1)


def best_performance(runs: list[dict] | None) -> tuple[float | None, dict | None]:
    scored = [(performance_points(x), x) for x in (runs or [])]
    scored = [(p, r) for p, r in scored if p is not None]
    if not scored:
        return None, None
    return max(scored, key=lambda x: (x[0], str(x[1].get("date", ""))))


def weighted_average(rows: list[tuple[float, float]], neutral: float = 50.0) -> tuple[float, int]:
    if not rows:
        return neutral, 0
    return sum(v * w for v, w in rows) / sum(w for _, w in rows), len(rows)


def race_content_points(race: dict) -> tuple[float, list[str]]:
    """Use only actual parsed race-content evidence; do not invent lap/pace data."""
    evidence = []
    # Current JRA result parser provides placings and horse rows, but not verified
    # sectional laps or pace classification. Keep a neutral score until those
    # fields are explicitly parsed and validated.
    if race.get("lap_data") or race.get("pace_classification"):
        evidence.append("verified_lap_or_pace_data")
        # Reserved for a later calibrated pace/lap evaluator.
        return 50.0, evidence
    if race.get("margin_data"):
        evidence.append("verified_margin_data")
        return 50.0, evidence
    return 50.0, evidence


def score_reference_race(race: dict) -> dict:
    tier = class_tier(race.get("race_summary", ""))
    grade_value = CLASS_POINTS[tier]

    field = race.get("field", []) or []
    field_pre_rows = []
    for horse in field:
        prior_best, prior_run = best_performance(horse.get("prior_races", []))
        # A runner with no usable prior record is neutral, not automatically weak.
        value = prior_best if prior_best is not None else 50.0
        field_pre_rows.append({
            "horse_name": horse.get("horse_name"),
            "finish": finish_position(horse.get("finish")),
            "prior_best_points": prior_best,
            "prior_best_race": prior_run,
            "prior_race_count": len(horse.get("prior_races", [])),
            "evidence_status": "found" if prior_best is not None else "insufficient_history",
            "_value": value,
        })
    field_pre_score, field_pre_coverage = weighted_average(
        [(x["_value"], 1.0) for x in field_pre_rows]
    )

    top3 = race.get("top3_followup", []) or []
    top3_values = []
    top3_rows = []
    finish_weights = {1: 1.0, 2: 0.9, 3: 0.8}
    for horse in top3:
        career = horse.get("subsequent_career_results") or horse.get("next_starts", [])
        best, best_run = best_performance(career)
        pos = finish_position(horse.get("finish"))
        weight = finish_weights.get(pos, 0.8)
        top3_values.append((best if best is not None else 50.0, weight))
        top3_rows.append({
            "horse_name": horse.get("horse_name"), "finish": pos,
            "career_best_points": best, "best_subsequent_result": best_run,
            "career_result_count": len(career),
            "evidence_status": "found" if best is not None else horse.get("next_start_status", "insufficient_history"),
        })
    top3_score, top3_coverage = weighted_average(top3_values)

    # Career depth among 4th place and lower: the race is stronger when later
    # success is spread through the field, not concentrated in one star.
    lower_rows = []
    for horse in field:
        pos = finish_position(horse.get("finish"))
        if pos is None or pos <= 3:
            continue
        career = horse.get("subsequent_career_results", [])
        best, best_run = best_performance(career)
        weight = 1.0 / (1.0 + max(0, pos - 4) * 0.08)
        lower_rows.append({
            "horse_name": horse.get("horse_name"), "finish": pos,
            "career_best_points": best, "best_subsequent_result": best_run,
            "career_result_count": len(career),
            "evidence_status": "found" if best is not None else horse.get("career_tracking_status", "insufficient_history"),
            "_value": best if best is not None else 50.0,
            "_weight": weight,
        })
    lower_score, lower_coverage = weighted_average(
        [(x["_value"], x["_weight"]) for x in lower_rows]
    )
    content_score, content_evidence = race_content_points(race)

    components = {
        "race_grade": round(grade_value * GRADE_WEIGHT, 2),
        "field_pre_race_ability": round(field_pre_score * FIELD_PRE_WEIGHT, 2),
        "top3_later_achievements": round(top3_score * TOP3_CAREER_WEIGHT, 2),
        "whole_field_later_depth": round(lower_score * FIELD_CAREER_WEIGHT, 2),
        "race_content": round(content_score * RACE_CONTENT_WEIGHT, 2),
    }
    total = round(sum(components.values()), 1)
    # Keep a clearly identified class baseline, but do not force a G1 to rank
    # above a genuinely stronger lower-class race.
    coverage = {
        "field_prior_history": round(field_pre_coverage / len(field), 3) if field else 0.0,
        "top3_career": round(top3_coverage / len(top3), 3) if top3 else 0.0,
        "lower_field_career": round(lower_coverage / len(lower_rows), 3) if lower_rows else 0.0,
        "race_content": bool(content_evidence),
    }
    return {
        "race_url": race.get("race_url"),
        "race_summary": race.get("race_summary"),
        "race_date": race.get("race_date"),
        "grade_tier": tier,
        "field_size": len(field),
        "strength_score": total,
        "strength_band": "最上位" if total >= 85 else "上位" if total >= 75 else "やや上位" if total >= 65 else "標準" if total >= 50 else "低め",
        "score_components": components,
        "component_raw_scores": {
            "race_grade": grade_value,
            "field_pre_race_ability": round(field_pre_score, 1),
            "top3_later_achievements": round(top3_score, 1),
            "whole_field_later_depth": round(lower_score, 1),
            "race_content": round(content_score, 1),
        },
        "evidence_coverage": coverage,
        "top3_career_evidence": top3_rows,
        "lower_field_career_evidence": [
            {k: v for k, v in x.items() if not k.startswith("_")} for x in lower_rows
        ],
        "field_pre_race_evidence": [
            {k: v for k, v in x.items() if not k.startswith("_")} for x in field_pre_rows
        ],
        "race_content_evidence": content_evidence,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="jra_opponent_data.json")
    parser.add_argument("--source", default="jra_week_data.json")
    parser.add_argument("--output", default="jra_opponent_scored.json")
    args = parser.parse_args()
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    source = json.loads(Path(args.source).read_text(encoding="utf-8"))

    scored = []
    by_horse = defaultdict(list)
    for race in data.get("reference_races", []):
        result = score_reference_race(race)
        scored.append(result)
        for app in race.get("appearances_in_target_field", []):
            name, number = app.get("horse_name"), app.get("horse_number")
            if name:
                pos = None
                for h in race.get("field", []):
                    if h.get("horse_name") == name:
                        pos = finish_position(h.get("finish"))
                        break
                by_horse[(name, number)].append({
                    "race_summary": race.get("race_summary"),
                    "race_url": race.get("race_url"),
                    "finish": pos,
                    "race_strength_score": result["strength_score"],
                    "race_strength_band": result["strength_band"],
                    "race_strength_components": result["score_components"],
                })

    horses = []
    for (name, number), rows in by_horse.items():
        values = [x["race_strength_score"] for x in rows]
        horses.append({
            "horse_name": name, "horse_number": number,
            "reference_race_count": len(rows),
            "opponent_level_average": round(sum(values) / len(values), 1),
            "opponent_level_peak": round(max(values), 1),
            "reference_races": rows,
        })
    horses.sort(key=lambda x: (x["opponent_level_average"], x["opponent_level_peak"]), reverse=True)

    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official race results and horse profiles",
        "scoring_version": "1.0",
        "target_date": source.get("requested_date"),
        "target_runner_entries": source.get("runner_entries", 0),
        "unique_reference_races": len(scored),
        "horse_count_with_reference_scores": len(horses),
        "reference_races": scored,
        "horses": horses,
        "scoring_weights": {
            "race_grade": GRADE_WEIGHT,
            "field_pre_race_ability": FIELD_PRE_WEIGHT,
            "top3_later_achievements": TOP3_CAREER_WEIGHT,
            "whole_field_later_depth": FIELD_CAREER_WEIGHT,
            "race_content": RACE_CONTENT_WEIGHT,
        },
        "method": [
            "全参考レースをURLで重複排除して一度だけ採点する。",
            "レース格は15%。格だけでレース順位を決めない。",
            "出走全馬のレース前のクラス・着順実績を25%で評価する。",
            "1〜3着馬の次走以降のキャリア最高実績を30%で評価する。",
            "4着以下の全出走馬のその後の実績の広がりを20%で評価する。",
            "レース内容は検証済みラップ・ペース・着差データがある場合だけ評価し、未取得時は中立点と欠損を明示する。",
            "データ不足は低評価に置き換えず、中立点と根拠カバレッジを別々に記録する。",
            "算出したレース水準を、そのレースに出走した対象馬全員の過去対戦レベルに反映する。",
        ],
        "limitations": [
            "現行JRA取得器ではラップ・通過順・馬場差の構造化取得が未実装。レース内容項目は現在中立点で、データ欠損を明示。",
            "キャリア追跡はJRA馬プロフィールに掲載された範囲（取得上限100走）に依存する。",
            "これは過去対戦レベル指標。各馬の過去走100点能力採点・調教点との統合は別工程。",
        ],
    }
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "scoring_version": output["scoring_version"],
        "unique_reference_races": len(scored),
        "horse_count": len(horses),
        "full_field_career_coverage": sum(
            bool(x.get("lower_field_career_evidence")) for x in scored
        ),
        "output": args.output,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
