#!/usr/bin/env python3
"""Prepare evidence for the independent 12-stage prediction method.

This handoff deliberately does not import or call legacy New Oakes AI,
opponent scoring, opponent tracking scores, or probability-calibration code.
It preserves the machine-generated Stage 1 ranking, embeds the completed
qualitative Stage 2 assessments with top-five follow-up evidence, and packages
the raw source evidence for detailed Stage 3/4 review.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from datetime import datetime, timezone


LEGACY_NUMERIC_KEYS = {
    "opponent_level_rank",
    "opponent_level_global_rank",
    "opponent_level_average",
    "opponent_level_peak",
    "opponent_level_coverage",
    "opponent_evidence_confidence",
    "opponent_level_reference_races",
    "opponent_reference_races",
    "direct_head_to_head_score",
    "direct_head_to_head_evidence",
    "strength_score",
    "race_strength_score",
    "race_strength_coverage",
    "race_strength_confidence",
    "global_rank",
    "opponent_score",
}
LEGACY_FOLLOWUP_KEYS = {
    "top3_career_evidence",
    "relevant_4_5_career_evidence",
    "followup_basis",
    "next_start",
    "next_next_start",
}


def read_optional(path: str | None) -> dict:
    if not path or not Path(path).is_file():
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def strip_legacy_fields(value):
    """Recursively remove old numeric opponent-rank and follow-up score fields."""
    if isinstance(value, list):
        return [strip_legacy_fields(item) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key in LEGACY_NUMERIC_KEYS or key in LEGACY_FOLLOWUP_KEYS:
                continue
            if key.startswith("opponent_level_") or key.startswith("race_strength_"):
                continue
            result[key] = strip_legacy_fields(item)
        return result
    return value


def race_key(race: dict) -> tuple[str, str, str]:
    return (
        str(race.get("date") or ""),
        str(race.get("venue") or ""),
        str(race.get("race_number") or ""),
    )


def reference_race_map(reference_payload: dict) -> dict:
    result = {}
    for race in reference_payload.get("reference_races", []) or []:
        url = race.get("race_url") or race.get("url")
        if url:
            result[str(url)] = race
    return result


def qualitative_opponent_evidence(reference: dict | None) -> dict:
    if not isinstance(reference, dict):
        return {
            "level": None,
            "allowed_levels": [
                "最上位", "かなり高い", "高い", "標準",
                "低い", "とても低い", "評価材料不足",
            ],
            "status": "評価材料不足",
            "evidence": None,
        }
    # Only raw race-result evidence is passed forward. Old numeric ratings and
    # next-start score aggregates are stripped before this function is called.
    raw = {
        key: reference.get(key)
        for key in (
            "race_url", "url", "race_summary", "race_metrics",
            "runners", "field", "top5_followup", "relevant_4_5_followup", "race_events", "race_events_checked",
            "race_events_status",
        )
        if reference.get(key) is not None
    }
    field = raw.get("runners") or raw.get("field") or []
    return {
        "level": None,
        "allowed_levels": [
            "最上位", "かなり高い", "高い", "標準",
            "低い", "とても低い", "評価材料不足",
        ],
        "status": "定性判定待ち" if field else "評価材料不足",
        "field_runner_count": len(field),
        "evidence": raw or None,
    }


def opponent_assessment_map(payload: dict | None) -> dict:
    """Index completed Stage 2 assessments by target race, horse and past-run label."""
    result = {}
    for race in (payload or {}).get("races", []) or []:
        target_key = race_key(race.get("target_race") or {})
        for horse in race.get("horses", []) or []:
            horse_key = (
                str(horse.get("horse_number") or ""),
                str(horse.get("horse_name") or ""),
            )
            for past in horse.get("past_races", []) or []:
                result[(
                    target_key,
                    horse_key[0],
                    horse_key[1],
                    str(past.get("past_run") or ""),
                )] = past.get("opponent_level") or {}
    return result


def completed_qualitative_assessment(assessment: dict | None) -> dict | None:
    if not isinstance(assessment, dict) or not assessment:
        return None
    return {
        "level": assessment.get("level"),
        "status": assessment.get("evidence_status") or "判定材料不足",
        "reason": assessment.get("reason"),
        "evidence": assessment.get("evidence"),
        "top_five_followup": assessment.get("top_five_followup") or [],
        "followup_analysis": assessment.get("followup_analysis"),
        "limitations": assessment.get("limitations"),
    }


def build_packet(
    ranking_payload: dict,
    reference_payload: dict | None = None,
    workouts: dict | None = None,
    market: dict | None = None,
    track_conditions: dict | None = None,
    track_bias: dict | None = None,
    opponent_levels: dict | None = None,
) -> dict:
    reference_payload = reference_payload or {}
    ref_map = reference_race_map(reference_payload)
    completed_map = opponent_assessment_map(opponent_levels)
    clean_races = []
    for race in ranking_payload.get("races", []) or []:
        clean_race = strip_legacy_fields(race)
        horses = clean_race.get("ranking", []) or []
        target_key = race_key(clean_race)
        stage2_horses = []
        stage3_horses = []
        for horse in horses:
            past_runs = horse.get("past_runs", []) or []
            stage2_runs = []
            for run_index, run in enumerate(past_runs):
                url = run.get("race_url")
                ref = strip_legacy_fields(ref_map.get(str(url))) if url else None
                raw_assessment = qualitative_opponent_evidence(ref)
                past_label = ["前走", "2走前", "3走前", "4走前"][run_index] if run_index < 4 else f"{run_index + 1}走前"
                completed = completed_qualitative_assessment(completed_map.get((
                    target_key,
                    str(horse.get("horse_number") or ""),
                    str(horse.get("horse_name") or ""),
                    past_label,
                )))
                stage2_runs.append({
                    "past_run": past_label,
                    "race_summary": run.get("race_summary"),
                    "race_url": url,
                    "qualitative_opponent_assessment": completed or raw_assessment,
                    "reference_race_evidence": raw_assessment.get("evidence"),
                })
            stage2_horses.append({
                "horse_number": horse.get("horse_number"),
                "horse_name": horse.get("horse_name"),
                "past_races": stage2_runs,
            })
            stage3_horses.append({
                "horse_number": horse.get("horse_number"),
                "horse_name": horse.get("horse_name"),
                "past_runs": past_runs,
                "individual_analysis_status": "詳細文章分析待ち",
            })
        clean_races.append({
            "race": {
                "date": clean_race.get("date"),
                "venue": clean_race.get("venue"),
                "race_number": clean_race.get("race_number"),
                "race_title": clean_race.get("race_title"),
                "conditions": clean_race.get("conditions"),
                "runner_count": clean_race.get("runner_count"),
            },
            # This is the exact machine-generated ranking. Do not recompute it.
            "stage1_provisional_ability_ranking": horses,
            "stage2_qualitative_opponent_levels": {
                "numeric_scores_or_ranks": False,
                "horses": stage2_horses,
            },
            "stage3_individual_past_four_run_analysis": {
                "all_runners_required": True,
                "detailed_narrative_required": True,
                "horses": stage3_horses,
            },
            "stage4_three_pillar_crosscheck": {
                "pillars": [
                    "stage1_provisional_ability_ranking",
                    "stage2_qualitative_opponent_levels",
                    "stage3_individual_past_four_run_analysis",
                ],
                "status": "照合待ち",
            },
        })

    packet = {
        "schema_version": "1.2.0",
        "system": "independent_prediction_method",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "canonical_spec": "docs/INDEPENDENT_PREDICTION_METHOD_2026-12-24.md",
        "legacy_systems_used": False,
        "legacy_numeric_opponent_ranking_used": False,
        "legacy_probability_calibration_used": False,
        "source_status": ranking_payload.get("status"),
        "ranking_source_schema": ranking_payload.get("schema_version"),
        "ranking_generated_at": ranking_payload.get("prediction_created_at"),
        "stage1_machine_output_is_immutable": True,
        "races": clean_races,
        "stage5_workout_evidence": strip_legacy_fields(workouts or {}),
        "stage6_track_conditions": strip_legacy_fields(track_conditions or {}),
        "stage6_track_bias": strip_legacy_fields(track_bias or {}),
        "stage7_market_odds": strip_legacy_fields(market or {}),
        "stages8_to_12": {
            "status": "ChatGPT analysis pending",
            "note": "旧新オークスAIの予想JSON・役割判定・数値ランキングは使用しない。",
        },
    }
    return packet


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ranking", default="jra_provisional_ranking.json")
    parser.add_argument("--reference-data", default="jra_opponent_data.json")
    parser.add_argument("--workouts", default="")
    parser.add_argument("--market", default="")
    parser.add_argument("--track-conditions", default="")
    parser.add_argument("--track-bias", default="")
    parser.add_argument("--opponent-levels", default="")
    parser.add_argument("--output", default="independent_prediction_packet.json")
    args = parser.parse_args()

    ranking = read_optional(args.ranking)
    if not ranking.get("races"):
        raise SystemExit("工程①の暫定能力ランキングがありません。独立予想法を開始できません。")
    packet = build_packet(
        ranking,
        reference_payload=read_optional(args.reference_data),
        workouts=read_optional(args.workouts),
        market=read_optional(args.market),
        track_conditions=read_optional(args.track_conditions),
        track_bias=read_optional(args.track_bias),
        opponent_levels=read_optional(args.opponent_levels),
    )
    Path(args.output).write_text(
        json.dumps(packet, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({
        "system": packet["system"],
        "races": len(packet["races"]),
        "runners": sum(
            len(race["stage1_provisional_ability_ranking"])
            for race in packet["races"]
        ),
        "legacy_numeric_opponent_ranking_used": False,
        "output": args.output,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
