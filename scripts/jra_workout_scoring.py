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

# Ordinal conversion used only when no measurable clock cohort is available.
# It remains low-confidence evidence and is never mixed into a clock-based score.
PROVIDER_GRADE_POINTS = {"S": 100.0, "A": 90.0, "B": 75.0, "C": 60.0, "D": 45.0}
PROVIDER_GRADE_CONFIDENCE = 0.40


def parse_date(value, reference_date=None):
    """Parse full dates and JRA table dates like '12/9' using the target year.

    A month/day later than the target date is interpreted as the prior year,
    which handles training tables spanning December/January without guessing
    a future session into the pre-race window.
    """
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            pass
    m = re.search(r"(20\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日", text)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if reference_date is not None:
        md = re.search(r"(?<!\d)(\d{1,2})\s*[月/.-]\s*(\d{1,2})日?(?!\d)", text)
        if md:
            month, day = int(md.group(1)), int(md.group(2))
            try:
                parsed = date(reference_date.year, month, day)
            except ValueError:
                return None
            if parsed > reference_date:
                try:
                    parsed = date(reference_date.year - 1, month, day)
                except ValueError:
                    return None
            return parsed
    return None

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
    if base is None:
        return None
    points = float(base)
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
    effective_weights = {}
    for key, value in components.items():
        try:
            value = float(value) if value is not None else None
        except (TypeError, ValueError):
            value = None
        if value is not None and 0 <= value <= 100:
            confidence = 1.0
            if key == "partner":
                try:
                    confidence = max(0.0, min(1.0, float(record.get("partner_level_confidence", 1.0))))
                except (TypeError, ValueError):
                    confidence = 0.0
            effective = WEIGHTS[key] * confidence
            if effective > 0:
                valid[key] = value
                effective_weights[key] = effective
    weight = sum(effective_weights.values())
    if weight < 0.35:
        return None, {"components": valid, "verified_weight": round(weight, 3),
                      "weights_used": effective_weights,
                      "status": "insufficient_verified_evidence"}
    score = sum(effective_weights[k] * value for k, value in valid.items()) / weight
    return round(score, 1), {
        "components": valid, "verified_weight": round(weight, 3),
        "weights_used": {k: round(v, 3) for k, v in effective_weights.items()},
        "status": "scored",
        "raw_observation": record,
    }


def percentile_score(value, cohort_values, minimum_cohort=5):
    try:
        value = float(value)
        values = sorted(float(x) for x in cohort_values if x is not None)
    except (TypeError, ValueError):
        return None
    n = len(values)
    if n < minimum_cohort or value not in values:
        return None
    less = sum(x < value for x in values)
    equal = sum(x == value for x in values)
    average_rank = less + (equal + 1) / 2.0
    return round(100.0 * (n - average_rank) / (n - 1), 1)


def normalize_cohort_data(data):
    """Normalize clocks only against same-day, same-center and same-course cohorts."""
    cohort_groups = {}
    cohort_records = list(data.get("cohort_records") or [])
    # Always add per-runner observations to the comparison pool. A merged input
    # can contain a small public-provider cohort plus a larger user-supplied
    # JRA-paste cohort; treating any external cohort as exhaustive would drop
    # the manual sessions and silently prevent valid same-condition scoring.
    def horse_identity(record):
        return str(record.get("horse_id") or record.get("horse_number") or record.get("horse_name") or "")
    def session_identity(record):
        return tuple(str(record.get(key) or "") for key in (
            "date", "training_type", "center", "course", "direction", "going",
            "total_distance_f", "total_4f_seconds", "total_time_seconds",
            "total_3f_seconds", "total_2f_seconds", "last_2f_seconds",
            "last_1f_seconds",
        ))
    seen_cohort_records = {
        (horse_identity(row), session_identity(row))
        for row in cohort_records if horse_identity(row)
    }
    # Some external cohort fixtures omit horse IDs/numbers. Consume one such
    # matching record when the same session is also present under a runner.
    identityless_counts = {}
    for row in cohort_records:
        if not horse_identity(row):
            signature = session_identity(row)
            identityless_counts[signature] = identityless_counts.get(signature, 0) + 1
    for horse_number, horse in (data.get("horses") or {}).items():
        for workout in horse.get("workouts", []):
            record = {**workout, "horse_number": horse_number}
            identity = (horse_identity(record), session_identity(record))
            if identity in seen_cohort_records:
                continue
            signature = session_identity(record)
            if identityless_counts.get(signature, 0) > 0:
                identityless_counts[signature] -= 1
                continue
            cohort_records.append(record)
            seen_cohort_records.add(identity)
    for record in cohort_records:
        key = (
            record.get("date"), record.get("training_type"),
            record.get("center"), record.get("course"), record.get("direction"),
            record.get("going"), record.get("total_distance_f"),
        )
        cohort_groups.setdefault(key, []).append(record)

    horses = {}
    for key, horse in (data.get("horses") or {}).items():
        sessions = []
        for raw in horse.get("workouts", []):
            group_key = (
                raw.get("date"), raw.get("training_type"),
                raw.get("center"), raw.get("course"), raw.get("direction"),
                raw.get("going"), raw.get("total_distance_f"),
            )
            cohort = cohort_groups.get(group_key, [])
            total_field = "total_time_seconds" if data.get("format") == "netkeiba_public" else "total_4f_seconds"
            last2_field = "last_2f_seconds" if data.get("format") == "netkeiba_public" else "total_2f_seconds"
            total_values = [x.get(total_field) for x in cohort]
            last1_values = [x.get("last_1f_seconds") for x in cohort]
            last2_values = [x.get(last2_field) for x in cohort]
            last3_values = [x.get("total_3f_seconds") for x in cohort]
            total_score = percentile_score(raw.get(total_field), total_values)
            finish_score = percentile_score(raw.get("last_1f_seconds"), last1_values)
            last2_score = percentile_score(raw.get(last2_field), last2_values)
            last3_score = percentile_score(raw.get("total_3f_seconds"), last3_values)
            final_values = [x for x in (last3_score, last2_score, finish_score) if x is not None]
            final_score = round(sum(final_values) / len(final_values), 1) if final_values else None
            sessions.append({
                **raw,
                "total_time_score": total_score,
                "finish_score": finish_score,
                "final_work_score": final_score,
                "cohort_size": len(cohort),
                "score_source": "same-day same-center same-course same-going percentile",
            })
        horses[str(key)] = {**horse, "workouts": sessions}
    return {**data, "horses": horses}


# Backward-compatible function name for existing JV-Link integrations.
normalize_jvlink_data = normalize_cohort_data


def canonical_horse_key(source_key, horse):
    """Use race-local saddlecloth number when available, otherwise keep source key.

    Public provider pages are keyed by horse name while the JRA/manual ranking
    pipeline is keyed by horse number. Canonicalizing here makes raw scores
    merge against the same runner instead of becoming duplicate horse entries.
    """
    number = str((horse or {}).get("horse_number") or "").strip()
    if number.isdigit() and int(number) > 0:
        return str(int(number))
    return str(source_key)


def build(data, target_date):
    if data.get("format") in ("jvlink_raw", "netkeiba_public", "jra_paste"):
        data = normalize_cohort_data(data)
    cutoff = parse_date(target_date)
    results = {}
    if cutoff is None:
        # Fail closed: without a valid target date, future workouts cannot be
        # distinguished from pre-race evidence and must never enter a ranking.
        for key, horse in (data.get("horses") or {}).items():
            output_key = canonical_horse_key(key, horse)
            results[output_key] = {
                "horse_number": horse.get("horse_number"),
                "horse_name": horse.get("horse_name"),
                "score": None, "confidence": 0.0, "status": "invalid_target_date",
                "verified_sessions": 0, "latest_date": None, "evidence": [],
            }
        return {
            "schema_version": "1.0.0",
            "source": data.get("source", "user_supplied_source_attributed_workout_data"),
            "target_date": target_date,
            "scoring_weights": WEIGHTS,
            "provider_grade_points": PROVIDER_GRADE_POINTS,
            "provider_grade_confidence": PROVIDER_GRADE_CONFIDENCE,
            "horses": results,
            "limitations": [
                "対象日が有効な日付として確認できないため、未来データ混入防止のため調教点を採点しない。",
            ],
        }
    for key, horse in (data.get("horses") or {}).items():
        sessions = []
        for record in horse.get("workouts", []):
            day = parse_date(record.get("date"), cutoff)
            if not day or (cutoff and (day > cutoff or (cutoff - day).days > 28)):
                continue
            score, evidence = score_session(record)
            if score is not None:
                sessions.append((day, score, evidence))
        sessions.sort(key=lambda x: x[0], reverse=True)
        if not sessions:
            grade = horse.get("provider_rating")
            if grade in PROVIDER_GRADE_POINTS:
                results[canonical_horse_key(key, horse)] = {
                    "horse_number": horse.get("horse_number"),
                    "horse_name": horse.get("horse_name"),
                    "score": PROVIDER_GRADE_POINTS[grade],
                    "confidence": PROVIDER_GRADE_CONFIDENCE,
                    "status": "provider_grade_only",
                    "verified_sessions": 0,
                    "latest_date": cutoff.isoformat() if cutoff else None,
                    "provider_rating": grade,
                    "provider_comment": horse.get("provider_comment"),
                    "evidence": [{
                        "status": "provider_grade_only",
                        "provider_rating": grade,
                        "mapped_ordinal_score": PROVIDER_GRADE_POINTS[grade],
                        "provider_comment": horse.get("provider_comment"),
                        "provider_name": horse.get("provider_name"),
                        "source_url": horse.get("provider_source_url"),
                        "provider_flags": horse.get("provider_flags"),
                        "provider_pre_race_only": horse.get("provider_pre_race_only", False),
                        "secondary_provider_evidence": horse.get("secondary_provider_evidence", []),
                        "confidence": PROVIDER_GRADE_CONFIDENCE,
                    }],
                }
            else:
                results[canonical_horse_key(key, horse)] = {
                    "horse_number": horse.get("horse_number"),
                    "horse_name": horse.get("horse_name"),
                    "score": None, "confidence": 0.0, "status": "not_available",
                    "verified_sessions": 0, "evidence": [],
                }
            continue
        # Latest session is primary; one prior session confirms repeatability.
        chosen = sessions[:2]
        if len(chosen) == 1:
            score = chosen[0][1]
        else:
            score = chosen[0][1] * 0.70 + chosen[1][1] * 0.30
        confidence = sum(x[2].get("verified_weight", 0.0) for x in chosen) / len(chosen)
        results[canonical_horse_key(key, horse)] = {
            "horse_number": horse.get("horse_number"),
            "horse_name": horse.get("horse_name"),
            "score": round(score, 1), "confidence": round(confidence, 3),
            "status": "scored" if confidence >= 0.7 else "partial_evidence",
            "verified_sessions": len(chosen),
            "latest_date": chosen[0][0].isoformat(),
            "provider_rating": horse.get("provider_rating"),
            "provider_comment": horse.get("provider_comment"),
            "provider_flags": horse.get("provider_flags"),
            "provider_pre_race_only": horse.get("provider_pre_race_only", False),
            "secondary_provider_evidence": horse.get("secondary_provider_evidence", []),
            "evidence": [x[2] for x in chosen],
        }
    return {
        "schema_version": "1.0.0",
        "source": data.get("source", "user_supplied_source_attributed_workout_data"),
        "target_date": target_date,
        "scoring_weights": WEIGHTS,
        "provider_grade_points": PROVIDER_GRADE_POINTS,
        "provider_grade_confidence": PROVIDER_GRADE_CONFIDENCE,
        "horses": results,
        "limitations": [
            "入力された一次資料・提供元の時計と評価だけを使用。空欄は補完しない。",
            "追走差は追走相手との距離変化を馬身単位で入力。プラスは差を詰めた意味。",
            "併せ相手レベル・終い・全体時計・最終追い・条件適応は、コースと相手を考慮して0-100に正規化した入力値を使用。",
            "対象日以前28日以内の最新2本のみを使用し、最新70%・前回30%。",
            "JV-Link HC/WCは追走差・併せ相手を収録しないため、時計の同日・同センター・同コース内順位のみを採点する。",
            "JV-Link/JRA貼付時計の比較は同一コホート5頭以上の場合だけ行い、4F全体時計と3F/2F/1Fの終い時計を、実際に入力された区間だけで比較する。母数不足は欠損のままにする。",
            "White&GreenのS/A/B/Cは馬自身の過去との比較による仕上がり判定で、馬同士の能力順位ではない。時計・既存提供評価がない場合だけ低信頼度0.4の補助評価として使用する。",
            "White&Greenからは当時発表された本数・1週前・最終の○×と最終判定のみを使用し、レース後の文章・着順・回顧は取り込まない。",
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
    print(json.dumps({
        "horses": len(result["horses"]),
        "scored": sum(x["score"] is not None for x in result["horses"].values()),
        "clock_scored": sum(x.get("verified_sessions", 0) > 0 for x in result["horses"].values()),
        "provider_grade_only": sum(x.get("status") == "provider_grade_only" for x in result["horses"].values()),
        "output": args.output,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
