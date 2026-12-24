#!/usr/bin/env python3
"""新オークスAI: completed stage-1 ranking -> automatic stages 2-12.

Stage 1 is immutable input. This module deliberately never calls the legacy
build_race()/build_local_decision(), because those functions rebuild stage-1
scores. No paid API or OpenAI API is used.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
from pathlib import Path
from typing import Any

import jra_classic_prediction as classic
import jra_provisional_ranking as provisional

STAGE_NAMES = {
    2: "展開・ペース判断", 3: "馬場・コース・距離・枠順適性",
    4: "参考レースによる能力評価の再確認・修正", 5: "勝率・3着以内率算出",
    6: "期待値ランキング", 7: "単勝評価", 8: "過去対戦レベルランキング",
    9: "調教ランキング", 10: "能力と今回条件の総合評価",
    11: "役割選定", 12: "最終予想",
}


def load_json(path: str) -> dict[str, Any]:
    if not path:
        return {}
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def horse_no(h: dict[str, Any]) -> str:
    value = h.get("horse_number") or h.get("馬番")
    return str(value) if value is not None else ""


def num(value: Any) -> float | None:
    return classic.as_float(value)


def status(stage: int, evidence_complete: bool, **fields: Any) -> dict[str, Any]:
    return {"stage": stage, "name": STAGE_NAMES[stage],
            "status": "complete" if evidence_complete else "partial",
            "execution_status": "complete", **fields}


def external_row(document: dict[str, Any], horse: dict[str, Any]) -> dict[str, Any]:
    horses = document.get("horses") or {}
    return horses.get(horse_no(horse)) or horses.get(horse.get("horse_name")) or {}


def preserve_stage1(rows: list[dict[str, Any]]) -> None:
    for h in rows:
        score = num(h.get("provisional_score"))
        if score is None:
            score = num(h.get("condition_adjusted_score"))
        if score is None:
            score = num(h.get("final_score"))
        h["stage1_score"] = score
        h["stage1_rank"] = h.get("rank", h.get("classic_rank"))
        h["final_score"] = score
        h["stage1_score_preserved"] = True


def merge_inputs(rows: list[dict[str, Any]], race: dict[str, Any],
                 data: dict[str, Any]) -> None:
    for h in rows:
        odds = external_row(data.get("market") or {}, h)
        if isinstance(odds, (int, float)):
            odds = {"win_odds": odds}
        if h.get("win_odds") is None:
            h["win_odds"] = num(odds.get("win_odds", odds.get("単勝オッズ")))
        if h.get("gate_number") is None:
            h["gate_number"] = num(odds.get("gate_number"))
        workout = external_row(data.get("workouts") or {}, h)
        if isinstance(workout, (int, float)):
            workout = {"score": workout}
        if h.get("workout_score") is None and isinstance(workout, dict):
            h["workout_score"] = num(workout.get("score"))
            h["workout_confidence"] = num(workout.get("confidence"))
            h["workout_evidence"] = workout.get("evidence", [])
            h["workout_status"] = workout.get("status", "external_input")
        video_key = "|".join(str(x or "") for x in (
            race.get("date"), race.get("venue"), race.get("race_number"), horse_no(h)
        ))
        video = ((data.get("workout_videos") or {}).get("horses") or {}).get(video_key, {})
        h["workout_video_available"] = bool(video.get("video_available"))
        odds_value = num(h.get("win_odds"))
        h["win_odds"] = odds_value
        h["workout_score"] = num(h.get("workout_score"))
        h["workout_confidence"] = num(h.get("workout_confidence"))
        for numeric_key in ("past_run_peak", "past_run_average", "recent_score", "trend",
                            "past_run_consistency", "opponent_level_average", "opponent_level_peak",
                            "pace_fit_score", "condition_fit_score", "draw_fit_score"):
            if numeric_key in h:
                h[numeric_key] = num(h.get(numeric_key))
        h["market_implied_probability"] = round(1 / odds_value, 6) if odds_value and odds_value > 0 else None


def probability_stage(rows: list[dict[str, Any]], race: dict[str, Any],
                      data: dict[str, Any]) -> tuple[bool, int]:
    calibration = data.get("calibration") or {}
    calibrated = calibration.get("validated") is True and int(calibration.get("race_count", 0) or 0) >= 100
    temperature = num(calibration.get("temperature")) if calibrated else 5.5
    temperature = temperature or 5.5
    active = [h for h in rows if h.get("probability_basis_score") is not None]
    for h in rows:
        h.update({"win_probability": None, "top3_probability": None,
                  "win_probability_band": "未算出", "expected_value": None})
    if not active:
        return calibrated, 0
    probs = classic.stable_softmax([h["probability_basis_score"] for h in active], temperature)
    date = str(race.get("date") or data.get("source_date") or "")
    seed = sum(ord(ch) for ch in f"{date}|{race.get('venue')}|{race.get('race_number')}")
    wins, top3 = classic.simulated_top3(probs, seed, trials=10000)
    for h, pwin, p3 in zip(active, wins, top3):
        h["win_probability"] = round(pwin, 4)
        h["top3_probability"] = round(p3, 4)
        h["win_probability_band"] = classic.probability_band(pwin)
        odds = num(h.get("win_odds"))
        h["expected_value"] = round(pwin * odds, 3) if odds and odds > 0 else None
    return calibrated, len(active)


def build_probability_basis(rows: list[dict[str, Any]], race: dict[str, Any]) -> None:
    """Stage 5: use ability plus pace/track/course evidence, not workout evidence."""
    title = str(race.get("race_title") or "")
    young = "2歳" in title and ("新馬" in title or "未勝利" in title)
    for h in rows:
        base = num(h.get("stage1_score"))
        if base is None:
            h["probability_basis_score"] = None
            continue
        delta = 0.0
        pace = num(h.get("pace_fit_score"))
        if pace is not None:
            if pace >= 85: delta += .75
            elif pace <= 55: delta -= .75
        fit, draw = num(h.get("condition_fit_score")), num(h.get("draw_fit_score"))
        if young:
            if fit is not None:
                if fit >= 85: delta += 1.5
                elif fit >= 75: delta += .75
                elif fit < 55: delta -= 1.5
                elif fit < 65: delta -= .75
            if draw is not None:
                if draw >= 80: delta += .75
                elif draw < 50: delta -= .75
        elif h.get("draw_fit_source") and draw is not None:
            if draw >= 85: delta += .25
            elif draw <= 60: delta -= .25
        bias = num(h.get("verified_day_bias_signal"))
        if bias is not None:
            if bias >= 1: delta += .5
            elif bias <= -.5: delta -= .5
        h["probability_basis_score"] = round(base + max(-3.0, min(3.0, delta)), 2)


def condition_stage(rows: list[dict[str, Any]], race: dict[str, Any],
                    data: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
    bias, note, bias_status = classic.track_bias_for_race(race, data.get("bias") or {})
    conditions = race.get("conditions") or {}
    has_conditions = bool(conditions.get("surface") and conditions.get("distance_m")
                          and (conditions.get("direction") or conditions.get("course_variant")))
    variant = str(conditions.get("course_variant") or "")
    inside_front = variant == "内" and ("イン前" in str(note or "") or "内回り" in str(note or ""))
    outside_closer = variant == "外" and "外差し" in str(note or "")
    for h in rows:
        for key in ("condition_fit_score", "draw_fit_score", "track_bias_adjustment"):
            h[key] = num(h.get(key))
        gate = num(h.get("gate_number"))
        if h.get("draw_fit_score") is None and gate is not None and 1 <= gate <= 8:
            style = str(h.get("running_style") or "")
            if inside_front:
                score = {1: 92, 2: 90, 3: 88, 4: 85, 5: 78, 6: 72, 7: 65, 8: 60}[int(gate)]
                if style in ("逃げ", "先行") and gate <= 4:
                    score += 3
                elif style in ("差し", "追込") and gate <= 2:
                    score -= 3
            elif outside_closer:
                score = {1: 60, 2: 64, 3: 68, 4: 72, 5: 78, 6: 84, 7: 88, 8: 90}[int(gate)]
                if style in ("差し", "追込") and gate >= 6:
                    score += 3
                elif style in ("逃げ", "先行") and gate >= 7:
                    score -= 3
            else:
                score = 75
            h["draw_fit_score"] = round(max(50, min(95, score)), 1)
            h["draw_fit_source"] = "user gate number + verified course-specific track bias"
        style = h.get("running_style")
        h["verified_day_bias_signal"] = (
            classic.style_adjustment(style, bias)
            if bias and bias_status == "verified_override" else None
        )
        h["condition_evidence_available"] = any(
            h.get(k) is not None for k in ("condition_fit_score", "draw_fit_score", "track_bias_adjustment")
        )
    official = race.get("official_track_condition") or {}
    return bias or {}, note, bias_status if has_conditions else "course_metadata_incomplete"


def official_condition_context(race: dict[str, Any], data: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    if race.get("official_track_condition") and race.get("track_condition_status") == "matched":
        return race["official_track_condition"], "matched_stage1_official_data"
    document = data.get("track_conditions") or {}
    venue = (document.get("venues") or {}).get(race.get("venue"), {})
    raw_date = str(race.get("date") or "")
    digits = "".join(ch for ch in raw_date if ch.isdigit())[:8]
    iso_date = f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}" if len(digits) == 8 else raw_date
    matched = (
        venue.get("matches_target_date") is True
        and str(venue.get("meeting_date") or "") == iso_date
        and str(document.get("target_date") or "") == iso_date
    )
    return (venue, "matched_external_official_data") if matched else (None, "missing_or_stale")


def review_reference_runs(rows: list[dict[str, Any]], race: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    report = []
    complete_count = 0
    for h in rows:
        runs = h.get("past_runs") or []
        scored = [r for r in runs if num(r.get("score")) is not None]
        reviewed_runs = []
        all_missing = []
        for run in runs:
            ev = run.get("evidence") or {}
            missing = ev.get("missing_evidence") or []
            all_missing.extend(missing)
            pace = ev.get("pace_evidence") or {}
            position = ev.get("position_evidence") or {}
            effort = ev.get("effort_evidence") or {}
            reviewed_runs.append({
                "race_summary": run.get("race_summary"),
                "race_url": run.get("race_url"),
                "score": run.get("score"),
                "scoring_status": ev.get("scoring_status", run.get("status")),
                "finish": ev.get("finish"),
                "field_size": ev.get("field_size"),
                "margin_lengths": ev.get("gap_lengths"),
                "race_level": ev.get("race_level"),
                "race_level_coverage": ev.get("race_level_coverage"),
                "verified_weight": ev.get("verified_weight"),
                "pace_shape": pace.get("pace_shape"),
                "early_position_ratio": pace.get("early_position_ratio"),
                "corner_positions": position,
                "final_3f": effort.get("final_3f"),
                "dimension_scores": ev.get("dimension_raw_scores"),
                "missing_evidence": missing,
            })
        history_retrieval_complete = provisional.history_retrieval_is_complete(
            h, str(race.get("race_title") or ""), race.get("conditions") or {}
        )
        past_run_scoring_complete = len(scored) == len(runs)
        review_complete = history_retrieval_complete and past_run_scoring_complete
        if review_complete:
            complete_count += 1
        coverage = h.get("coverage") or {}
        flags = []
        trend = num(h.get("trend", h.get("past_run_trend")))
        if trend is not None and trend >= 8:
            flags.append("近走上昇傾向")
        elif trend is not None and trend <= -8:
            flags.append("近走下降傾向")
        peak, average = num(h.get("past_run_peak")), num(h.get("past_run_average"))
        opponent = num(h.get("opponent_level_average"))
        if peak is not None and average is not None and peak - average >= 12:
            flags.append("最高点と平均点に大きな差。一発性能を別途保持")
        if opponent is not None and opponent >= 65:
            flags.append("対戦相手水準の裏付けが強い")
        if scored and len(all_missing) > 0:
            flags.append("参考レースの一部採点項目に未取得根拠あり")
        report.append({
            "horse_number": horse_no(h), "horse_name": h.get("horse_name"),
            "reference_race_count": len(runs), "scored_run_count": len(scored),
            "history_retrieval_complete": history_retrieval_complete,
            "past_run_scoring_complete": past_run_scoring_complete,
            "reference_review_complete": review_complete,
            "required_past_runs": coverage.get("required_past_runs"),
            "history_total_starts": h.get("history_total_starts"),
            "peak": h.get("past_run_peak"), "average": h.get("past_run_average"),
            "recent": h.get("recent_score", h.get("past_run_latest")),
            "trend": h.get("trend", h.get("past_run_trend")),
            "consistency": h.get("past_run_consistency"),
            "review_flags": flags,
            "missing_evidence": sorted(set(all_missing)),
            "reference_races": reviewed_runs,
            "stage1_score_changed": False,
        })
    return report, complete_count == len(rows)


def opponent_grade(value: float | None) -> str:
    if value is None: return "未評価"
    # Match the official opponent-scoring engine's published score bands.
    if value >= 85: return "最上位"
    if value >= 72: return "高水準・大"
    if value >= 65: return "高水準・中"
    if value >= 58: return "高水準・小"
    if value >= 53: return "標準上位"
    if value >= 47: return "標準"
    return "低め"


def opponent_evidence_ranking(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Use the opponent scorer's average-only global rank as the Stage 8 order."""
    ranked = [
        h for h in rows
        if num(h.get("opponent_level_average")) is not None
        and num(h.get("opponent_level_global_rank")) is not None
    ]
    ranked.sort(key=lambda h: num(h.get("opponent_level_global_rank")))
    result = [
        {
            "rank": int(num(h.get("opponent_level_global_rank"))),
            "horse_number": horse_no(h),
            "horse_name": h.get("horse_name"),
            "score": num(h.get("opponent_level_average")),
            "evidence_status": "available",
            "global_rank": int(num(h.get("opponent_level_global_rank"))),
        }
        for h in ranked
    ]
    ranked_ids = {id(h) for h in ranked}
    for h in rows:
        if id(h) in ranked_ids:
            continue
        average = num(h.get("opponent_level_average"))
        result.append({
            "rank": None,
            "horse_number": horse_no(h),
            "horse_name": h.get("horse_name"),
            "score": average,
            "evidence_status": "rank_missing" if average is not None else "not_available",
            "global_rank": None,
        })
    return result


def evidence_ranking(rows: list[dict[str, Any]], key: str,
                     tie_keys: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    valid = [h for h in rows if num(h.get(key)) is not None]
    valid.sort(key=lambda h: tuple(
        num(h.get(k)) if num(h.get(k)) is not None else -1 for k in (key,) + tie_keys
    ), reverse=True)
    result = [{"rank": i + 1, "horse_number": horse_no(h), "horse_name": h.get("horse_name"),
               "score": num(h.get(key)), "evidence_status": "available"} for i, h in enumerate(valid)]
    result.extend({"rank": None, "horse_number": horse_no(h), "horse_name": h.get("horse_name"),
                   "score": None, "evidence_status": "not_available"}
                  for h in rows if num(h.get(key)) is None)
    return result


def integrate_today(rows: list[dict[str, Any]], race: dict[str, Any]) -> list[dict[str, Any]]:
    title = str(race.get("race_title") or "")
    young = "2歳" in title and ("新馬" in title or "未勝利" in title)
    for h in rows:
        base = num(h.get("stage1_score"))
        if base is None:
            h.update({"today_adjustment": None, "today_integrated_score": None,
                      "today_fit_reasons": ["能力点未算出"]})
            continue
        delta, reasons = 0.0, []
        fit, draw = num(h.get("condition_fit_score")), num(h.get("draw_fit_score"))
        pace, workout = num(h.get("pace_fit_score")), num(h.get("workout_score"))
        workout_confidence = num(h.get("workout_confidence")) or 0.0
        opp = num(h.get("opponent_level_average"))
        # Non-2yo stage-1 scores already include condition-fit/draw corrections.
        # Only 2yo scores keep these dimensions separate, so only those races
        # may use them again in today's contextual assessment.
        if young and fit is not None:
            if fit >= 85: delta += 1.5; reasons.append("今回条件適性が高い（能力点とは独立）")
            elif fit >= 75: delta += .75; reasons.append("今回条件適性が良好（能力点とは独立）")
            elif fit < 55: delta -= 1.5; reasons.append("今回条件適性に不安（能力点とは独立）")
            elif fit < 65: delta -= .75; reasons.append("今回条件適性はやや不安（能力点とは独立）")
        if young and draw is not None:
            if draw >= 80: delta += .75; reasons.append("枠・位置取り適性が良好（能力点とは独立）")
            elif draw < 50: delta -= .75; reasons.append("枠・位置取りに不安（能力点とは独立）")
        elif not young and h.get("draw_fit_source") and draw is not None:
            if draw >= 85: delta += .5; reasons.append("当日馬場バイアスに合う枠")
            elif draw <= 60: delta -= .5; reasons.append("当日馬場バイアスに合わない枠")
        if pace is not None:
            if pace >= 85: delta += .75; reasons.append("想定ペースとの相性が高い")
            elif pace <= 55: delta -= .75; reasons.append("想定ペースとの相性が低い")
        bias_signal = num(h.get("verified_day_bias_signal"))
        if bias_signal is not None:
            if bias_signal >= 1: delta += .5; reasons.append("確認済み当日バイアスに合う")
            elif bias_signal <= -.5: delta -= .5; reasons.append("確認済み当日バイアスに合わない")
        elif not young and (num(h.get("track_bias_adjustment")) is not None or fit is not None):
            reasons.append("保存済みバイアス・条件補正は①に反映済み。二重加点しない")
        if opp is not None:
            reasons.append("過去対戦水準を確認（能力点に反映済みのため二重加点しない）")
        if workout is not None and workout_confidence >= .7:
            if young:
                if workout >= 90: delta += 1.25; reasons.append("2歳新馬・未勝利で調教内容が強い（高信頼根拠）")
                elif workout >= 80: delta += .75; reasons.append("2歳新馬・未勝利で調教内容が良好（高信頼根拠）")
                elif workout < 60: delta -= .75; reasons.append("2歳新馬・未勝利で調教に不安（高信頼根拠）")
            elif workout >= 90:
                delta += .5; reasons.append("調教が明確に良好（補助評価）")
        elif workout is not None and workout_confidence >= .5:
            if young and workout >= 90:
                delta += .5; reasons.append("2歳新馬・未勝利で調教良好（中信頼・補助評価）")
            elif not young and workout >= 90:
                delta += .25; reasons.append("調教良好（中信頼・補助評価）")
        elif workout is not None:
            reasons.append("調教点はあるが根拠信頼度が低く総合補正には不使用")
        delta = round(max(-4, min(4, delta)), 2)
        h["today_adjustment"] = delta
        h["today_integrated_score"] = round(base + delta, 2)
        h["today_fit_reasons"] = reasons or ["能力点を維持。条件面で明確な上げ下げ材料なし"]
    return sorted(
        [h for h in rows if h.get("today_integrated_score") is not None],
        key=lambda h: (h["today_integrated_score"], h.get("stage1_score") or -1,
                       h.get("win_probability") or 0,
                       num(h.get("past_run_average")) if num(h.get("past_run_average")) is not None else -1),
        reverse=True,
    ) + [h for h in rows if h.get("today_integrated_score") is None]


def select_roles(integrated: list[dict[str, Any]], calibrated: bool) -> dict[str, Any]:
    scored = [h for h in integrated if h.get("today_integrated_score") is not None]
    if not scored:
        return {"axis": [], "expected_value_s": None, "win_bet": None, "hole_s": None,
                "one_change_longshot": None, "pico": [], "secondary": []}
    axis_pool = [h for h in scored if h.get("win_probability") is not None]
    axis = axis_pool[:2]
    if len(axis_pool) >= 3 and (
        axis[1]["today_integrated_score"] - axis_pool[2]["today_integrated_score"] <= 2.5
        or (axis_pool[2].get("win_probability") or 0) >= .12
    ):
        axis.append(axis_pool[2])
    if len(axis_pool) >= 4 and len(axis) == 3 and (
        axis[2]["today_integrated_score"] - axis_pool[3]["today_integrated_score"] <= 1.5
    ):
        axis.append(axis_pool[3])
    axis_ids = {horse_no(h) for h in axis}

    ev_pool = [h for h in scored if h.get("expected_value") is not None
               and h.get("market_implied_probability") is not None
               and h.get("win_probability") is not None
               and h["expected_value"] >= 1.05
               and h["win_probability"] > h["market_implied_probability"]]
    expected = max(ev_pool, key=lambda h: h["expected_value"]) if calibrated and ev_pool else None
    win_pool = [h for h in scored if h.get("expected_value") is not None
                and h.get("win_probability") is not None
                and h["win_probability"] >= .08 and h["expected_value"] >= 1.0]
    win_bet = max(win_pool, key=lambda h: (h["win_probability"], h["expected_value"])) if calibrated and win_pool else None
    hole_pool = [h for h in scored if (num(h.get("win_odds")) or 0) >= 8
                 and (num(h.get("top3_probability")) or 0) >= .18
                 and (num(h.get("opponent_level_average")) or -1) >= 70]
    hole = max(hole_pool, key=lambda h: h["top3_probability"] * math.log1p(h["win_odds"])) if calibrated and hole_pool else None
    change_pool = [h for h in scored if (num(h.get("trend")) or -999) >= 8
                   and (num(h.get("workout_score")) or -1) >= 90
                   and (num(h.get("workout_confidence")) or 0) >= .7
                   and (num(h.get("win_odds")) or 0) >= 10]
    change = max(change_pool, key=lambda h: (num(h.get("trend")) or 0, h["today_integrated_score"])) if change_pool else None

    peaks = [num(h.get("past_run_peak")) for h in scored if num(h.get("past_run_peak")) is not None]
    peak_mean = sum(peaks) / len(peaks) if peaks else None
    lower_half = scored[len(scored) // 2:]
    pico_pool = [h for h in lower_half if peak_mean is not None
                 and (num(h.get("past_run_peak")) or -1) >= peak_mean + 4
                 and (num(h.get("opponent_level_peak")) or -1) >= 65]
    pico = sorted(pico_pool, key=lambda h: (
        num(h.get("past_run_peak")) or -1, num(h.get("opponent_level_peak")) or -1,
        num(h.get("past_run_average")) or -1), reverse=True)[:5]

    averages = [num(h.get("past_run_average")) for h in scored if num(h.get("past_run_average")) is not None]
    opponents = [num(h.get("opponent_level_average")) for h in scored if num(h.get("opponent_level_average")) is not None]
    avg_mean = sum(averages) / len(averages) if averages else None
    opp_mean = sum(opponents) / len(opponents) if opponents else None
    secondary_pool = []
    for h in scored:
        if horse_no(h) in axis_ids:
            continue
        peak, avg, opp, top3 = (num(h.get(k)) for k in (
            "past_run_peak", "past_run_average", "opponent_level_average", "top3_probability"))
        signals = {
            "peak": peak is not None and peak_mean is not None and peak >= peak_mean + 2,
            "average": avg is not None and avg_mean is not None and avg >= avg_mean - 2,
            "opponent": opp is not None and opp_mean is not None and opp >= opp_mean - 3,
            "top3": top3 is not None and top3 >= .08,
            "condition": (num(h.get("condition_fit_score")) or -1) >= 75,
            "pace": (num(h.get("pace_fit_score")) or -1) >= 80,
        }
        count = sum(signals.values())
        if count >= 2:
            h["secondary_signal_count"], h["secondary_signals"] = count, signals
            secondary_pool.append(h)
    secondary = sorted(secondary_pool, key=lambda h: (
        h.get("secondary_signal_count", 0),
        num(h.get("past_run_average")) if num(h.get("past_run_average")) is not None else -1,
        num(h.get("past_run_peak")) if num(h.get("past_run_peak")) is not None else -1,
        num(h.get("opponent_level_average")) if num(h.get("opponent_level_average")) is not None else -1,
        num(h.get("top3_probability")) if num(h.get("top3_probability")) is not None else -1,
        num(h.get("today_integrated_score")) if num(h.get("today_integrated_score")) is not None else -1,
    ), reverse=True)[:6]
    return {
        "axis": [horse_no(h) for h in axis],
        "expected_value_s": horse_no(expected) if expected else None,
        "win_bet": horse_no(win_bet) if win_bet else None,
        "hole_s": horse_no(hole) if hole else None,
        "one_change_longshot": horse_no(change) if change else None,
        "pico": [horse_no(h) for h in pico],
        "secondary": [horse_no(h) for h in secondary],
        "candidate_audit": {
            "expected_value_s_candidates": [horse_no(h) for h in ev_pool],
            "hole_s_candidates": [horse_no(h) for h in hole_pool],
            "one_change_candidates": [horse_no(h) for h in change_pool],
            "pico_candidates": [horse_no(h) for h in pico_pool],
            "secondary_candidates": [{"horse_number": horse_no(h),
                                      "signal_count": h.get("secondary_signal_count"),
                                      "signals": h.get("secondary_signals")} for h in secondary_pool],
            "probability_calibrated": calibrated,
        },
    }


def build_new_oakes_race(race: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    source_rows = race.get("ranking") or []
    if not source_rows:
        raise ValueError("stage-1 ranking contains no runners")
    rows = [copy.deepcopy(h) for h in source_rows]
    numbers = [horse_no(h) for h in rows]
    if any(not n for n in numbers) or len(numbers) != len(set(numbers)):
        raise ValueError("stage-1 input must contain unique horse numbers for all runners")

    # Freeze the upstream output: no stage-1 builder or scorer is invoked here.
    preserve_stage1(rows)
    merge_inputs(rows, race, data)
    bias, bias_note, bias_status = condition_stage(rows, race, data)
    official_condition, official_condition_status = official_condition_context(race, data)

    pace = race.get("pace_forecast") or {}
    if not pace.get("scenario") or pace.get("scenario") == "材料不足":
        pace = provisional.forecast_pace(rows)
    pace_complete = bool(pace.get("scenario") and pace.get("scenario") != "材料不足")
    for h in rows:
        h["pace_scenario"] = pace.get("scenario")

    reference_report, reference_complete = review_reference_runs(rows, race)
    build_probability_basis(rows, race)
    calibrated, probability_count = probability_stage(rows, race, data)
    for h in rows:
        pwin, odds = num(h.get("win_probability")), num(h.get("win_odds"))
        if not calibrated or pwin is None or odds is None:
            h["win_bet_assessment"] = "不可"
            h["win_bet_reason"] = "校正済み勝率または実オッズが不足"
        else:
            h["win_bet_assessment"] = "可能" if pwin >= .08 and pwin * odds >= 1 else "不可"
            h["win_bet_reason"] = "校正済み勝率と実オッズの期待値比較"

    ev_scored = [h for h in rows if num(h.get("expected_value")) is not None]
    ev_missing = [h for h in rows if num(h.get("expected_value")) is None]
    ev_scored.sort(key=lambda h: (num(h.get("expected_value")), num(h.get("win_probability")) or 0), reverse=True)
    ev_order = ev_scored + sorted(ev_missing, key=lambda h: num(h.get("stage1_rank")) or 999)
    ev_rank = {horse_no(h): i + 1 for i, h in enumerate(ev_scored)}
    opponent_order = opponent_evidence_ranking(rows)
    workout_order = evidence_ranking(rows, "workout_score", ("workout_confidence",))
    rows_by_no = {horse_no(h): h for h in rows}
    for item in opponent_order:
        h = rows_by_no[item["horse_number"]]
        item["opponent_level_peak"] = h.get("opponent_level_peak")
        item["opponent_level_grade"] = opponent_grade(item["score"])
        item["global_rank"] = h.get("opponent_level_global_rank")
    for item in workout_order:
        h = rows_by_no[item["horse_number"]]
        item["evidence"] = h.get("workout_evidence") or []
        item["confidence"] = h.get("workout_confidence")

    integrated = integrate_today(rows, race)
    roles = select_roles(integrated, calibrated)
    role_sets = {
        "axis": set(roles["axis"]),
        "expected_value_s": {roles["expected_value_s"]} if roles["expected_value_s"] else set(),
        "hole_s": {roles["hole_s"]} if roles["hole_s"] else set(),
        "one_change_longshot": {roles["one_change_longshot"]} if roles["one_change_longshot"] else set(),
        "pico": set(roles["pico"]), "secondary": set(roles["secondary"]),
    }
    integrated_rank = {horse_no(h): i + 1 for i, h in enumerate(integrated)}
    def purchase_key(h: dict[str, Any]) -> tuple[Any, ...]:
        n = horse_no(h)
        primary = any(n in role_sets[k] for k in ("axis", "expected_value_s", "hole_s", "one_change_longshot"))
        secondary_role = any(n in role_sets[k] for k in ("pico", "secondary"))
        return (0 if primary else 1 if secondary_role else 2,
                integrated_rank.get(n, 999),
                num(h.get("expected_value")) if num(h.get("expected_value")) is not None else -1,
                num(h.get("top3_probability")) if num(h.get("top3_probability")) is not None else -1,
                num(h.get("stage1_score")) if num(h.get("stage1_score")) is not None else -1)
    purchase_order = sorted(rows, key=purchase_key)
    cutoff = min(5, len(purchase_order))
    marks = {horse_no(h): "" for h in rows}
    for i, mark in enumerate(("◎", "○", "▲")):
        if i < len(purchase_order):
            marks[horse_no(purchase_order[i])] = mark
    for h in purchase_order[3:]:
        n = horse_no(h)
        if n in role_sets["secondary"] and not marks[n]: marks[n] = "△"
        elif n in role_sets["pico"] and not marks[n]: marks[n] = "☆"
    for h in rows:
        n = horse_no(h)
        h["roles"] = {key: n in values for key, values in role_sets.items()}
        h["final_mark"] = marks[n]
        h["integrated_rank"] = integrated_rank.get(n)

    purchase_rows = []
    for i, h in enumerate(purchase_order):
        role_tags = [tag for key, tag in (
            ("axis", "軸"), ("expected_value_s", "期待値S"), ("hole_s", "穴S"),
            ("one_change_longshot", "一変大穴"), ("pico", "ピコ")
        ) if h["roles"].get(key)]
        purchase_rows.append({
            "priority": i + 1, "horse_number": horse_no(h), "horse_name": h.get("horse_name"),
            "mark": marks[horse_no(h)], "purchase": i < cutoff,
            "role_tags": role_tags, "roles": h["roles"],
            "integrated_score": h.get("today_integrated_score"),
        })

    n = len(rows)
    odds_count = sum(num(h.get("win_odds")) is not None for h in rows)
    opponent_coverage = sum(num(h.get("opponent_level_average")) is not None for h in rows) / n
    workout_coverage = sum(num(h.get("workout_score")) is not None for h in rows) / n
    condition_coverage = sum(num(h.get("condition_fit_score")) is not None for h in rows) / n
    draw_coverage = sum(num(h.get("draw_fit_score")) is not None for h in rows) / n
    stage2 = status(2, pace_complete, pace_forecast=pace)
    stage3 = status(3, bool((race.get("conditions") or {}).get("surface")
                            and (race.get("conditions") or {}).get("distance_m")
                            and (race.get("conditions") or {}).get("direction")
                            and condition_coverage == 1.0 and draw_coverage > 0
                            and bias_status == "verified_override"
                            and official_condition_status.startswith("matched")),
                    day_bias_status=bias_status, day_bias_note=bias_note,
                    official_track_condition_status=official_condition_status,
                    official_track_condition=official_condition,
                    condition_fit_coverage=round(condition_coverage, 3),
                    draw_fit_coverage=round(draw_coverage, 3),
                    per_horse=[{"horse_number": horse_no(h), "horse_name": h.get("horse_name"),
                                "condition_fit_score": h.get("condition_fit_score"),
                                "draw_fit_score": h.get("draw_fit_score"),
                                "verified_day_bias_signal": h.get("verified_day_bias_signal")} for h in rows])
    stage4 = status(4, reference_complete, per_horse=reference_report,
                    ability_score_revision="none_stage1_immutable",
                    review_note="参考レース内容を再確認。①の確定済み能力点は変更しない。")
    stage5 = status(5, probability_count == n,
                    probability_model="Plackett-Luce 10,000 trials",
                    probability_calibrated=calibrated,
                    calibration_races=(data.get("calibration") or {}).get("race_count", 0),
                    probabilities=[{"horse_number": horse_no(h), "horse_name": h.get("horse_name"),
                                    "win_probability": h.get("win_probability"),
                                    "top3_probability": h.get("top3_probability")} for h in rows])
    stage6 = status(6, all(num(h.get("expected_value")) is not None for h in rows),
                    odds_coverage=round(odds_count / n, 3),
                    ranking=[{"rank": ev_rank.get(horse_no(h)), "horse_number": horse_no(h),
                              "horse_name": h.get("horse_name"), "odds": h.get("win_odds"),
                              "win_probability": h.get("win_probability"),
                              "expected_value": h.get("expected_value"),
                              "status": "calculated" if horse_no(h) in ev_rank else "odds_missing"}
                             for h in ev_order])
    stage7 = status(
        7, odds_count == n,
        odds_coverage=round(odds_count / n, 3),
        source=(data.get("market") or {}).get("source"),
        assessments=[{
            "horse_number": horse_no(h),
            "horse_name": h.get("horse_name"),
            "win_odds": h.get("win_odds"),
            "assessment": "取得済み" if num(h.get("win_odds")) is not None else "未取得",
            "reason": "単勝オッズ取得済み。勝率・期待値は後工程で評価"
                      if num(h.get("win_odds")) is not None else "単勝オッズ未取得",
        } for h in rows]
    )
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
    reference_scoring_coverages = [
        float(reference.get("race_strength_coverage", 0.0) or 0.0) + float(reference.get("race_strength_not_applicable_weight", 0.0) or 0.0)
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
    horse_reference_coverages = [
        num(h.get("opponent_level_coverage"))
        for h in rows
        if (num(h.get("opponent_reference_race_count")) or 0) > 0
    ]
    horse_reference_coverage_complete = bool(horse_reference_coverages) and all(
        value is not None and value >= 1.0 for value in horse_reference_coverages
    )
    horse_reference_coverage_average = (
        sum(value for value in horse_reference_coverages if value is not None)
        / len(horse_reference_coverages)
        if horse_reference_coverages else 0.0
    )
    stage8 = status(
        8, opponent_coverage == 1.0 and horse_reference_coverage_complete
        and reference_field_prior_complete and reference_scoring_complete,
        coverage=round(opponent_coverage, 3),
        reference_race_count=len(reference_rows_by_url),
        horse_reference_coverage=round(horse_reference_coverage_average, 3),
        horses_with_complete_reference_coverage=sum(
            value is not None and value >= 1.0 for value in horse_reference_coverages
        ),
        horses_with_reference_history=len(horse_reference_coverages),
        reference_field_prior_coverage=round(reference_field_prior_coverage, 3),
        reference_scoring_coverage=round(reference_scoring_coverage, 3),
        reference_races_with_prior_ability_evidence=sum(
            status_value in ("complete", "partial") or (status_value is None and value > 0)
            for value, status_value in zip(reference_field_prior_coverages, reference_field_prior_statuses)
        ),
        reference_races_with_complete_prior_ability_evidence=sum(
            status_value == "complete" or (status_value is None and value >= 1.0)
            for value, status_value in zip(reference_field_prior_coverages, reference_field_prior_statuses)
        ),
        reference_races_with_no_prior_starts=sum(
            status_value == "not_applicable_no_prior_starts" for status_value in reference_field_prior_statuses
        ),
        reference_races_with_partial_prior_ability_evidence=sum(
            status_value not in ("complete", "not_applicable_no_prior_starts")
            and not (status_value is None and value >= 1.0)
            for value, status_value in zip(reference_field_prior_coverages, reference_field_prior_statuses)
        ),
        reference_races_with_complete_scoring_evidence=sum(value >= 1.0 for value in reference_scoring_coverages),
        ranking=opponent_order, score_added_again=False
    )
    workout_evidence_coverage = sum(
        (num(h.get("workout_confidence")) or 0.0) if num(h.get("workout_score")) is not None else 0.0
        for h in rows
    ) / n
    stage9 = status(9, workout_coverage == 1.0 and workout_evidence_coverage >= .7,
                    coverage=round(workout_coverage, 3),
                    evidence_coverage=round(workout_evidence_coverage, 3),
                    ranking=workout_order, score_added_to_ability_again=False)
    stage10 = status(10, False, execution_status="pending_assistant_judgment",
                     decision_source="ChatGPT_free_handoff_required",
                     machine_draft_ranking=[{"rank": i + 1, "horse_number": horse_no(h),
                                              "horse_name": h.get("horse_name"),
                                              "stage1_ability_score": h.get("stage1_score"),
                                              "context_adjustment": h.get("today_adjustment"),
                                              "integrated_score": h.get("today_integrated_score"),
                                              "reasons": h.get("today_fit_reasons")} for i, h in enumerate(integrated)],
                     method="機械の暫定整理。最終総合評価は①〜⑨を受けたChatGPTが判断する。")
    stage11 = status(11, False, execution_status="pending_assistant_judgment",
                     decision_source="ChatGPT_free_handoff_required",
                     machine_candidate_audit=roles.get("candidate_audit", {}),
                     role_policy="既存基準を維持。基準未達は該当なし。役割重複可。紐は能力順位だけで機械選定しない。",
                     role_limits={"axis": "2〜4頭", "期待値S": "最大1頭", "穴S": "最大1頭",
                                  "一変大穴": "最大1頭", "ピコ": "最大5頭", "紐": "最大6頭"})
    ordered_numbers = [horse_no(h) for h in purchase_order]
    all_included = len(ordered_numbers) == n and set(ordered_numbers) == set(horse_no(h) for h in rows)
    stage12 = status(12, False, execution_status="pending_assistant_judgment",
                     decision_source="ChatGPT_free_handoff_required",
                     machine_draft_purchase_order=purchase_rows, machine_draft_buy_cutoff_after=cutoff,
                     all_runners_available=all_included,
                     note="最終購入順・購入境界線はChatGPTの判断後に確定する。")

    stages = [stage2, stage3, stage4, stage5, stage6, stage7, stage8, stage9, stage10, stage11, stage12]
    evidence_complete = all(s["status"] == "complete" for s in stages)
    confidence_parts = [
        sum(h.get("stage1_score") is not None for h in rows) / n,
        sum(bool(h.get("past_runs")) or h.get("ability_status") == "NO_PAST_RUNS" for h in rows) / n,
        workout_evidence_coverage, odds_count / n, float(pace.get("coverage") or 0),
        condition_coverage, draw_coverage,
        1.0 if bias_status == "verified_override" else .25 if bias_status == "saved_baseline_not_day_verified" else 0.0,
    ]
    confidence_score = round(sum(confidence_parts) / len(confidence_parts), 3)
    confidence = "A" if confidence_score >= .85 else "B" if confidence_score >= .70 else "C" if confidence_score >= .50 else "保留"
    by_no = {horse_no(h): h for h in rows}
    return {
        "date": race.get("date"), "venue": race.get("venue"), "race_number": race.get("race_number"),
        "race_title": race.get("race_title"), "conditions": race.get("conditions") or {},
        "stage_count": 12,
        "stage1": {"status": "complete_external_input", "source": "jra_provisional_ranking.json",
                   "recalculated": False, "runner_count": n,
                   "score_field": "provisional_score/condition_adjusted_score (unchanged)"},
        "stage_status": stages, "stage10": stage10, "stage11": stage11, "stage12": stage12,
        "ranking": rows,
        "ability_ranking": [{"rank": h.get("stage1_rank"), "horse_number": horse_no(h),
                             "horse_name": h.get("horse_name"), "score": h.get("stage1_score")}
                            for h in sorted(rows, key=lambda x: num(x.get("stage1_rank"))
                                            if num(x.get("stage1_rank")) is not None else 999)],
        "opponent_level_ranking": opponent_order, "workout_ranking": workout_order,
        "integrated_ranking": stage10["machine_draft_ranking"],
        "purchase_order": purchase_rows,
        "final_marks": [{"horse_number": horse_no(h), "horse_name": h.get("horse_name"),
                         "mark": marks[horse_no(h)], "roles": h.get("roles")} for h in purchase_order],
        "roles": roles, "buy_line": [], "race_shape": pace.get("scenario", "材料不足"),
        "race_confidence_grade": confidence, "race_confidence_score": confidence_score,
        "probability_calibrated": calibrated, "decision_engine": "free_local_analysis_plus_chatgpt_handoff",
        "assistant_judgment_status": "pending_chatgpt_judgment",
        "evidence_complete": evidence_complete, "complete": evidence_complete,
        "execution_complete": all(s.get("execution_status") == "complete" for s in stages),
        "coverage": {"ability": round(sum(h.get("stage1_score") is not None for h in rows) / n, 3),
                     "condition_fit": round(condition_coverage, 3), "draw_fit": round(draw_coverage, 3),
                     "workout": round(workout_coverage, 3),
                     "workout_evidence": round(workout_evidence_coverage, 3),
                     "odds": round(odds_count / n, 3),
                     "opponent_level": round(opponent_coverage, 3), "pace": pace.get("coverage", 0),
                     "day_bias": bias_status},
        "conclusion": {
            "axis": [by_no[x].get("horse_name") for x in roles["axis"]],
            "expected_value_s": by_no[roles["expected_value_s"]].get("horse_name") if roles["expected_value_s"] else None,
            "win_bet_status": "可能" if roles["win_bet"] else "不可",
            "hole_s": by_no[roles["hole_s"]].get("horse_name") if roles["hole_s"] else None,
            "one_change_longshot": by_no[roles["one_change_longshot"]].get("horse_name") if roles["one_change_longshot"] else None,
            "summary": "⑩〜⑫はChatGPT判断待ち。機械の暫定案を最終予想として扱わない。",
        },
        "limitations": [
            "①の能力点・能力順位は再計算していない。",
            "勝率・3着以内率はPlackett-Luceシミュレーション。校正100レース未満では未校正推定で、期待値S・穴S・単勝可能を認定しない。",
            "当日バイアス・調教・オッズ・参考レースの欠損は未評価のまま表示する。",
            "ローカル自動判断は明示ルールによる。未入力の映像所見・騎手成績等を推測しない。",
        ],
    }


def fmt_percent(value: Any) -> str:
    return f"{value:.1%}" if value is not None else "-"


def evidence_summary(items: Any) -> str:
    if not isinstance(items, list) or not items:
        return "根拠未取得"
    labels = []
    for item in items:
        if isinstance(item, dict):
            label = item.get("provider_rating") or item.get("status") or item.get("provider_comment")
            if label:
                labels.append(str(label))
        elif item:
            labels.append(str(item))
    return "・".join(labels) if labels else "根拠未取得"


def render_markdown(race: dict[str, Any]) -> str:
    ranking_by_no = {horse_no(x): x for x in race.get("ranking", [])}
    status_by_stage = {x["stage"]: x for x in race.get("stage_status", [])}
    assistant_pending = race.get("assistant_judgment_status") != "complete"
    title = str(race.get("race_title") or "")
    title = title.removeprefix(f"{race.get('race_number')}R").strip()
    confidence_label = "機械暫定" if assistant_pending else "確定"
    confidence_text = f"{race.get('race_confidence_grade', '保留')}（{race.get('race_confidence_score', '未算出')}・{confidence_label}）"
    axis_text = "ChatGPT判断待ち" if assistant_pending else "・".join(race.get("conclusion", {}).get("axis", [])) or "該当なし"
    ev_text = "ChatGPT判断待ち" if assistant_pending else race.get("conclusion", {}).get("expected_value_s") or "該当なし"
    stage7 = status_by_stage.get(7, {})
    stage7_assessments = stage7.get("assessments", [])
    odds_complete = stage7.get("status") == "complete"
    win_text = "全頭の単勝オッズ取得済み" if odds_complete else "単勝オッズ一部未取得"
    pace_text = (f"ChatGPT判断待ち（機械暫定：{race.get('race_shape')}）"
                 if assistant_pending else race.get("race_shape", "材料不足"))
    lines = [
        f"# {race.get('date')} {race.get('venue')} {race.get('race_number')}R {title}",
        "## 1 レース自信度", confidence_text,
        "## 2 ペース", pace_text,
        "## 3 軸", axis_text,
        "## 4 期待値S", "ChatGPT判断待ち" if assistant_pending else ev_text,
        "## 5 単勝評価", f"- 単勝オッズ：{win_text}",
        "|馬番|馬名|単勝オッズ|取得状況|",
        "|---:|---|---:|---|",
    ]
    for item in stage7_assessments:
        lines.append(
            f"|{item.get('horse_number', '-')}|{item.get('horse_name', '-')}|"
            f"{item.get('win_odds') if item.get('win_odds') is not None else '-'}|"
            f"{item.get('assessment', '未取得')}|"
        )
    if not assistant_pending:
        lines += [
            "勝率・3着以内率・期待値ランキング（後工程評価）：全頭比較",
            "|期待値順|馬番|馬名|単勝オッズ|勝率|3着以内率|期待値|後工程単勝判断|",
            "|---:|---:|---|---:|---:|---:|---:|---|",
        ]
        for item in status_by_stage.get(6, {}).get("ranking", []):
            horse = ranking_by_no.get(str(item.get("horse_number")), {})
            lines.append(
                f"|{item.get('rank') or '-'}|{item.get('horse_number', '-')}|{item.get('horse_name', '-')}|"
                f"{item.get('odds') if item.get('odds') is not None else '-'}|"
                f"{fmt_percent(horse.get('win_probability'))}|{fmt_percent(horse.get('top3_probability'))}|"
                f"{item.get('expected_value') if item.get('expected_value') is not None else '-'}|"
                f"{horse.get('win_bet_assessment', '不可')}|"
            )
    lines += [
        "## 6 能力ランキング",
        "①暫定能力ランキング（システム生成・変更なし）",
        "|順位|馬番|馬名|能力点|過去走最高点|過去走平均点|",
        "|---:|---:|---|---:|---:|---:|",
    ]
    for h in race.get("ability_ranking", []):
        full = ranking_by_no.get(str(h.get("horse_number")), {})
        lines.append(
            f"|{h.get('rank') or '-'}|{h.get('horse_number', '-')}|{h.get('horse_name', '-')}|"
            f"{h.get('score') if h.get('score') is not None else '-'}|"
            f"{full.get('past_run_peak') if full.get('past_run_peak') is not None else '-'}|"
            f"{full.get('past_run_average') if full.get('past_run_average') is not None else '-'}|"
        )
    lines += [
        "⑧過去対戦レベルランキング（①に二重加算しない）",
        "|順位|馬番|馬名|対戦水準点|水準区分|",
        "|---:|---:|---|---:|---|",
    ]
    for item in race.get("opponent_level_ranking", []):
        lines.append(
            f"|{item.get('rank') or '-'}|{item.get('horse_number', '-')}|{item.get('horse_name', '-')}|"
            f"{item.get('score') if item.get('score') is not None else '-'}|{item.get('opponent_level_grade', '未評価')}|"
        )
    lines += [
        "⑩今回条件の総合評価",
        "|順位|馬番|馬名|総合点|評価理由|",
        "|---:|---:|---|---:|---|",
    ]
    for item in sorted(race.get("integrated_ranking", []), key=lambda x: x.get("rank", 10**9)):
        reason = item.get("reason", item.get("reasons", []))
        if isinstance(reason, list):
            reason = "・".join(str(x) for x in reason)
        lines.append(
            f"|{item.get('rank') or '-'}|{item.get('horse_number', '-')}|{item.get('horse_name', '-')}|"
            f"{item.get('score', item.get('integrated_score', '-'))}|{reason or '根拠未記載'}|"
        )
    lines += [
        "## 7 調教ランキング（①能力点に混ぜない）",
        "|順位|馬番|馬名|調教点|根拠信頼度|根拠区分|",
        "|---:|---:|---|---:|---:|---|",
    ]
    for item in race.get("workout_ranking", []):
        lines.append(
            f"|{item.get('rank') or '-'}|{item.get('horse_number', '-')}|{item.get('horse_name', '-')}|"
            f"{item.get('score') if item.get('score') is not None else '-'}|"
            f"{item.get('confidence') if item.get('confidence') is not None else '-'}|"
            f"{evidence_summary(item.get('evidence'))}|"
        )
    pico_text = "ChatGPT判断待ち" if assistant_pending else "・".join(race.get("roles", {}).get("pico", [])) or "該当なし"
    hole_text = "ChatGPT判断待ち" if assistant_pending else race.get("conclusion", {}).get("hole_s") or "該当なし"
    secondary_count = "ChatGPT判断待ち" if assistant_pending else f"{len(race.get('roles', {}).get('secondary', []))}頭"
    lines += [
        "## 8 ピコ型", pico_text,
        "## 9 穴S", hole_text,
        f"最終印直前確認：レース自信度 {confidence_text} ／ 紐頭数 {secondary_count}",
        "## 10 最終印（実際の購入順）" if not assistant_pending else "## 10 最終印（ChatGPT判断待ち・暫定一覧）",
        "|優先|印|馬番|馬名|役割|購入判定|",
        "|---:|---|---:|---|---|---|",
    ]
    purchase_rows = race.get("purchase_order", [])
    if assistant_pending:
        # The machine must not invent axis/secondary/role selections or a purchase cutoff.
        for index, h in enumerate(purchase_rows):
            lines.append(
                f"|{index + 1}|- |{h.get('horse_number', '-')}|{h.get('horse_name', '-')}|-|未確定|"
            )
        lines.append("購入境界：ChatGPT判断待ち（この一覧は購入順・最終印ではない）")
    else:
        divider_added = False
        for index, h in enumerate(purchase_rows):
            if not divider_added and not h.get("purchase", False):
                lines.append("|---|---|---|---|---|---|")
                divider_added = True
            lines.append(
                f"|{h.get('priority', index + 1)}|{h.get('mark', '')}|{h.get('horse_number', '-')}|"
                f"{h.get('horse_name', '-')}|{'・'.join(h.get('role_tags', [])) or '-'}|"
                f"{'購入' if h.get('purchase') else '非購入'}|"
            )
        if not divider_added:
            lines.append("|---|---|---|---|---|---|")
    if assistant_pending:
        conclusion_text = "⑩〜⑫のChatGPT判断待ち。機械出力のみでは軸・紐・購入馬を確定しない。"
        reason_lines = []
        buy_line_text = "ChatGPT判断待ち"
    else:
        conclusion_text = race.get("stage12", {}).get("conclusion", "")
        reasons = race.get("stage11", {}).get("selection_reasons", {})
        reason_labels = {
            "axis": "軸", "expected_value_s": "期待値S", "win_bet": "単勝評価", "hole_s": "穴S",
            "one_change_longshot": "一変大穴", "pico": "ピコ", "secondary": "紐",
        }
        reason_lines = [f"- {label}：{reasons.get(key, '理由記載なし')}"
                        for key, label in reason_labels.items()]
        buy_line_text = "・".join(race.get("buy_line", [])) or "購入なし"
    lines += ["## 11 結論", conclusion_text]
    if reason_lines:
        lines += ["役割選定理由：", *reason_lines]
    lines += ["## 12 買いライン", buy_line_text]
    partial = [f"{s['stage']}:{s['name']}" for s in race.get("stage_status", []) if s.get("status") != "complete"]
    timing = race.get("pipeline_timing") or {}
    machine_elapsed = timing.get("machine_elapsed_seconds")
    machine_label = f"{machine_elapsed:.3f}秒" if machine_elapsed is not None else "未計測"
    full_elapsed = timing.get("full_process_elapsed_seconds")
    full_label = (
        f"{full_elapsed:.3f}秒（{'120秒以内' if timing.get('full_process_within_120_seconds') else '120秒超過'}）"
        if full_elapsed is not None else "未計測（ChatGPT判断時刻または開始時刻なし）"
    )
    lines += [
        "## 13 最終チェック",
        f"- 全馬表示：{'OK' if race.get('stage12', {}).get('all_runners_included', race.get('stage12', {}).get('all_runners_available')) else 'NG'}",
        f"- ①再計算：{race.get('stage1', {}).get('recalculated')}",
        f"- 証拠充足：{'complete' if race.get('evidence_complete') else 'PARTIAL_EVIDENCE'}",
        f"- 実行：{'complete' if race.get('execution_complete') else 'partial'}",
        f"- GitHub機械処理・引継ぎ：{machine_label}",
        f"- JRA取得開始〜ChatGPT最終判断：{full_label}",
        f"- 証拠不足工程：{'、'.join(partial) if partial else 'なし'}",
    ]
    return "\n".join(lines) + "\n"

def main() -> None:
    p = argparse.ArgumentParser(description="新オークスAI: completed stage 1 input -> automatic stages 2-12")
    p.add_argument("--ranking", default="jra_provisional_ranking.json")
    p.add_argument("--market", default="")
    p.add_argument("--workouts", default="")
    p.add_argument("--workout-videos", default="")
    p.add_argument("--track-bias", default="")
    p.add_argument("--track-conditions", default="")
    p.add_argument("--calibration", default="")
    p.add_argument("--output", default="jra_classic_prediction_final.json")
    p.add_argument("--report", default="new_oakes_ai_report.md")
    args = p.parse_args()
    ranking = load_json(args.ranking)
    if not ranking.get("races"):
        raise ValueError("completed stage-1 ranking input must contain races")
    data = {"market": load_json(args.market), "workouts": load_json(args.workouts),
            "workout_videos": load_json(args.workout_videos), "bias": load_json(args.track_bias),
            "track_conditions": load_json(args.track_conditions), "calibration": load_json(args.calibration),
            "source_date": ranking.get("target_date_cutoff")}
    races = [build_new_oakes_race(r, data) for r in ranking["races"]]
    output = {
        "schema_version": "3.0.0", "framework": "新オークスAI",
        "stage1_policy": "完成済み①を入力として使用。再計算・再採点・変更しない。",
        "stage_count": 12, "newly_executed_stages": list(range(2, 10)),
        "pending_assistant_stages": [10, 11, 12],
        "decision_engine": "free_local_analysis_plus_chatgpt_handoff",
        "paid_api_used": False, "openai_api_used": False, "race_count": len(races),
        "status": "complete" if races and all(r["complete"] for r in races) else "PARTIAL_EVIDENCE",
        "execution_status": "complete" if races and all(r["execution_complete"] for r in races) else "partial_execution",
        "races": races,
    }
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    Path(args.report).write_text("\n\n---\n\n".join(render_markdown(r) for r in races), encoding="utf-8")
    print(json.dumps({"status": output["status"], "execution_status": output["execution_status"],
                      "race_count": len(races), "output": args.output, "report": args.report},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
