#!/usr/bin/env python3
"""Attach pre-workout ability baselines to named training partners when available.

This is a second-pass enrichment: the first ability ranking is built without
workout points, preventing circular partner scoring.
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from pathlib import Path


def normalize_name(value):
    value = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"[\s\u3000]+", "", value).replace("(外)", "").replace("（外）", "")


def build_partner_index(ranking):
    index = {}
    for race in ranking.get("races", []):
        for horse in race.get("ranking", []):
            name = normalize_name(horse.get("horse_name"))
            average = horse.get("past_run_average")
            peak = horse.get("past_run_peak")
            if not name or average is None:
                continue
            try:
                average = float(average)
                peak = float(peak) if peak is not None else average
            except (TypeError, ValueError):
                continue
            coverage = horse.get("coverage") or {}
            runs = int(coverage.get("past_runs") or 0)
            confidence = max(0.0, min(1.0, runs / 4.0))
            raw_score = 0.75 * average + 0.25 * peak
            adjusted_score = 50.0 + (raw_score - 50.0) * confidence
            candidate = {
                "score": round(max(0.0, min(100.0, adjusted_score)), 1),
                "raw_score": round(max(0.0, min(100.0, raw_score)), 1),
                "confidence": round(confidence, 3),
                "past_run_count": runs,
                "source": "target-field pre-workout ability ranking (75% average, 25% peak)",
            }
            if name not in index or candidate["confidence"] > index[name]["confidence"]:
                index[name] = candidate
    return index


def enrich(observations, ranking):
    output = json.loads(json.dumps(observations, ensure_ascii=False))
    index = build_partner_index(ranking)
    matched_records = 0
    unmatched_records = 0
    for horse in (output.get("horses") or {}).values():
        for workout in horse.get("workouts", []):
            # JRA/manual paste rows use "partner" and "partner_note";
            # public-provider rows use partner_name(s). Normalize both.
            raw_names = workout.get("partner_names") or workout.get("partner_name") or workout.get("partner")
            if isinstance(raw_names, str):
                names = [raw_names] if raw_names.strip() else []
            else:
                names = list(raw_names or [])
            if names:
                workout["partner_names"] = names
                workout.setdefault("partner_name", names[0])
            note = str(workout.get("partner_note") or "")
            if workout.get("partner_result") is None:
                if "同入" in note:
                    workout["partner_result"] = "同入"
                elif "遅れ" in note:
                    workout["partner_result"] = "遅れ"
                elif "先着" in note:
                    workout["partner_result"] = "先着"
            matches = []
            seen = set()
            for partner in names:
                # Strip appended class labels such as （二歳1勝） for name lookup,
                # but retain the original partner text as source evidence.
                lookup_name = re.sub(r"[（(][^）)]*[）)]$", "", str(partner)).strip()
                key = normalize_name(lookup_name)
                if key and key not in seen and key in index:
                    seen.add(key)
                    matches.append({"horse_name": partner, **index[key]})
            if matches:
                workout["partner_level_score"] = round(sum(x["score"] for x in matches) / len(matches), 1)
                workout["partner_level_confidence"] = round(sum(x["confidence"] for x in matches) / len(matches), 3)
                workout["partner_level_evidence"] = matches
                matched_records += 1
            elif names:
                unmatched_records += 1
    output["partner_level_enrichment"] = {
        "matched_workout_records": matched_records,
        "unmatched_named_partner_records": unmatched_records,
        "target_field_partner_index_count": len(index),
        "method": "match training partner name to target-field base ranking; 75% last-four average + 25% peak; shrink toward 50 by run-count confidence",
        "limitations": [
            "相手馬が今回の全出走馬に含まれ、過去走能力点がある場合だけ相手レベルを付与。",
            "対象外の併せ相手は未評価。馬名だけで相手能力を推測しない。",
            "相手の過去走数が4走未満の場合は信頼度に応じて50点へ縮小し、採点寄与も減らす。",
        ],
    }
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="jra_workout_observations.json")
    parser.add_argument("--ranking", default="jra_base_provisional_ranking.json")
    parser.add_argument("--output", default="jra_workout_observations_enriched.json")
    args = parser.parse_args()
    observations = json.loads(Path(args.input).read_text(encoding="utf-8"))
    ranking = json.loads(Path(args.ranking).read_text(encoding="utf-8"))
    output = enrich(observations, ranking)
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(output["partner_level_enrichment"], ensure_ascii=False))


if __name__ == "__main__":
    main()
