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
    ("中山", "芝"): {"front": 1.5, "closer": -0.5, "note": "内4頭目まで・イン前有利。外を回す差しは割引"},
    ("中山", "ダート"): {"front": 1.0, "closer": -0.25, "note": "前有利。ハイペースなら差しを許容"},
    ("阪神", "ダート"): {"front": 0.0, "closer": 0.0, "note": "フラット"},
    ("中京", "芝"): {"front": 0.0, "closer": 0.0, "note": "フラット寄り。真ん中〜外をやや評価"},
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
    roles = role_selection(ranking, calibrated=calibrated)
    axis_ids = {(h.get("horse_number"), h.get("horse_name")) for h in roles["axis"]}
    role_map = {
        "expected_value_s": roles["expected_value_s"],
        "hole_s": roles["hole_s"],
        "one_change_longshot": roles["one_change_longshot"],
    }
    for h in ranking:
        identity = (h.get("horse_number"), h.get("horse_name"))
        h["roles"] = {
            "axis": identity in axis_ids,
            "expected_value_s": role_map["expected_value_s"] is h,
            "hole_s": role_map["hole_s"] is h,
            "one_change_longshot": role_map["one_change_longshot"] is h,
            "pico": any(x is h for x in roles["pico"]),
            "secondary_candidate": any(x is h for x in roles.get("secondary_candidates", [])),
        }
    # Elimination is conservative: unknown-history/debut horses are never hard-eliminated.
    hard_eliminations = []
    if len(active) >= 5:
        cutoff = sorted(h["final_score"] for h in active)[max(0, int(len(active) * 0.25) - 1)]
        for h in ranking:
            if h.get("final_score") is not None and h["final_score"] <= cutoff:
                if (h.get("past_run_peak") or 0) < field_avg - 5 and (h.get("opponent_level_peak") or 0) < 65:
                    hard_eliminations.append(h)
    for h in ranking:
        if h.get("horse_name") in [x.get("horse_name") for x in hard_eliminations]:
            h["final_mark"] = "消"
        elif h.get("classic_rank") == 1:
            h["final_mark"] = "◎"
        elif h.get("classic_rank") == 2:
            h["final_mark"] = "○"
        elif h.get("classic_rank") == 3:
            h["final_mark"] = "▲"
        elif h.get("classic_rank") is not None and h["classic_rank"] <= 8:
            h["final_mark"] = "△"
        else:
            h["final_mark"] = ""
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
    reference_available = race.get("opponent_level_coverage", 0) >= 0.8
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
        {"stage": 8, "name": "過去対戦レベル分析", "status": "not_applicable_newcomers" if is_newcomer_race else "complete" if reference_available else "partial",
         "direct_head_to_head_horses": direct_h2h_horses,
         "direct_head_to_head_comparisons": direct_h2h_comparisons},
        {"stage": 9, "name": "最終能力ランキング", "status": "complete" if ability_coverage == 1 else "partial"},
        {"stage": 10, "name": "勝率・3着以内率", "status": "complete" if active and calibration.get("validated") is True and calibration.get("race_count", 0) >= 100 else "model_estimate", "calibration_races": calibration.get("race_count", 0), "calibration": "out-of-sample calibrated" if calibration.get("validated") is True and calibration.get("race_count", 0) >= 100 else "未校正推定値"},
        {"stage": 11, "name": "能力＋条件総合", "status": "complete" if sum(h.get("condition_fit_score") is not None for h in rows) / len(rows) >= 0.8 else "partial"},
        {"stage": 12, "name": "役割選定", "status": "complete" if odds_coverage == 1 and calibrated else "partial_probability_calibration" if odds_coverage == 1 else "partial_market_data_missing", "roles": {k: (v.get("horse_name") if isinstance(v, dict) else [x.get("horse_name") for x in v] if isinstance(v, list) else None) for k, v in roles.items()}},
        {"stage": 13, "name": "最終予想", "status": "complete" if odds_coverage == 1 and workout_coverage == 1 and workout_evidence_coverage >= 0.7 and bias_status == "verified_override" and ability_coverage == 1 and calibration.get("validated") is True and calibration.get("race_count", 0) >= 100 and course_fields_present else "partial", "odds_coverage": round(odds_coverage, 3)},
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
    buy_candidates = roles["axis"] + [x for x in
        [roles["expected_value_s"], roles["hole_s"], roles["one_change_longshot"]] if x]
    buy_candidates += roles.get("secondary_candidates", [])
    buy_line = []
    seen_horses = set()
    for horse in buy_candidates:
        identity = (horse.get("horse_number"), horse.get("horse_name"))
        if identity not in seen_horses:
            seen_horses.add(identity)
            buy_line.append(horse.get("horse_name"))
        if len(buy_line) >= 5:
            break
    return {
        "date": race.get("date") or source_date, "venue": race.get("venue"),
        "race_number": race.get("race_number"), "race_title": race.get("race_title"),
        "conditions": race.get("conditions", {}), "pace_forecast": race.get("pace_forecast"),
        "official_track_conditions": track_condition,
        "race_shape": (race.get("pace_forecast") or {}).get("scenario", "材料不足"),
        "race_confidence_grade": confidence_grade,
        "race_confidence_score": round(confidence_points, 3),
        "stage_status": stage_rows,
        "execution_complete": len(stage_rows) == 13,
        "evidence_complete": complete,
        "complete": complete,
        "final_marks": [{"horse_name": h.get("horse_name"), "horse_number": h.get("horse_number"),
                         "mark": h.get("final_mark"), "roles": h.get("roles", {})} for h in ranking],
        "conclusion": {
            "axis": [h.get("horse_name") for h in roles["axis"]],
            "expected_value_s": roles["expected_value_s"].get("horse_name") if roles["expected_value_s"] else None,
            "expected_value_candidate": roles["expected_value_candidate"].get("horse_name") if roles["expected_value_candidate"] else None,
            "win_bet": "可能" if roles["win_bet"] else "不可／校正済み確率または条件未達",
            "hole_s": roles["hole_s"].get("horse_name") if roles["hole_s"] else None,
            "hole_candidate": roles["hole_candidate"].get("horse_name") if roles["hole_candidate"] else None,
            "one_change_longshot": roles["one_change_longshot"].get("horse_name") if roles["one_change_longshot"] else None,
            "betting_status": "market_evidence_available" if odds_coverage == 1 else "odds_missing_or_partial",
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
        "roles": {k: (v.get("horse_name") if isinstance(v, dict) else [x.get("horse_name") for x in v] if isinstance(v, list) else None) for k, v in roles.items()},
        "ranking": ranking,
        "buy_line": buy_line,
        "limitations": [
            "勝率・3着以内率はPlackett-Luceシミュレーションによる未校正推定値。過去開催のバックテスト校正が必要。",
            "調教点・単勝オッズ・当日馬場バイアスは入力データがない場合は算出・認定しない。",
            "枠番・斤量・騎手・馬体重はJRA出馬表から取得し、取得率を表示する。騎手成績・馬体重推移の独立評価は未実装のため、数値補正は行わない。",
            "期待値S・穴Sは実オッズとモデル確率が揃い、閾値を満たす場合だけ認定する。",
        ],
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
        "stage_count": 13, "races": races,
        "probability_method": "Plackett-Luce Monte Carlo 5,000 trials; temperature=" + str(calibration.get("temperature")) if calibration.get("validated") is True and calibration.get("race_count", 0) >= 100 else "Plackett-Luce Monte Carlo 5,000 trials; uncalibrated estimate",
    }
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": output["status"], "execution_status": output["execution_status"],
                      "races": len(races), "execution_completed_races": execution_count,
                      "fully_completed_races": complete_count, "evidence_gaps": evidence_gaps,
                      "output": args.output},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
