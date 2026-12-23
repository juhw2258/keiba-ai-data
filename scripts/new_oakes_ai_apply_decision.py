#!/usr/bin/env python3
"""Apply ChatGPT's free handoff decision to stages 10-12 with strict validation."""
from __future__ import annotations
import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path


def key_for(race):
    return "|".join(str(race.get(k) or "") for k in ("date", "venue", "race_number"))


def numbers(values, field, available):
    if not isinstance(values, list):
        raise ValueError(f"{field} must be a list")
    out = [str(x) for x in values]
    if len(out) != len(set(out)):
        raise ValueError(f"{field} contains duplicates")
    unknown = sorted(set(out) - available)
    if unknown:
        raise ValueError(f"{field} contains unknown horse numbers: {unknown}")
    return out


def finite(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def parse_utc_timestamp(value, field):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be an ISO-8601 timestamp or null")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be a valid ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def calculate_pipeline_timing(value):
    if value is None:
        value = {}
    elif not isinstance(value, dict):
        raise ValueError("pipeline_timing must be an object")
    started_raw = value.get("started_at_utc")
    handoff_raw = value.get("machine_handoff_created_at_utc")
    completed_raw = value.get("assistant_judgment_completed_at_utc")
    started = parse_utc_timestamp(started_raw, "pipeline_timing.started_at_utc")
    handoff = parse_utc_timestamp(handoff_raw, "pipeline_timing.machine_handoff_created_at_utc")
    completed = parse_utc_timestamp(completed_raw, "pipeline_timing.assistant_judgment_completed_at_utc")
    machine_elapsed = (handoff - started).total_seconds() if started and handoff else None
    full_elapsed = (completed - started).total_seconds() if started and completed else None
    if machine_elapsed is not None and machine_elapsed < 0:
        raise ValueError("machine handoff timestamp precedes pipeline start")
    if full_elapsed is not None and full_elapsed < 0:
        raise ValueError("assistant judgment timestamp precedes pipeline start")
    if handoff is not None and completed is not None and completed < handoff:
        raise ValueError("assistant judgment timestamp precedes machine handoff")
    # A future completion time can make an unfinished judgment look artificially fast.
    # Allow a small clock-skew margin, but never certify a materially future timestamp.
    now = datetime.now(timezone.utc)
    for field, timestamp in (
        ("pipeline start", started),
        ("machine handoff", handoff),
        ("assistant judgment completion", completed),
    ):
        if timestamp is not None and (timestamp - now).total_seconds() > 300:
            raise ValueError(f"{field} timestamp is more than 5 minutes in the future")
    return {
        "started_at_utc": started.isoformat() if started else None,
        "machine_handoff_created_at_utc": handoff.isoformat() if handoff else None,
        "assistant_judgment_completed_at_utc": completed.isoformat() if completed else None,
        "machine_elapsed_seconds": round(machine_elapsed, 3) if machine_elapsed is not None else None,
        "full_process_elapsed_seconds": round(full_elapsed, 3) if full_elapsed is not None else None,
        # Preserve the original 120-second indicators for historical reports.
        "machine_handoff_within_120_seconds": bool(machine_elapsed <= 120)
            if machine_elapsed is not None else None,
        "full_process_within_120_seconds": bool(full_elapsed is not None and full_elapsed <= 120)
            if full_elapsed is not None else None,
        # Current operating target: a complete manual-input prediction within 156 seconds.
        "machine_handoff_within_156_seconds": bool(machine_elapsed <= 156)
            if machine_elapsed is not None else None,
        "full_process_within_156_seconds": bool(full_elapsed is not None and full_elapsed <= 156)
            if full_elapsed is not None else None,
        "full_process_timing_status": "measured" if full_elapsed is not None else "not_measured_missing_timestamps",
        "timing_source": value.get("timing_source", "chatgpt_handoff_timestamp"),
    }


def apply_decision(prediction, decision):
    if not isinstance(decision, dict):
        raise ValueError("decision must be an object")
    races = prediction.get("races") or []
    race_key = str(decision.get("race_key") or "")
    matches = [r for r in races if key_for(r) == race_key]
    if len(matches) != 1:
        raise ValueError(f"race_key must identify exactly one race: {race_key}")
    race = matches[0]
    pipeline_timing = calculate_pipeline_timing(decision.get("pipeline_timing"))
    stage1 = race.get("stage1") or {}
    if stage1.get("recalculated") is not False:
        raise ValueError("stage 1 must remain immutable")
    if stage1.get("source") != "jra_provisional_ranking.json":
        raise ValueError("stage 1 must originate from jra_provisional_ranking.json")
    rows = race.get("ranking") or []
    by_no = {str(h.get("horse_number")): h for h in rows}
    available = set(by_no)
    if not available or "" in available or len(by_no) != len(rows):
        raise ValueError("ranking must contain every runner exactly once")
    if stage1.get("runner_count") != len(rows):
        raise ValueError("stage 1 runner_count must match the complete field")
    source_ranks = [h.get("stage1_rank") for h in rows]
    if any(not isinstance(rank, int) or isinstance(rank, bool) for rank in source_ranks) or sorted(source_ranks) != list(range(1, len(rows) + 1)):
        raise ValueError("stage 1 system-generated ranks must cover the complete field exactly once")
    for horse in rows:
        if "final_score" in horse and horse.get("final_score") != horse.get("stage1_score"):
            raise ValueError(f"stage 1 score was modified for horse {horse.get('horse_number')}")
    ability_rows = race.get("ability_ranking") or []
    ability_by_no = {str(h.get("horse_number")): h for h in ability_rows}
    if len(ability_rows) != len(rows) or set(ability_by_no) != available:
        raise ValueError("ability_ranking must preserve every system-generated stage 1 runner")
    for no, horse in by_no.items():
        ability = ability_by_no[no]
        if ability.get("rank") != horse.get("stage1_rank") or ability.get("score") != horse.get("stage1_score"):
            raise ValueError(f"ability_ranking changed system-generated stage 1 data for horse {no}")
    s10, s11, s12 = (decision.get(k) for k in ("stage10", "stage11", "stage12"))
    if not all(isinstance(x, dict) for x in (s10, s11, s12)):
        raise ValueError("stage10, stage11 and stage12 objects are required")

    integrated = s10.get("integrated_ranking")
    if not isinstance(integrated, list) or len(integrated) != len(rows):
        raise ValueError("stage10.integrated_ranking must include every runner")
    seen, normalized = set(), []
    for item in integrated:
        no = str(item.get("horse_number") or "")
        score = finite(item.get("score"))
        rank = item.get("rank")
        reason = item.get("reason")
        if no not in available or no in seen:
            raise ValueError(f"stage10 has missing, duplicate or unknown horse: {no}")
        if score is None:
            # A verified JRA profile with zero central starts (e.g. only local
            # history) remains in the full-field order, but must not receive a
            # fabricated numeric ability score. It is placed last explicitly.
            if by_no[no].get("ability_status") != "NO_PAST_RUNS" or rank != len(rows):
                raise ValueError(f"stage10 score must be 0-100 unless verified NO_PAST_RUNS: {no}")
        elif not 0 <= score <= 100:
            raise ValueError(f"stage10 score must be 0-100: {no}")
        if not isinstance(rank, int) or isinstance(rank, bool) or rank < 1:
            raise ValueError(f"stage10 rank must be a positive integer: {no}")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"stage10 reason is required: {no}")
        seen.add(no)
        normalized.append({**item, "horse_number": no, "score": round(score, 2) if score is not None else None})
    if seen != available or {x["rank"] for x in normalized} != set(range(1, len(rows) + 1)):
        raise ValueError("stage10 must rank every runner exactly once from 1..N")
    normalized.sort(key=lambda x: x["rank"])

    if not isinstance(s11.get("integrated_assessment"), str) or not s11["integrated_assessment"].strip():
        raise ValueError("stage11.integrated_assessment is required")
    if s11.get("race_confidence_grade") not in ("A", "B", "C", "保留"):
        raise ValueError("race_confidence_grade must be A/B/C/保留")
    if not isinstance(s11.get("race_shape"), str) or not s11["race_shape"].strip():
        raise ValueError("stage11.race_shape is required")
    axis = numbers(s11.get("axis"), "stage11.axis", available)
    pico = numbers(s11.get("pico", []), "stage11.pico", available)
    secondary = numbers(s11.get("secondary", []), "stage11.secondary", available)
    if not 2 <= len(axis) <= 4:
        raise ValueError("axis must contain 2-4 horses")
    if len(pico) > 5 or len(secondary) > 6:
        raise ValueError("pico max 5; secondary max 6")
    roles = {}
    for field in ("expected_value_s", "win_bet", "hole_s", "one_change_longshot"):
        value = s11.get(field)
        if value is not None:
            value = str(value)
            if value not in available:
                raise ValueError(f"{field} references unknown horse: {value}")
        roles[field] = value
    reasons = s11.get("selection_reasons")
    if not isinstance(reasons, dict):
        raise ValueError("stage11.selection_reasons is required")
    for field in ("axis", "expected_value_s", "win_bet", "hole_s", "one_change_longshot", "pico", "secondary"):

        if not isinstance(reasons.get(field), str) or not reasons[field].strip():
            raise ValueError(f"selection reason required: {field}")

    calibrated = bool(race.get("probability_calibrated"))
    ev = by_no.get(roles["expected_value_s"]) if roles["expected_value_s"] else None
    if ev:
        if not calibrated:
            raise ValueError("uncalibrated probabilities cannot certify expected_value_s")
        if (finite(ev.get("expected_value")) is None or finite(ev.get("expected_value")) < 1.05
                or finite(ev.get("win_probability")) is None
                or finite(ev.get("market_implied_probability")) is None
                or finite(ev.get("win_probability")) <= finite(ev.get("market_implied_probability"))):
            raise ValueError("expected_value_s fails the existing positive-edge threshold")
    win = by_no.get(roles["win_bet"]) if roles["win_bet"] else None
    if win:
        if (not calibrated or finite(win.get("win_probability")) is None
                or finite(win.get("win_probability")) < .08
                or finite(win.get("expected_value")) is None
                or finite(win.get("expected_value")) < 1.0):
            raise ValueError("win_bet fails the existing calibrated win-probability/EV threshold")
    hole = by_no.get(roles["hole_s"]) if roles["hole_s"] else None
    if hole:
        if not calibrated:
            raise ValueError("uncalibrated probabilities cannot certify hole_s")
        if (finite(hole.get("win_odds")) is None or finite(hole.get("win_odds")) < 8
                or finite(hole.get("top3_probability")) is None or finite(hole.get("top3_probability")) < .18
                or finite(hole.get("opponent_level_average")) is None
                or finite(hole.get("opponent_level_average")) < 70):
            raise ValueError("hole_s fails the existing odds/top3/opponent thresholds")
    change = by_no.get(roles["one_change_longshot"]) if roles["one_change_longshot"] else None
    if change and (finite(change.get("trend")) is None or finite(change.get("trend")) < 8
                   or finite(change.get("workout_score")) is None or finite(change.get("workout_score")) < 90
                   or finite(change.get("workout_confidence")) is None or finite(change.get("workout_confidence")) < .7
                   or finite(change.get("win_odds")) is None or finite(change.get("win_odds")) < 10):
        raise ValueError("one_change_longshot fails the existing trend/workout/odds thresholds")
    for no in pico:
        h = by_no[no]
        peaks = [finite(x.get("past_run_peak")) for x in rows if finite(x.get("past_run_peak")) is not None]
        peak_mean = sum(peaks) / len(peaks) if peaks else None
        lower_half = {x["horse_number"] for x in sorted(
            normalized, key=lambda x: (x["score"], -x["rank"])
        )[:len(rows) - len(rows)//2]}
        if (no not in lower_half or peak_mean is None
                or finite(h.get("past_run_peak")) is None or finite(h.get("past_run_peak")) < peak_mean + 4
                or finite(h.get("opponent_level_peak")) is None or finite(h.get("opponent_level_peak")) < 65):
            raise ValueError(f"pico candidate fails the existing peak/opponent gate: {no}")

    # Existing secondary-candidate gate: at least two of six independent signals.
    peak_values = [finite(h.get("past_run_peak")) for h in rows if finite(h.get("past_run_peak")) is not None]
    avg_values = [finite(h.get("past_run_average")) for h in rows if finite(h.get("past_run_average")) is not None]
    opp_values = [finite(h.get("opponent_level_average")) for h in rows if finite(h.get("opponent_level_average")) is not None]
    peak_mean = sum(peak_values) / len(peak_values) if peak_values else None
    avg_mean = sum(avg_values) / len(avg_values) if avg_values else None
    opp_mean = sum(opp_values) / len(opp_values) if opp_values else None
    for no in secondary:
        h = by_no[no]
        signals = (
            peak_mean is not None and finite(h.get("past_run_peak")) is not None
                and finite(h.get("past_run_peak")) >= peak_mean + 2,
            avg_mean is not None and finite(h.get("past_run_average")) is not None
                and finite(h.get("past_run_average")) >= avg_mean - 2,
            opp_mean is not None and finite(h.get("opponent_level_average")) is not None
                and finite(h.get("opponent_level_average")) >= opp_mean - 3,
            finite(h.get("top3_probability")) is not None and finite(h.get("top3_probability")) >= .08,
            finite(h.get("condition_fit_score")) is not None and finite(h.get("condition_fit_score")) >= 75,
            finite(h.get("pace_fit_score")) is not None and finite(h.get("pace_fit_score")) >= 80,
        )
        if sum(signals) < 2:
            raise ValueError(f"secondary horse fails the existing two-signal gate: {no}")

    order = numbers(s12.get("purchase_order"), "stage12.purchase_order", available)
    if len(order) != len(rows) or set(order) != available:
        raise ValueError("purchase_order must include every runner exactly once")
    cutoff = s12.get("buy_cutoff_after")
    if not isinstance(cutoff, int) or isinstance(cutoff, bool) or not 0 <= cutoff <= min(6, len(rows)):
        raise ValueError("buy_cutoff_after must be 0..min(6, field size)")
    purchased = set(order[:cutoff])
    expected_nonpurchase_order = [item["horse_number"] for item in normalized if item["horse_number"] not in purchased]
    if order[cutoff:] != expected_nonpurchase_order:
        raise ValueError("購入対象外はStage10総合評価順で並べる必要があります")
    buy_line = numbers(s12.get("buy_line"), "stage12.buy_line", available)
    if buy_line != order[:cutoff]:
        raise ValueError("buy_line must exactly match the purchase-order prefix")
    if s12.get("all_runners_included") is not True:
        raise ValueError("all_runners_included must be true")
    marks = s12.get("marks")
    if not isinstance(marks, dict) or {str(k) for k in marks} != available:
        raise ValueError("marks must include every runner exactly once")
    marks = {str(k): v for k, v in marks.items()}
    allowed_marks = {"◎", "○", "▲", "△", "☆", "消", ""}
    if any(v not in allowed_marks for v in marks.values()):
        raise ValueError("unsupported mark in stage12.marks")
    if not isinstance(s12.get("conclusion"), str) or not s12["conclusion"].strip():
        raise ValueError("stage12.conclusion is required")

    role_map = {
        "axis": set(axis),
        "expected_value_s": {roles["expected_value_s"]} if roles["expected_value_s"] else set(),
        "hole_s": {roles["hole_s"]} if roles["hole_s"] else set(),
        "one_change_longshot": {roles["one_change_longshot"]} if roles["one_change_longshot"] else set(),
        "pico": set(pico),
        "secondary": set(secondary),
    }
    role_tags = {
        "axis": "軸", "expected_value_s": "期待値S", "hole_s": "穴S",
        "one_change_longshot": "一変大穴", "pico": "ピコ",
    }
    for h in rows:
        no = str(h["horse_number"])
        h["roles"] = {k: no in values for k, values in role_map.items()}
        h["assistant_integrated_score"] = next(x["score"] for x in normalized if x["horse_number"] == no)
        h["final_mark"] = marks[no]
    purchase_rows = []
    for i, no in enumerate(order):
        tags = [tag for key, tag in role_tags.items() if no in role_map[key]]
        purchase_rows.append({
            "priority": i + 1, "horse_number": no, "horse_name": by_no[no].get("horse_name"),
            "mark": marks[no], "purchase": i < cutoff, "role_tags": tags,
            "roles": by_no[no]["roles"], "integrated_score": next(x["score"] for x in normalized if x["horse_number"] == no),
        })
    race["stage10"] = {"stage": 10, "name": "能力と今回条件の総合評価", "status": "complete",
                      "decision_source": "ChatGPT_free_judgment", "integrated_ranking": normalized,
                      "integrated_assessment": s11["integrated_assessment"]}
    race["stage11"] = {"stage": 11, "name": "役割選定", "status": "complete",
                      "decision_source": "ChatGPT_free_judgment", **s11,
                      "axis": axis, "pico": pico, "secondary": secondary, **roles}
    race["stage12"] = {"stage": 12, "name": "最終予想", "status": "complete",
                      "decision_source": "ChatGPT_free_judgment", **s12,
                      "purchase_order": purchase_rows, "buy_line": buy_line}
    for stage in race.get("stage_status", []):
        if stage.get("stage") in (10, 11, 12):
            stage.update({"status": "complete", "execution_status": "complete",
                          "decision_source": "ChatGPT_free_judgment"})
    race["integrated_ranking"] = normalized
    race["roles"] = {
        "axis": [by_no[n].get("horse_name") for n in axis],
        "expected_value_s": by_no[roles["expected_value_s"]].get("horse_name") if roles["expected_value_s"] else None,
        "hole_s": by_no[roles["hole_s"]].get("horse_name") if roles["hole_s"] else None,
        "one_change_longshot": by_no[roles["one_change_longshot"]].get("horse_name") if roles["one_change_longshot"] else None,
        "pico": [by_no[n].get("horse_name") for n in pico],
        "secondary": [by_no[n].get("horse_name") for n in secondary],
    }
    race["purchase_order"] = purchase_rows
    race["final_marks"] = [{"horse_number": no, "horse_name": by_no[no].get("horse_name"),
                            "mark": marks[no], "roles": by_no[no]["roles"]} for no in order]
    race["buy_line"] = [by_no[n].get("horse_name") for n in buy_line]
    race["race_shape"] = s11["race_shape"]
    race["race_confidence_grade"] = s11["race_confidence_grade"]
    race["conclusion"] = {
        "axis": [by_no[n].get("horse_name") for n in axis],
        "expected_value_s": by_no[roles["expected_value_s"]].get("horse_name") if roles["expected_value_s"] else None,
        "win_bet": by_no[roles["win_bet"]].get("horse_name") if roles["win_bet"] else None,
        "win_bet_status": "可能" if roles["win_bet"] else "不可",
        "hole_s": by_no[roles["hole_s"]].get("horse_name") if roles["hole_s"] else None,
        "one_change_longshot": by_no[roles["one_change_longshot"]].get("horse_name") if roles["one_change_longshot"] else None,
        "summary": s12["conclusion"],
    }
    race["pipeline_timing"] = pipeline_timing
    race["assistant_judgment_status"] = "complete"
    race["evidence_complete"] = all(x.get("status") == "complete" for x in race.get("stage_status", []))
    race["complete"] = race["evidence_complete"]
    race["execution_complete"] = race["evidence_complete"]
    prediction["status"] = "complete" if prediction.get("races") and all(r.get("complete") for r in prediction["races"]) else "PARTIAL_EVIDENCE"
    prediction["execution_status"] = "complete" if prediction.get("races") and all(r.get("execution_complete") for r in prediction["races"]) else "partial_execution"
    prediction["decision_engine"] = "free_local_analysis_plus_chatgpt_handoff"
    prediction["pipeline_timing"] = pipeline_timing
    prediction["paid_api_used"] = False
    prediction["openai_api_used"] = False
    return prediction



def stamp_final_artifact_timing(prediction, finalized_at=None):
    """Record elapsed time when the finalized prediction JSON is created."""
    finalized = finalized_at or datetime.now(timezone.utc)
    if not isinstance(finalized, datetime) or finalized.tzinfo is None:
        raise ValueError("finalized_at must be a timezone-aware datetime")
    finalized = finalized.astimezone(timezone.utc)
    finalized_text = finalized.isoformat()
    summary = []
    for race in prediction.get("races", []) or []:
        timing = dict(race.get("pipeline_timing") or {})
        started = parse_utc_timestamp(timing.get("started_at_utc"), "pipeline_timing.started_at_utc")
        elapsed = (finalized - started).total_seconds() if started else None
        if elapsed is not None and elapsed < 0:
            raise ValueError("final artifact timestamp precedes pipeline start")
        timing.update({
            "final_artifact_created_at_utc": finalized_text,
            "final_artifact_elapsed_seconds": round(elapsed, 3) if elapsed is not None else None,
            "final_artifact_within_120_seconds": bool(elapsed <= 120) if elapsed is not None else None,
            "final_artifact_within_156_seconds": bool(elapsed <= 156) if elapsed is not None else None,
            "final_artifact_timing_status": "measured" if elapsed is not None else "not_measured_missing_start",
        })
        race["pipeline_timing"] = timing
        summary.append({
            "race_key": key_for(race),
            "final_artifact_elapsed_seconds": timing["final_artifact_elapsed_seconds"],
            "final_artifact_within_156_seconds": timing["final_artifact_within_156_seconds"],
        })
    prediction["final_artifact_timing"] = summary
    return prediction


def apply_decisions(prediction, decisions):
    """Apply one or more race decisions to the same prediction document."""
    if not isinstance(decisions, list) or not decisions:
        raise ValueError("multi-race decisions must be a non-empty list")
    keys = [str(item.get("race_key") or "") for item in decisions if isinstance(item, dict)]
    if len(keys) != len(decisions) or any(not key for key in keys):
        raise ValueError("every decision in the list must be an object with race_key")
    if len(keys) != len(set(keys)):
        raise ValueError("multi-race decisions contain duplicate race_key values")
    for decision in decisions:
        apply_decision(prediction, decision)
    return prediction


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--prediction", default="jra_classic_prediction_final.json")
    parser.add_argument("--decision", required=True, help="ChatGPT返却JSON")
    parser.add_argument("--output", default="jra_classic_prediction_finalized.json")
    parser.add_argument("--report", default="new_oakes_ai_report_final.md")
    args = parser.parse_args()
    prediction = json.loads(Path(args.prediction).read_text(encoding="utf-8"))
    decision = json.loads(Path(args.decision).read_text(encoding="utf-8"))
    result = apply_decisions(prediction, decision) if isinstance(decision, list) else apply_decision(prediction, decision)
    stamp_final_artifact_timing(result)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    from new_oakes_ai import render_markdown
    report = "\n\n".join(render_markdown(race) for race in result.get("races", []))
    Path(args.report).write_text(report + ("\n" if report else ""), encoding="utf-8")
    print(json.dumps({"status": result["status"], "execution_status": result["execution_status"],
                      "race_key": [x.get("race_key") for x in decision] if isinstance(decision, list) else decision.get("race_key"), "output": args.output,
                      "report": args.report}, ensure_ascii=False))


if __name__ == "__main__":
    main()
