#!/usr/bin/env python3
"""Build the 13-stage Oakes AI Classic race decision package.

This layer never fabricates workout scores, odds, same-day track bias or missing
history. It emits provisional probabilities and explicit stage gates.
"""
from __future__ import annotations

import argparse
import json
import math
import random
from pathlib import Path
from collections import Counter


CURRENT_BIAS = {
    ("中山", "芝"): {"front": 1.5, "closer": -0.5, "note": "内4頭目まで良好・イン前有利。外を回す差しは割引"},
    ("中山", "ダート"): {"front": 1.0, "closer": -0.25, "note": "前有利。ハイペースなら差しを許容"},
    ("阪神", "ダート"): {"front": 0.0, "closer": 0.0, "note": "フラット"},
    ("中京", "芝"): {"front": 0.0, "closer": 0.0, "note": "フラット寄り。真ん中〜外の走行レーンをやや評価（脚質補正は中立）"},
}


def read_json(path):
    if not path or not Path(path).is_file():
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def as_float(value):
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def horse_key(h):
    return str(h.get("horse_number") or h.get("馬番") or "")


def style_adjustment(style, bias):
    if style in ("逃げ", "先行"):
        return bias["front"]
    if style in ("差し", "追込"):
        return bias["closer"]
    return None


def stable_softmax(scores, temperature=5.5):
    vals = [max(0.0, min(100.0, float(x))) for x in scores]
    pivot = max(vals)
    exps = [math.exp((x - pivot) / temperature) for x in vals]
    total = sum(exps)
    return [x / total for x in exps]


def simulated_top3(probabilities, seed, trials=5000):
    """Plackett-Luce sampling; returns empirical top-three finish probabilities."""
    rng = random.Random(seed)
    n = len(probabilities)
    wins = [0] * n
    top3 = [0] * n
    for _ in range(trials):
        remaining = list(range(n))
        weights = list(probabilities)
        places = []
        for _place in range(min(3, n)):
            total = sum(weights[i] for i in remaining)
            pick = rng.random() * total
            chosen = remaining[-1]
            for i in remaining:
                pick -= weights[i]
                if pick <= 0:
                    chosen = i
                    break
            places.append(chosen)
            remaining.remove(chosen)
        wins[places[0]] += 1
        for i in places:
            top3[i] += 1
    return [wins[i] / trials for i in range(n)], [top3[i] / trials for i in range(n)]


def hanshin_turf_variant(race):
    """Infer only Hanshin turf distances uniquely classified by JRA as inner or outer."""
    conditions = race.get("conditions") or {}
    explicit = str(conditions.get("course_variant") or "")
    if explicit:
        if "内" in explicit:
            return "inner"
        if "外" in explicit:
            return "outer"
    if race.get("venue") != "阪神" or conditions.get("surface") != "芝":
        return None
    distance = as_float(conditions.get("distance_m"))
    if distance is None:
        return None
    distance = int(distance)
    if distance in {1200, 2000, 2200, 3000}:
        return "inner"
    if distance in {1600, 1800, 2400, 2600}:
        return "outer"
    # JRA lists 1400m and 3200m for both circuits; do not guess.
    return None


def track_bias_for_race(race, override):
    venue = race.get("venue")
    conditions = race.get("conditions") or {}
    surface = conditions.get("surface")
    raw_date = str(race.get("date") or "")
    date_key = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}" if len(raw_date) == 8 and raw_date.isdigit() else raw_date
    key = f"{raw_date}|{venue}|{race.get('race_number')}"
    key_iso = f"{date_key}|{venue}|{race.get('race_number')}"
    supplied = (override.get("races") or {}).get(key) or (override.get("races") or {}).get(key_iso) or {}
    if supplied.get("bias"):
        return supplied["bias"], supplied.get("note", "当日入力バイアス"), "verified_override"
    surface_key = f"{date_key}|{venue}|{surface}"
    surface_supplied = (override.get("surface_races") or {}).get(surface_key, {})
    if surface_supplied.get("bias"):
        note = surface_supplied.get("note", "当日・馬場別入力バイアス")
        if venue == "阪神" and surface == "芝":
            variant = hanshin_turf_variant(race)
            if variant == "inner":
                return {"front": 1.0, "closer": -0.5}, note + "／JRA公式距離区分：内回り", "verified_override"
            if variant == "outer":
                return {"front": -0.5, "closer": 1.0}, note + "／JRA公式距離区分：外回り", "verified_override"
            return surface_supplied["bias"], note + "／内外回りを距離から一意に特定できず脚質補正は中立", "verified_override_variant_unresolved"
        return surface_supplied["bias"], note, "verified_override"
    if venue == "阪神" and surface == "芝":
        variant = hanshin_turf_variant(race)
        if variant == "inner":
            base = {"front": 1.0, "closer": -0.5,
                    "note": "阪神芝内回り：イン前有利（保存済み基準・当日未検証）"}
            return base, base["note"], "saved_baseline_not_day_verified"
        if variant == "outer":
            base = {"front": -0.5, "closer": 1.0,
                    "note": "阪神芝外回り：外差し有利（保存済み基準・当日未検証）"}
            return base, base["note"], "saved_baseline_not_day_verified"
        return {"front": 0.0, "closer": 0.0}, (
            "阪神芝：内外回りを特定できず基準補正は中立"
        ), "saved_baseline_variant_unresolved"
    base = CURRENT_BIAS.get((venue, surface))
    if base:
        return base, base["note"], "saved_baseline_not_day_verified"
    return None, "当日馬場バイアス未取得", "not_available"


def newcomer_only(rows):
    """True only when no runner has any scored prior-race performance evidence."""
    return bool(rows) and all(
        h.get("past_run_average") is None and h.get("past_run_peak") is None
        for h in rows
    )


def probability_band(p):
    if p is None:
        return "未算出"
    if p >= 0.25:
        return "高"
    if p >= 0.12:
        return "中"
    return "低"


def role_selection(rows, calibrated=False):
    scored = [h for h in rows if h.get("final_score") is not None]
    if not scored:
        return {"axis": [], "expected_value_s": None, "expected_value_candidate": None,
                "win_bet": None, "hole_s": None, "hole_candidate": None,
                "pico": [], "one_change_longshot": None, "secondary_candidates": []}
    ranked = sorted(scored, key=lambda h: (h["final_score"], h.get("past_run_average") or 0), reverse=True)
    axis = [h for h in ranked if h.get("win_probability") is not None][:3]
    # Keep the highest past-run performance as an independent contender signal.
    # It does not alter the ability score; it helps retain explosive horses for
    # secondary/betting consideration even when their recent average is lower.
    axis_ids = {(h.get("horse_number"), h.get("horse_name")) for h in axis}
    field_peak_reference = max(
        (h.get("field_ability_average") or 0 for h in ranked),
        default=0,
    )
    secondary_pool = [
        h for h in ranked
        if (h.get("horse_number"), h.get("horse_name")) not in axis_ids
        and (
            (h.get("top3_probability") or 0) >= 0.08
            or (h.get("past_run_peak") or 0) >= field_peak_reference + 4
        )
    ]
    secondary_candidates = sorted(
        secondary_pool,
        key=lambda h: (
            0.70 * (h.get("final_score") or 0)
            + 0.30 * (h.get("past_run_peak") or 0),
            h.get("top3_probability") or 0,
        ),
        reverse=True,
    )[:5]
    # A single EV-S is only certified when market odds support a positive edge.
    ev_candidates = [h for h in scored if h.get("expected_value") is not None
                     and h["expected_value"] >= 1.05
                     and h.get("win_probability", 0) > h.get("market_implied_probability", 1)]
    expected_candidate = max(ev_candidates, key=lambda h: h["expected_value"]) if ev_candidates else None
    expected = expected_candidate if calibrated else None
    win_bet = expected if expected and expected["win_probability"] >= 0.12 else None
    # EV-S and Hole-S are not certified from uncalibrated probabilities.
    holes = [h for h in scored if h.get("win_odds") is not None and h["win_odds"] >= 8
             and h.get("top3_probability", 0) >= 0.18
             and h.get("opponent_level_average") is not None]
    hole_candidate = max(holes, key=lambda h: h["top3_probability"] * math.log1p(h["win_odds"])) if holes else None
    hole = hole_candidate if calibrated else None
    middle = len(ranked) // 2
    pico = [h for h in ranked[middle:] if
            (h.get("past_run_peak") or 0) >= (h.get("field_ability_average") or 0) + 4
            and h.get("opponent_level_peak") is not None][:5]
    one_change = [h for h in scored if (h.get("trend") or 0) >= 8
                  and (h.get("workout_score") or 0) >= 90
                  and (h.get("win_odds") or 0) >= 10]
    return {
        "axis": axis,
        "expected_value_s": expected,
        "expected_value_candidate": expected_candidate,
        "win_bet": win_bet,
        "hole_s": hole,
        "hole_candidate": hole_candidate,
        "pico": pico,
        "secondary_candidates": secondary_candidates,
        "one_change_longshot": max(one_change, key=lambda h: h["trend"]) if one_change else None,
    }



def race_key(race):
    date = str(race.get("date") or "")
    venue = str(race.get("venue") or "")
    number = str(race.get("race_number") or "")
    return f"{date}|{venue}|{number}"


def _horse_number_set(values, field, available):
    if not isinstance(values, list):
        raise ValueError(f"{field} must be a list of horse numbers")
    normalized = [str(x) for x in values]
    if len(normalized) != len(set(normalized)):
        raise ValueError(f"{field} contains duplicate horse numbers")
    unknown = sorted(set(normalized) - available)
    if unknown:
        raise ValueError(f"{field} contains unknown horse numbers: {unknown}")
    return normalized


def finalize_with_assistant_decision(result, decision):
    """Apply explicit assistant decisions; never infer final roles or marks here."""
    if not isinstance(decision, dict):
        raise ValueError("assistant decision must be an object")
    expected_key = race_key(result)
    supplied_key = decision.get("race_key") or "|".join(str(decision.get(k) or "") for k in ("date", "venue", "race_number"))
    if supplied_key != expected_key:
        raise ValueError(f"race_key mismatch: expected {expected_key}, got {supplied_key}")
    horses = result.get("ranking", [])
    available = {str(h.get("horse_number")) for h in horses}
    if "" in available or len(available) != len(horses):
        raise ValueError("horse_number must be present and unique for every runner")
    stage11 = decision.get("stage11")
    stage12 = decision.get("stage12")
    stage13 = decision.get("stage13")
    if not all(isinstance(x, dict) for x in (stage11, stage12, stage13)):
        raise ValueError("stage11, stage12 and stage13 objects are required")
    if not isinstance(stage11.get("integrated_assessment"), str) or not stage11["integrated_assessment"].strip():
        raise ValueError("stage11.integrated_assessment must be a non-empty string")
    if stage11.get("race_confidence_grade") not in ("A", "B", "C", "保留"):
        raise ValueError("stage11.race_confidence_grade must be A, B, C or 保留")
    if not isinstance(stage11.get("race_shape"), str) or not stage11["race_shape"].strip():
        raise ValueError("stage11.race_shape must be a non-empty string")

    axis = _horse_number_set(stage12.get("axis"), "stage12.axis", available)
    if not 2 <= len(axis) <= 4:
        raise ValueError("stage12.axis must contain 2 to 4 horses")
    pico = _horse_number_set(stage12.get("pico", []), "stage12.pico", available)
    secondary = _horse_number_set(stage12.get("secondary", []), "stage12.secondary", available)
    if len(pico) > 5:
        raise ValueError("stage12.pico may contain at most 5 horses")
    if len(secondary) > 6:
        raise ValueError("stage12.secondary may contain at most 6 horses")
    role_fields = ("expected_value_s", "win_bet", "hole_s", "one_change_longshot")
    role_values = {}
    for field in role_fields:
        value = stage12.get(field)
        if value is not None:
            value = str(value)
            if value not in available:
                raise ValueError(f"stage12.{field} references unknown horse number {value}")
        role_values[field] = value

    # The model may recommend roles, but hard evidence gates are enforced in code.
    # Uncalibrated Monte Carlo probabilities must never certify EV-S or Hole-S.
    if not result.get("probability_calibrated", False):
        blocked = [field for field in ("expected_value_s", "hole_s") if role_values[field]]
        if blocked:
            raise ValueError(
                "uncalibrated probabilities cannot certify roles: " + ", ".join(blocked)
            )
    by_number = {str(h.get("horse_number")): h for h in horses}
    ev_horse = by_number.get(role_values["expected_value_s"]) if role_values["expected_value_s"] else None
    if ev_horse and (
        ev_horse.get("expected_value") is None
        or ev_horse.get("expected_value", 0) < 1.05
        or ev_horse.get("win_probability") is None
        or ev_horse.get("market_implied_probability") is None
        or ev_horse.get("win_probability", 0) <= ev_horse.get("market_implied_probability", 1)
    ):
        raise ValueError("expected_value_s does not meet the verified positive-edge threshold")
    hole_horse = by_number.get(role_values["hole_s"]) if role_values["hole_s"] else None
    if hole_horse and (
        hole_horse.get("win_odds") is None or hole_horse.get("win_odds", 0) < 8
        or hole_horse.get("top3_probability") is None or hole_horse.get("top3_probability", 0) < 0.18
        or hole_horse.get("opponent_level_average") is None
    ):
        raise ValueError("hole_s does not meet the odds, top-three probability and opponent-evidence thresholds")

    order = _horse_number_set(stage13.get("purchase_order"), "stage13.purchase_order", available)
    if set(order) != available or len(order) != len(available):
        raise ValueError("stage13.purchase_order must rank every runner exactly once")
    cutoff = stage13.get("buy_cutoff_after")
    if not isinstance(cutoff, int) or isinstance(cutoff, bool) or not 0 <= cutoff <= min(6, len(order)):
        raise ValueError("stage13.buy_cutoff_after must be an integer from 0 to min(6, field size)")
    raw_marks = stage13.get("marks")
    if not isinstance(raw_marks, dict) or {str(k) for k in raw_marks} != available:
        raise ValueError("stage13.marks must provide one mark for every horse number")
    marks = {str(k): v for k, v in raw_marks.items()}
    allowed_marks = {"◎", "○", "▲", "△", "☆", "消", ""}
    if any(value not in allowed_marks for value in marks.values()):
        raise ValueError("stage13.marks contains an unsupported mark")

    role_map = {
        "axis": set(axis),
        "expected_value_s": {role_values["expected_value_s"]} if role_values["expected_value_s"] else set(),
        "win_bet": {role_values["win_bet"]} if role_values["win_bet"] else set(),
        "hole_s": {role_values["hole_s"]} if role_values["hole_s"] else set(),
        "one_change_longshot": {role_values["one_change_longshot"]} if role_values["one_change_longshot"] else set(),
        "pico": set(pico),
        "secondary": set(secondary),
    }
    for h in horses:
        n = str(h.get("horse_number"))
        h["roles"] = {name: n in members for name, members in role_map.items()}
        h["final_mark"] = marks[n]
    result["assistant_judgment_status"] = "complete"
    result["race_confidence_grade"] = stage11.get("race_confidence_grade", result.get("race_confidence_grade"))
    result["race_shape"] = stage11.get("race_shape", result.get("race_shape"))
    result["assistant_judgment"] = {
        "status": "complete",
        "decision_source": decision.get("decision_source", "manual_review"),
        "stage11": stage11,
        "stage12": {**{k: v for k, v in stage12.items() if k not in ("axis", "pico", "secondary")},
                    "axis": axis, "pico": pico, "secondary": secondary},
        "stage13": stage13,
    }
    for stage_no, name in ((11, "能力＋条件総合"), (12, "役割選定"), (13, "最終予想・購入判断")):
        row = next(x for x in result["stage_status"] if x["stage"] == stage_no)
        row.update({"name": name, "status": "complete", "decision_source": decision.get("decision_source", "manual_review")})
    result["final_marks"] = [
        {"horse_name": h.get("horse_name"), "horse_number": h.get("horse_number"),
         "mark": h["final_mark"], "roles": h["roles"]}
        for h in sorted(horses, key=lambda h: order.index(str(h.get("horse_number"))))
    ]
    result["conclusion"] = {
        "axis": [next(h["horse_name"] for h in horses if str(h["horse_number"]) == n) for n in axis],
        **{field: (next((h["horse_name"] for h in horses if str(h["horse_number"]) == value), None)
                   if value else None) for field, value in role_values.items()},
        "win_bet_status": "可能" if role_values["win_bet"] else "不可",
        "summary": stage13.get("conclusion", ""),
    }
    result["buy_line"] = [
        next(h["horse_name"] for h in horses if str(h["horse_number"]) == n)
        for n in order[:cutoff]
    ]
    result["purchase_order"] = [
        {"priority": i + 1, "horse_number": n,
         "horse_name": next(h["horse_name"] for h in horses if str(h["horse_number"]) == n),
         "mark": marks[n], "purchase": i < cutoff}
        for i, n in enumerate(order)
    ]
    result["evidence_complete"] = all(
        x["status"] in ("complete", "not_applicable_newcomers")
        for x in result["stage_status"][:9]
    ) and all(x["status"] == "complete" for x in result["stage_status"][9:])
    result["complete"] = result["evidence_complete"]
    result["execution_complete"] = all(
        x["status"] != "pending_assistant_judgment" for x in result["stage_status"]
    )
    return result


def build_race(race, race_index, market, workouts, workout_videos, bias_data, track_conditions, calibration, source_date):
    rows = race.get("ranking", [])
    # Include horses with a ranking row even when their ability evidence is missing.
    rows = [dict(h) for h in rows]
    if not rows:
        return None
    bias, bias_note, bias_status = track_bias_for_race(race, bias_data)
    track_condition = (track_conditions.get("venues") or {}).get(race.get("venue"), {})
    race_date = str(race.get("date") or source_date or "")
    if len(race_date) == 8 and race_date.isdigit():
        race_date = f"{race_date[:4]}-{race_date[4:6]}-{race_date[6:8]}"
    track_condition_matched = bool(
        track_condition and track_condition.get("meeting_date") == race_date
    )
    if not track_condition_matched:
        track_condition = {}
    known_scores = [as_float(h.get("condition_adjusted_score", h.get("provisional_score"))) for h in rows]
    field_avg = sum(x for x in known_scores if x is not None) / max(1, sum(x is not None for x in known_scores))
    for h in rows:
        key = horse_key(h)
        workout = (workouts.get("horses") or {}).get(key) or (workouts.get("horses") or {}).get(h.get("horse_name")) or {}
        video_key = "|".join(str(x or "") for x in (
            race.get("date"), race.get("venue"), race.get("race_number"), key
        ))
        video = (workout_videos.get("horses") or {}).get(video_key) or {}
        h["workout_video_available"] = bool(video.get("video_available"))
        h["workout_video_dates"] = video.get("video_records", [{}])[0].get("training_dates", []) if video.get("video_records") else []
        h["workout_video_match_status"] = video.get("match_status", "not_checked")
        odds = (market.get("horses") or {}).get(key) or (market.get("horses") or {}).get(h.get("horse_name")) or {}
        if isinstance(workout, (int, float)):
            workout = {"score": workout}
        if isinstance(odds, (int, float)):
            odds = {"win_odds": odds}
        h["workout_score"] = as_float(workout.get("score", h.get("workout_score")))
        h["workout_evidence"] = workout.get("evidence", h.get("workout_evidence"))
        h["win_odds"] = as_float(odds.get("win_odds", odds.get("単勝オッズ", h.get("win_odds"))))
        h["place_odds"] = odds.get("place_odds")
        h["gate_number"] = h.get("gate_number")
        h["carried_weight"] = h.get("carried_weight")
        h["jockey"] = h.get("jockey")
        h["trainer"] = h.get("trainer")
        h["market_implied_probability"] = 1 / h["win_odds"] if h["win_odds"] and h["win_odds"] > 0 else None
        h["field_ability_average"] = round(field_avg, 1)
        score = as_float(h.get("condition_adjusted_score", h.get("provisional_score")))
        if score is not None and bias:
            adj = style_adjustment(h.get("running_style"), bias)
            h["day_bias_adjustment"] = adj
            h["day_bias_note"] = bias_note
            # Only apply day overrides as numeric adjustments. Saved baseline has already
            # been partially applied upstream and must not be counted twice.
            if bias_status == "verified_override" and adj is not None:
                score = max(0, min(100, score + adj))
        else:
            h["day_bias_adjustment"] = None
            h["day_bias_note"] = bias_note
        h["final_score"] = round(score, 2) if score is not None else None

    active = [h for h in rows if h.get("final_score") is not None]
    calibrated = bool(calibration.get("validated") is True and calibration.get("race_count", 0) >= 100)
    if active:
        temperature = as_float(calibration.get("temperature")) if calibrated else 5.5
        probs = stable_softmax([h["final_score"] for h in active], temperature or 5.5)
        seed = sum(ord(ch) for ch in f"{source_date}|{race.get('venue')}|{race.get('race_number')}")
        win_probs, top3_probs = simulated_top3(probs, seed)
        for h, pwin, p3 in zip(active, win_probs, top3_probs):
            h["win_probability"] = round(pwin, 4)
            h["top3_probability"] = round(p3, 4)
            h["win_probability_band"] = probability_band(pwin)
            h["expected_value"] = round(pwin * h["win_odds"], 3) if h.get("win_odds") else None
    for h in rows:
        if h.get("final_score") is None:
            h.update({"win_probability": None, "top3_probability": None,
                      "win_probability_band": "未算出", "expected_value": None})
    ranking = sorted(rows, key=lambda h: h.get("final_score") if h.get("final_score") is not None else -1,
                     reverse=True)
    for rank, h in enumerate(ranking, 1):
        h["classic_rank"] = rank if h.get("final_score") is not None else None
    candidate_signals = role_selection(ranking, calibrated=calibrated)
    # Candidate signals are advisory only. Stages 10-12 require explicit assistant decisions.
    for h in ranking:
        h["roles"] = {k: False for k in ("axis", "expected_value_s", "win_bet", "hole_s", "one_change_longshot", "pico", "secondary")}
    # Elimination is conservative: unknown-history/debut horses are never hard-eliminated.
    hard_eliminations = []
    if len(active) >= 5:
        cutoff = sorted(h["final_score"] for h in active)[max(0, int(len(active) * 0.25) - 1)]
        for h in ranking:
            if h.get("final_score") is not None and h["final_score"] <= cutoff:
                if (h.get("past_run_peak") or 0) < field_avg - 5 and (h.get("opponent_level_peak") or 0) < 65:
                    hard_eliminations.append(h)
    for h in ranking:
        h["final_mark"] = None
    workout_coverage = sum(h.get("workout_score") is not None for h in rows) / len(rows)
    workout_evidence_coverage = sum(
        float(h.get("workout_confidence") or 0.0) if h.get("workout_score") is not None else 0.0
        for h in rows
    ) / len(rows)
    workout_video_coverage = sum(h.get("workout_video_available") for h in rows) / len(rows)
    workout_clock_count = sum((h.get("workout_verified_sessions") or 0) > 0 for h in rows)
    workout_grade_only_count = sum(h.get("workout_status") == "provider_grade_only" for h in rows)
    workout_unscored_count = sum(h.get("workout_score") is None for h in rows)
    odds_coverage = sum(h.get("win_odds") is not None for h in rows) / len(rows)
    ability_coverage = len(active) / len(rows)
    conditions = race.get("conditions", {})
    hanshin_turf_variant_required = race.get("venue") == "阪神" and conditions.get("surface") == "芝"
    course_variant_present = bool(conditions.get("course_variant")) or not hanshin_turf_variant_required or hanshin_turf_variant(race) is not None
    gate_coverage = sum(h.get("gate_number") is not None for h in rows) / len(rows)
    carried_weight_coverage = sum(h.get("carried_weight") is not None for h in rows) / len(rows)
    jockey_coverage = sum(bool(h.get("jockey")) for h in rows) / len(rows)
    horse_weight_coverage = sum(h.get("horse_weight") is not None for h in rows) / len(rows)
    course_fields_present = bool(
        conditions.get("surface") and conditions.get("distance_m")
        and (conditions.get("direction") or conditions.get("course_variant"))
        and course_variant_present
        and (track_condition.get("course_usage_code") or conditions.get("course_variant"))
        and gate_coverage == 1.0 and carried_weight_coverage == 1.0
    )
    is_newcomer_race = newcomer_only(rows)
    pace_available = race.get("pace_forecast", {}).get("scenario") != "材料不足"
    reference_rows_by_url = {}
    for horse in rows:
        for reference in horse.get("opponent_reference_races", []) or []:
            reference_key = reference.get("race_url") or reference.get("race_summary")
            if reference_key:
                reference_rows_by_url.setdefault(reference_key, reference)
    reference_field_prior_coverages = [
        float((reference.get("race_strength_evidence_coverage") or {}).get("field_prior_history", 0.0) or 0.0)
        for reference in reference_rows_by_url.values()
    ]
    reference_field_prior_statuses = [
        reference.get("race_strength_field_prior_history_status")
        or (reference.get("race_strength_evidence_coverage") or {}).get("field_prior_history_status")
        for reference in reference_rows_by_url.values()
    ]
    applicable_prior_coverages = [
        value for value, status_value in zip(reference_field_prior_coverages, reference_field_prior_statuses)
        if status_value != "not_applicable_no_prior_starts"
    ]
    reference_scoring_coverages = [
        float(reference.get("race_strength_coverage", 0.0) or 0.0) + float(reference.get("race_strength_not_applicable_weight", 0.0) or 0.0)
        for reference in reference_rows_by_url.values()
    ]
    reference_field_prior_coverage = (
        sum(applicable_prior_coverages) / len(applicable_prior_coverages)
        if applicable_prior_coverages else (1.0 if reference_field_prior_coverages else 0.0)
    )
    reference_scoring_coverage = (
        sum(reference_scoring_coverages) / len(reference_scoring_coverages)
        if reference_scoring_coverages else 0.0
    )
    reference_field_prior_complete = bool(reference_field_prior_coverages) and all(
        status_value in ("complete", "not_applicable_no_prior_starts")
        or (status_value is None and value >= 1.0)
        for value, status_value in zip(reference_field_prior_coverages, reference_field_prior_statuses)
    )
    reference_scoring_complete = bool(reference_scoring_coverages) and all(
        value >= 1.0 for value in reference_scoring_coverages
    )
    reference_available = race.get("opponent_level_coverage", 0) >= 1.0
    direct_h2h_horses = sum((h.get("direct_head_to_head_count") or 0) > 0 for h in rows)
    direct_h2h_comparisons = sum(h.get("direct_head_to_head_count") or 0 for h in rows) // 2
    stage_rows = [
        {"stage": 1, "name": "暫定能力ランキング", "status": "complete" if ability_coverage == 1 else "partial", "coverage": round(ability_coverage, 3)},
        {"stage": 2, "name": "調教評価・調教ランキング", "status": "complete" if workout_coverage == 1 and workout_evidence_coverage >= 0.7 else "partial", "coverage": round(workout_coverage, 3), "evidence_coverage": round(workout_evidence_coverage, 3), "clock_scored_count": workout_clock_count, "provider_grade_only_count": workout_grade_only_count, "unscored_count": workout_unscored_count, "video_coverage": round(workout_video_coverage, 3)},
        {"stage": 3, "name": "展開・ペース", "status": "complete" if pace_available else "not_applicable_newcomers" if is_newcomer_race else "partial", "evidence": race.get("pace_forecast", {})},
        {"stage": 4, "name": "馬場・コース・距離・枠順適性", "status": "complete" if bias_status == "verified_override" and course_fields_present else "partial", "bias_status": bias_status, "hanshin_turf_variant": hanshin_turf_variant(race), "course_fields_present": course_fields_present,
         "gate_coverage": round(gate_coverage, 3), "carried_weight_coverage": round(carried_weight_coverage, 3),
         "jockey_coverage": round(jockey_coverage, 3), "horse_weight_coverage": round(horse_weight_coverage, 3),
         "official_track_condition_matched": track_condition_matched,
         "bias_note": bias_note},
        {"stage": 5, "name": "参考レース取得", "status": "not_applicable_newcomers" if is_newcomer_race else "complete" if reference_available else "partial", "opponent_level_coverage": race.get("opponent_level_coverage", 0)},
        {"stage": 6, "name": "参考レースで能力評価肉付け・修正", "status": "not_applicable_newcomers" if is_newcomer_race else "complete" if reference_available else "partial"},
        {"stage": 7, "name": "完全消し候補", "status": "complete", "candidates": [h.get("horse_name") for h in hard_eliminations], "rule": "能力下位25%かつピーク能力・対戦水準の裏付けが弱い馬のみ。デビュー馬・証拠不足馬は消さない"},
        {"stage": 8, "name": "過去対戦レベル分析", "status": "not_applicable_newcomers" if is_newcomer_race else "complete" if reference_available and reference_field_prior_complete and reference_scoring_complete else "partial",
         "reference_race_count": len(reference_rows_by_url),
         "reference_field_prior_coverage": round(reference_field_prior_coverage, 3),
         "reference_scoring_coverage": round(reference_scoring_coverage, 3),
         "reference_races_with_prior_ability_evidence": sum(value > 0 for value in reference_field_prior_coverages),
         "reference_races_with_complete_prior_ability_evidence": sum(value >= 1.0 for value in reference_field_prior_coverages),
         "reference_races_with_complete_scoring_evidence": sum(value >= 1.0 for value in reference_scoring_coverages),
         "direct_head_to_head_horses": direct_h2h_horses,
         "direct_head_to_head_comparisons": direct_h2h_comparisons},
        {"stage": 9, "name": "最終能力ランキング", "status": "complete" if ability_coverage == 1 else "partial"},
        {"stage": 10, "name": "勝率・3着以内率", "status": "complete" if active and all(h.get("win_probability") is not None and h.get("top3_probability") is not None for h in active) and len(active) == len(rows) else "partial", "probability_model": "calibrated" if calibrated else "uncalibrated_estimate", "calibration_races": calibration.get("race_count", 0)},
        {"stage": 11, "name": "能力＋条件総合（無課金ローカル判定）", "status": "pending_assistant_judgment"},
        {"stage": 12, "name": "役割選定（無課金ローカル判定）", "status": "pending_assistant_judgment"},
        {"stage": 13, "name": "最終予想・購入判断（無課金ローカル判定）", "status": "pending_assistant_judgment"},
    ]
    complete = all(x["status"] in ("complete", "not_applicable_newcomers") for x in stage_rows)
    pace_coverage = (race.get("pace_forecast") or {}).get("coverage", 0.0)
    confidence_points = (
        ability_coverage * 0.30
        + race.get("opponent_level_coverage", 0.0) * 0.25
        + workout_coverage * workout_evidence_coverage * 0.15
        + odds_coverage * 0.10
        + pace_coverage * 0.10
        + (1.0 if bias_status == "verified_override" else 0.0) * 0.10
    )
    confidence_grade = "A" if confidence_points >= 0.85 else "B" if confidence_points >= 0.70 else "C" if confidence_points >= 0.50 else "保留"
    buy_line = []
    return {
        "date": race.get("date") or source_date, "venue": race.get("venue"),
        "race_number": race.get("race_number"), "race_title": race.get("race_title"),
        "conditions": race.get("conditions", {}), "pace_forecast": race.get("pace_forecast"),
        "official_track_conditions": track_condition,
        "race_shape": (race.get("pace_forecast") or {}).get("scenario", "材料不足"),
        "race_confidence_grade": confidence_grade,
        "race_confidence_score": round(confidence_points, 3),
        "probability_calibrated": calibrated,
        "probability_calibration_race_count": calibration.get("race_count", 0) if calibrated else 0,
        "stage_status": stage_rows,
        "execution_complete": all(x["status"] != "pending_assistant_judgment" for x in stage_rows),
        "assistant_judgment_required": False,
        "decision_engine": "local_rules_no_external_api",
        "assistant_judgment_status": "pending",
        "race_key": race_key(race),
        "assistant_handoff": {
            "race_identity": {"date": race.get("date") or source_date, "venue": race.get("venue"), "race_number": race.get("race_number")},
            "race_conditions": race.get("conditions", {}),
            "race_shape": (race.get("pace_forecast") or {}).get("scenario", "材料不足"),
            "pace_forecast": race.get("pace_forecast"),
            "official_track_conditions": track_condition,
            "track_bias": {"status": bias_status, "note": bias_note, "adjustment": bias},
            "confidence_inputs": {"grade": confidence_grade, "score": round(confidence_points, 3)},
            "all_horses": ranking,
            "advisory_candidate_signals": {k: ([x.get("horse_number") for x in v] if isinstance(v, list) else v.get("horse_number") if isinstance(v, dict) else None) for k, v in candidate_signals.items()},
            "required_decision_schema": {"stage11": {"integrated_assessment": "string", "race_confidence_grade": "A|B|C|保留", "race_shape": "string"}, "stage12": {"axis": ["horse_number"], "expected_value_s": "horse_number|null", "win_bet": "horse_number|null", "hole_s": "horse_number|null", "one_change_longshot": "horse_number|null", "pico": ["horse_number"], "secondary": ["horse_number"]}, "stage13": {"purchase_order": ["all horse_numbers exactly once"], "buy_cutoff_after": "integer", "marks": {"horse_number": "◎|○|▲|△|☆|消|"}, "conclusion": "string"}}
        },
        "evidence_complete": complete,
        "complete": complete,
        "final_marks": [],
        "conclusion": {
            "axis": [], "expected_value_s": None, "win_bet": "未判断", "hole_s": None,
            "one_change_longshot": None, "betting_status": "assistant_judgment_pending",
        },
        "coverage": {"ability": round(ability_coverage, 3), "workout_scores": round(workout_coverage, 3),
                     "workout_evidence": round(workout_evidence_coverage, 3),
                     "workout_videos": round(workout_video_coverage, 3),
                     "odds": round(odds_coverage, 3), "opponent_level": race.get("opponent_level_coverage", 0),
                     "official_track_conditions": "matched" if track_condition_matched else "missing_or_stale",
                     "gate": round(gate_coverage, 3), "carried_weight": round(carried_weight_coverage, 3),
                     "jockey": round(jockey_coverage, 3), "horse_weight": round(horse_weight_coverage, 3),
                     "direct_head_to_head_horses": direct_h2h_horses,
                     "direct_head_to_head_comparisons": direct_h2h_comparisons,
                     "day_bias": bias_status},
        "hard_elimination_candidates": [h.get("horse_name") for h in hard_eliminations],
        "roles": {"axis": [], "expected_value_s": None, "win_bet": None, "hole_s": None, "one_change_longshot": None, "pico": [], "secondary": []},
        "candidate_signals": {k: ([x.get("horse_name") for x in v] if isinstance(v, list) else v.get("horse_name") if isinstance(v, dict) else None) for k, v in candidate_signals.items()},
        "ranking": ranking,
        "buy_line": buy_line,
        "limitations": [
            "勝率・3着以内率はPlackett-Luceシミュレーションによる未校正推定値。過去開催のバックテスト校正が必要。",
            "調教点・単勝オッズ・当日馬場バイアスは入力データがない場合は算出・認定しない。",
            "枠番・斤量・騎手・馬体重はJRA出馬表から取得し、取得率を表示する。騎手成績・馬体重推移の独立評価は未実装のため、数値補正は行わない。",
            "期待値S・穴Sは実オッズとモデル確率が揃い、閾値を満たす場合だけ認定する。",
            "工程⑪〜⑬は外部APIなしのローカルルールで出力する。LLM判断とは区別し、根拠不足・未校正確率の制約を維持する。",
        ],
    }



def build_local_decision(result):
    """Build conservative stages 11-13 with deterministic rules only; no external API."""
    horses = result.get("ranking", [])
    if not horses:
        raise ValueError("local decision requires at least one runner")
    def number_or(value, fallback=0.0):
        parsed = as_float(value)
        return fallback if parsed is None else parsed

    # Keep ability as the dominant factor, while letting verified conditions,
    # top-three probability, peak performance and independent workout evidence
    # influence the purchase order. Missing evidence contributes zero rather
    # than receiving an invented neutral score.
    workout_rows = sorted(
        [h for h in horses if number_or(h.get("workout_score"), -1) >= 0],
        key=lambda h: number_or(h.get("workout_score"), -1),
        reverse=True,
    )
    workout_rank = {
        str(h.get("horse_number")): (len(workout_rows) - i) / len(workout_rows) * 100
        for i, h in enumerate(workout_rows)
    }
    race_title = str(result.get("race_title") or "")
    young_debut_or_maiden = "2歳" in race_title and (
        "新馬" in race_title or "未勝利" in race_title
    )
    def purchase_priority(h):
        ability = number_or(h.get("final_score"), -1)
        top3 = number_or(h.get("top3_probability"), 0.0) * 100
        peak = number_or(h.get("past_run_peak"), 0.0)
        workout = workout_rank.get(str(h.get("horse_number")))
        workout_term = workout if workout is not None else 0.0
        condition = number_or(h.get("condition_adjusted_score"), ability)
        if young_debut_or_maiden:
            # Workout evidence is stronger for 2yo debut/maiden role selection,
            # but it never changes the underlying ability ranking.
            weights = (0.60, 0.10, 0.08, 0.07, 0.15)
        else:
            weights = (0.65, 0.15, 0.10, 0.07, 0.03)
        return (
            weights[0] * ability + weights[1] * condition
            + weights[2] * top3 + weights[3] * peak
            + weights[4] * workout_term
        )
    ranked = sorted(
        horses,
        key=lambda h: (
            purchase_priority(h),
            number_or(h.get("final_score"), -1),
            number_or(h.get("past_run_average"), -1),
        ),
        reverse=True,
    )
    calibrated = bool(result.get("probability_calibrated", False))
    signals = role_selection(horses, calibrated=calibrated)
    # Secondary (紐) selection is not a mechanical slice of ability rank:
    # candidate eligibility uses top-three chance or a retained peak, then
    # this integrated condition-aware ordering determines the shortlist.
    signals["secondary_candidates"] = sorted(
        signals.get("secondary_candidates") or [],
        key=purchase_priority,
        reverse=True,
    )[:5]
    # Select axis candidates from the integrated order, not the raw ability
    # ranking alone. The ability score remains the largest component.
    axis_rows = ranked[:min(3, len(horses))]
    if len(axis_rows) < 2:
        axis_rows = ranked[:min(2, len(horses))]
    number = lambda h: str(h.get("horse_number"))
    order = [number(h) for h in ranked]
    marks = {number(h): "" for h in horses}
    if axis_rows:
        marks[number(axis_rows[0])] = "◎"
    if len(axis_rows) > 1:
        marks[number(axis_rows[1])] = "○"
    for h in ranked[2:]:
        n = number(h)
        if h in (signals.get("secondary_candidates") or []) and not marks[n]:
            marks[n] = "△"
        if h in (signals.get("pico") or []) and not marks[n]:
            marks[n] = "☆"
    top = ranked[0]
    shape = result.get("race_shape") or "展開材料不足"
    confidence = result.get("race_confidence_grade") or "保留"
    assessment = (
        f"能力順位1位は{top.get('horse_name')}。"
        f"能力・展開・馬場・オッズの順で評価。"
        "最終役割は既存スコアと根拠データに基づくルール判定。"
        "未校正確率では期待値S・穴Sを認定しない。"
    )
    return {
        "race_key": result.get("race_key"),
        "decision_source": "local_rules",
        "stage11": {
            "integrated_assessment": assessment,
            "race_confidence_grade": confidence,
            "race_shape": shape,
        },
        "stage12": {
            "axis": [number(h) for h in axis_rows],
            "expected_value_s": number(signals["expected_value_s"]) if calibrated and signals.get("expected_value_s") else None,
            "win_bet": number(signals["win_bet"]) if calibrated and signals.get("win_bet") else None,
            "hole_s": number(signals["hole_s"]) if calibrated and signals.get("hole_s") else None,
            "one_change_longshot": number(signals["one_change_longshot"]) if signals.get("one_change_longshot") else None,
            "pico": [number(h) for h in (signals.get("pico") or [])[:5]],
            "secondary": [number(h) for h in (signals.get("secondary_candidates") or [])[:5]],
        },
        "stage13": {
            "purchase_order": order,
            "buy_cutoff_after": min(5, len(order)),
            "marks": marks,
            "conclusion": (
                f"無課金ローカル判定。軸候補は"
                + "・".join(h.get("horse_name", "") for h in axis_rows)
                + "。未校正確率のため期待値S・穴Sは認定しない。"
            ),
        },
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--ranking", default="jra_provisional_ranking.json")
    p.add_argument("--market", default="")
    p.add_argument("--workouts", default="")
    p.add_argument("--workout-videos", default="")
    p.add_argument("--track-bias", default="")
    p.add_argument("--track-conditions", default="")
    p.add_argument("--calibration", default="")
    p.add_argument("--assistant-decisions", default="", help="JSON containing explicit manual stage11-13 decisions")
    p.add_argument("--output", default="jra_classic_prediction.json")
    args = p.parse_args()
    ranking = read_json(args.ranking)
    market = read_json(args.market)
    workouts = read_json(args.workouts)
    workout_videos = read_json(args.workout_videos)
    bias = read_json(args.track_bias)
    track_conditions = read_json(args.track_conditions)
    calibration = read_json(args.calibration)
    races = [build_race(r, i, market, workouts, workout_videos, bias, track_conditions, calibration, ranking.get("target_date_cutoff"))
             for i, r in enumerate(ranking.get("races", []))]
    races = [r for r in races if r]
    decisions_doc = read_json(args.assistant_decisions)
    decision_rows = decisions_doc.get("races", [])
    if not decision_rows:
        decision_rows = [build_local_decision(race) for race in races]
    if not isinstance(decision_rows, list):
        raise ValueError("manual decisions document must contain a races list")
    decisions_by_key = {}
    for decision in decision_rows:
        if not isinstance(decision, dict) or not decision.get("race_key"):
            raise ValueError("each manual decision must be an object with race_key")
        key = decision["race_key"]
        if key in decisions_by_key:
            raise ValueError(f"duplicate manual decision race_key: {key}")
        decisions_by_key[key] = decision
    known_race_keys = {race.get("race_key") for race in races}
    unknown_decisions = sorted(set(decisions_by_key) - known_race_keys)
    if unknown_decisions:
        raise ValueError(f"manual decisions reference unknown races: {unknown_decisions}")
    if len(known_race_keys) != len(races):
        raise ValueError("input contains duplicate race identities; race_key must be unique")
    for race in races:
        decision = decisions_by_key.get(race.get("race_key"))
        if decision:
            finalize_with_assistant_decision(race, decision)
            race["assistant_judgment_status"] = "complete"
    complete_count = sum(r["complete"] for r in races)
    execution_count = sum(r.get("execution_complete", False) for r in races)
    evidence_gaps = []
    for stage in range(1, 14):
        stage_rows = [x for race in races for x in race.get("stage_status", []) if x.get("stage") == stage]
        incomplete = sum(x.get("status") not in ("complete", "not_applicable_newcomers") for x in stage_rows)
        if incomplete:
            evidence_gaps.append({
                "stage": stage,
                "name": stage_rows[0].get("name") if stage_rows else f"stage_{stage}",
                "races_with_evidence_gaps": incomplete,
            })
    output = {
        "schema_version": "1.1.0",
        "framework": "オークスAIクラシック基礎",
        "priority": ["能力", "展開", "馬場バイアス補正", "オッズ期待値"],
        "status": "complete" if races and complete_count == len(races) else "PARTIAL_EVIDENCE",
        "execution_status": "complete" if races and execution_count == len(races) else "partial_execution",
        "race_count": len(races), "fully_completed_races": complete_count,
        "execution_completed_races": execution_count, "evidence_gaps": evidence_gaps,
        "stage_count": 13, "decision_stages": [11, 12, 13], "decision_engine": "local_rules_no_external_api", "races": races,
        "probability_method": "Plackett-Luce Monte Carlo 5,000 trials; temperature=" + str(calibration.get("temperature")) if calibration.get("validated") is True and calibration.get("race_count", 0) >= 100 else "Plackett-Luce Monte Carlo 5,000 trials; uncalibrated estimate",
    }
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": output["status"], "execution_status": output["execution_status"],
                      "races": len(races), "execution_completed_races": execution_count,
                      "fully_completed_races": complete_count, "evidence_gaps": evidence_gaps,
                      "local_or_manual_decision_races": sum(r.get("assistant_judgment_status") == "complete" for r in races),
                      "output": args.output},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
