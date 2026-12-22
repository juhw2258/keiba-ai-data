#!/usr/bin/env python3
"""Score supplied, source-attributed JRA workout observations.

Raw clock values are retained, but only normalized/contextual 0-100 component
scores are combined. The program never invents missing times or ratings.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import date, datetime
from pathlib import Path


WEIGHTS = {
    "chase": 0.25,
    "partner": 0.22,
    "finish": 0.18,
    "total_time": 0.15,
    "final_work": 0.12,
    "condition_fit": 0.08,
}


def parse_date(value):
    if not value:
        return None
    text = str(value)
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            pass
    m = re.search(r"(20\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日", text)
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def chase_score(record):
    if record.get("chase_score") is not None:
        return float(record["chase_score"])
    gain = record.get("chase_gain_lengths")
    if gain is None:
        return None
    # Positive gain means the horse reduced the gap to its partner.
    return max(0.0, min(100.0, 65.0 + float(gain) * 15.0))


def partner_score(record):
    base = record.get("partner_level_score")
    result = record.get("partner_result")
    if base is None and result is None:
        return None
    points = float(base) if base is not None else 50.0
    points += {"先着": 8.0, "同入": 3.0, "遅れ": -8.0}.get(result, 0.0)
    return max(0.0, min(100.0, points))


def score_session(record):
    components = {
        "chase": chase_score(record),
        "partner": partner_score(record),
        "finish": record.get("finish_score"),
        "total_time": record.get("total_time_score"),
        "final_work": record.get("final_work_score"),
        "condition_fit": record.get("condition_fit_score"),
    }
    valid = {}
    for key, value in components.items():
        try:
            value = float(value) if value is not None else None
        except (TypeError, ValueError):
            value = None
        if value is not None and 0 <= value <= 100:
            valid[key] = value
    weight = sum(WEIGHTS[k] for k in valid)
    if weight < 0.35:
        return None, {"components": valid, "verified_weight": round(weight, 3),
                      "status": "insufficient_verified_evidence"}
    score = sum(WEIGHTS[k] * value for k, value in valid.items()) / weight
    return round(score, 1), {
        "components": valid, "verified_weight": round(weight, 3),
        "weights_used": {k: WEIGHTS[k] for k in valid},
        "status": "scored",
        "raw_observation": record,
    }


def build(data, target_date):
    cutoff = parse_date(target_date)
    results = {}
    for key, horse in (data.get("horses") or {}).items():
        sessions = []
        for record in horse.get("workouts", []):
            day = parse_date(record.get("date"))
            if not day or (cutoff and (day > cutoff or (cutoff - day).days > 28)):
                continue
            score, evidence = score_session(record)
            if score is not None:
                sessions.append((day, score, evidence))
        sessions.sort(key=lambda x: x[0], reverse=True)
        if not sessions:
            results[str(key)] = {"score": None, "status": "not_available",
                                 "verified_sessions": 0, "evidence": []}
            continue
        # Latest session is primary; one prior session confirms repeatability.
        chosen = sessions[:2]
        if len(chosen) == 1:
            score = chosen[0][1]
        else:
            score = chosen[0][1] * 0.70 + chosen[1][1] * 0.30
        results[str(key)] = {
            "score": round(score, 1), "status": "scored",
            "verified_sessions": len(chosen),
            "latest_date": chosen[0][0].isoformat(),
            "evidence": [x[2] for x in chosen],
        }
    return {
        "schema_version": "1.0.0",
        "source": data.get("source", "user_supplied_source_attributed_workout_data"),
        "target_date": target_date,
        "scoring_weights": WEIGHTS,
        "horses": results,
        "limitations": [
            "入力された一次資料・提供元の時計と評価だけを使用。空欄は補完しない。",
            "追走差は追走相手との距離変化を馬身単位で入力。プラスは差を詰めた意味。",
            "併せ相手レベル・終い・全体時計・最終追い・条件適応は、コースと相手を考慮して0-100に正規化した入力値を使用。",
            "対象日以前28日以内の最新2本のみを使用し、最新70%・前回30%。",
        ],
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", default="jra_workout_observations.json")
    p.add_argument("--target-date", default="")
    p.add_argument("--output", default="jra_workouts.json")
    args = p.parse_args()
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    result = build(data, args.target_date or data.get("target_date"))
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"horses": len(result["horses"]),
                      "scored": sum(x["score"] is not None for x in result["horses"].values()),
                      "output": args.output}, ensure_ascii=False))


if __name__ == "__main__":
    main()
