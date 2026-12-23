#!/usr/bin/env python3
"""Merge per-runner manual raw workout observations with public fallback rows."""
from __future__ import annotations
import argparse
import json
import re
import unicodedata
from pathlib import Path


def norm_name(value):
    value = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"[\s\u3000]+", "", value).replace("(外)", "").replace("（外）", "")


def manual_scores_cover_field(runner_numbers, manual_horses):
    """Return true only when every runner has an explicit numeric 0-100 score.

    Raw workout sessions alone are not scored coverage: small/incomparable
    cohorts can leave a runner without a usable workout score.
    """
    numbers = {str(x) for x in (runner_numbers or set())}
    if not numbers:
        return False
    for number in numbers:
        row = (manual_horses or {}).get(number) or {}
        try:
            score = float(row.get("score"))
        except (TypeError, ValueError):
            return False
        if not 0 <= score <= 100:
            return False
    return True


def merge_observations(manual, public):
    manual = manual or {}
    public = public or {}
    manual_horses = manual.get("horses") or {}
    public_horses = public.get("horses") or {}
    by_number = {}
    by_name = {}
    for key, horse in public_horses.items():
        number = str(horse.get("horse_number") or key or "").strip()
        if number.isdigit():
            by_number[str(int(number))] = horse
        name = norm_name(horse.get("horse_name") or key)
        if name:
            by_name[name] = horse

    merged = {}
    used_public = set()
    for key, item in manual_horses.items():
        number = str((item or {}).get("horse_number") or key).strip()
        if not number.isdigit():
            continue
        number = str(int(number))
        name = norm_name((item or {}).get("horse_name"))
        fallback = by_number.get(number) or by_name.get(name)
        if fallback:
            used_public.add(number)
        manual_workouts = list((item or {}).get("workouts") or [])
        public_workouts = list((fallback or {}).get("workouts") or [])
        sessions = []
        seen = set()
        for row in manual_workouts + public_workouts:
            identity = (
                str(row.get("date") or ""),
                str(row.get("center") or ""),
                str(row.get("course") or ""),
                str(row.get("total_time_seconds") or ""),
                str(row.get("last_1f_seconds") or ""),
            )
            if identity not in seen:
                seen.add(identity)
                sessions.append(row)
        merged[number] = {
            **(fallback or {}),
            **(item or {}),
            "horse_number": number,
            "horse_name": (item or {}).get("horse_name") or (fallback or {}).get("horse_name"),
            "workouts": sessions,
            "provider_rating": (item or {}).get("provider_rating") or (fallback or {}).get("provider_rating"),
            "provider_comment": (item or {}).get("provider_comment") or (fallback or {}).get("provider_comment"),
            "provider_name": (item or {}).get("provider_name") or (fallback or {}).get("provider_name"),
            "provider_source_url": (item or {}).get("provider_source_url") or (fallback or {}).get("provider_source_url"),
        }

    manual_numbers = set(merged)
    for key, item in public_horses.items():
        number = str((item or {}).get("horse_number") or key or "").strip()
        if not number.isdigit():
            continue
        number = str(int(number))
        if number in manual_numbers:
            continue
        merged[number] = {**item, "horse_number": number, "workouts": list(item.get("workouts") or [])}

    return {
        "schema_version": "1.1.0",
        "format": manual.get("format") or public.get("format") or "netkeiba_public",
        "source": "per-runner merge: manual raw observations take precedence; public observations fill missing runners",
        "target_date": manual.get("target_date") or public.get("target_date"),
        "horses": merged,
        "cohort_records": list(manual.get("cohort_records") or []) + list(public.get("cohort_records") or []),
        "merge_audit": {
            "manual_runner_count": len(manual_horses),
            "public_runner_count": len(public_horses),
            "merged_runner_count": len(merged),
            "public_fallback_runner_count": sum(
                1 for number in merged
                if number not in manual_numbers
            ),
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manual", default="")
    parser.add_argument("--public", default="")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    def read(path):
        return json.loads(Path(path).read_text(encoding="utf-8")) if path and Path(path).exists() else {}
    result = merge_observations(read(args.manual), read(args.public))
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result["merge_audit"], ensure_ascii=False))


if __name__ == "__main__":
    main()
