#!/usr/bin/env python3
"""Merge raw-clock workout scores with manually supplied fallback scores.

Verified raw-session scores take priority per horse. A manual score is retained
only when raw observations produced no score for that horse, so a small or
incomparable clock cohort cannot erase otherwise supplied workout evidence.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path


def merge(raw: dict, fallback: dict) -> dict:
    raw_horses = raw.get("horses") or {}
    fallback_horses = fallback.get("horses") or {}
    merged = {}
    for key in sorted(set(raw_horses) | set(fallback_horses), key=str):
        primary = raw_horses.get(str(key))
        secondary = fallback_horses.get(str(key))
        # Measured raw workout sessions take priority. A provider-only A-D
        # grade is explicitly low-confidence fallback evidence (0.40), so a
        # richer user-scored observation may replace it; if no manual score
        # exists, retain the provider grade rather than discarding evidence.
        measured_raw = (
            isinstance(primary, dict)
            and primary.get("score") is not None
            and primary.get("status") != "provider_grade_only"
        )
        if measured_raw:
            merged[str(key)] = {**(secondary or {}), **primary,
                                "merge_source": "verified_raw_observation"}
        elif isinstance(secondary, dict) and secondary.get("score") is not None:
            merged[str(key)] = {**(primary or {}), **secondary,
                                "merge_source": "manual_fallback"}
        elif isinstance(primary, dict):
            merged[str(key)] = {**primary,
                                "merge_source": "provider_grade_fallback"
                                if primary.get("status") == "provider_grade_only" else "unscored_raw_observation"}
        elif isinstance(secondary, dict):
            merged[str(key)] = secondary
    return {
        "schema_version": "1.0.0",
        "source": "merged_raw_workout_and_manual_fallback",
        "target_date": raw.get("target_date") or fallback.get("target_date"),
        "horses": merged,
        "merge_audit": {
            "raw_scored": sum(bool(isinstance(raw_horses.get(str(k)), dict) and raw_horses[str(k)].get("score") is not None) for k in set(raw_horses)),
            "manual_fallback_used": sum(x.get("merge_source") == "manual_fallback" for x in merged.values()),
            "unscored": sum(x.get("score") is None for x in merged.values()),
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", required=True)
    parser.add_argument("--fallback", required=True)
    parser.add_argument("--output", default="jra_merged_workouts.json")
    args = parser.parse_args()
    raw = json.loads(Path(args.raw).read_text(encoding="utf-8"))
    fallback = json.loads(Path(args.fallback).read_text(encoding="utf-8"))
    result = merge(raw, fallback)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result["merge_audit"], ensure_ascii=False))


if __name__ == "__main__":
    main()
