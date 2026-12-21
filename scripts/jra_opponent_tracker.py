#!/usr/bin/env python3
"""Deduplicate JRA reference races and follow each race's top three horses.

Only public JRA smartphone pages are requested. Horse profile pages are cached
within the run so the same horse is fetched only once.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

from jra_client import JRAClient


def parse_jra_date(value: str) -> date | None:
    match = re.search(r"(20\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日", value)
    if not match:
        return None
    try:
        return date(*(int(x) for x in match.groups()))
    except ValueError:
        return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="jra_race_data.json")
    parser.add_argument("--output", default="jra_opponent_data.json")
    parser.add_argument("--history-limit", type=int, default=15)
    parser.add_argument("--delay", type=float, default=1.0)
    args = parser.parse_args()

    source = json.loads(Path(args.input).read_text(encoding="utf-8"))
    runners = source["race"]["runners"]

    # Merge repeated reference-race URLs from all runners' previous starts.
    references: dict[str, dict] = {}
    for runner in runners:
        for past in runner.get("recent_history", []):
            url = past.get("race_result_url")
            if not url:
                continue
            item = references.setdefault(url, {
                "url": url,
                "appearances": [],
                "race_summary": past.get("race_summary", ""),
            })
            item["appearances"].append({
                "horse_name": runner.get("horse_name"),
                "horse_number": runner.get("horse_number"),
            })

    client = JRAClient(delay_seconds=args.delay, timeout=15)
    horse_profiles: dict[str, dict] = {}
    reference_results = []
    failures = []

    for url, reference in references.items():
        try:
            result = client.race_result(url)
            race_date = parse_jra_date(reference["race_summary"])
            top3 = result["top3"]
            reference_results.append({
                **reference,
                "race_date": race_date.isoformat() if race_date else None,
                "race_title": result.get("title", ""),
                "top3": top3,
            })
            for horse in top3:
                profile_url = horse.get("horse_profile_url")
                if profile_url and profile_url not in horse_profiles:
                    try:
                        profile = client.horse_history(
                            profile_url, limit=args.history_limit
                        )
                        horse_profiles[profile_url] = profile
                    except Exception as exc:
                        failures.append({
                            "kind": "horse_profile",
                            "url": profile_url,
                            "error": str(exc),
                        })
                        horse_profiles[profile_url] = {"history": []}
        except Exception as exc:
            failures.append({
                "kind": "reference_race",
                "url": url,
                "error": str(exc),
            })

    # For each top-three finisher, find the first two starts after that race.
    tracked = []
    next_start_counts = Counter()
    for reference in reference_results:
        race_date = date.fromisoformat(reference["race_date"]) if reference["race_date"] else None
        tracked_top3 = []
        for horse in reference["top3"]:
            profile_url = horse.get("horse_profile_url")
            profile = horse_profiles.get(profile_url or "", {})
            later_runs = []
            for run in profile.get("history", []):
                run_date = parse_jra_date(run.get("race_summary", ""))
                if race_date and run_date and run_date > race_date:
                    later_runs.append({
                        **run,
                        "date": run_date.isoformat(),
                    })
            later_runs.sort(key=lambda x: x["date"])
            next_starts = later_runs[:2]
            if next_starts:
                next_start_counts["found"] += 1
            else:
                next_start_counts["not_found_in_profile"] += 1
            tracked_top3.append({
                "finish": horse.get("finish"),
                "horse_number": horse.get("horse_number"),
                "horse_name": horse.get("horse_name"),
                "horse_profile_url": profile_url,
                "next_starts": next_starts,
                "next_start_status": "found" if next_starts else "not_found_in_profile",
            })
        tracked.append({
            "race_url": reference["url"],
            "race_summary": reference["race_summary"],
            "race_date": reference["race_date"],
            "appearances_in_target_field": reference["appearances"],
            "top3_followup": tracked_top3,
        })

    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official website",
        "target_race_url": source["race"]["url"],
        "target_runner_count": len(runners),
        "target_history_count": sum(len(x.get("recent_history", [])) for x in runners),
        "unique_reference_race_count": len(references),
        "reference_races_fetched": len(reference_results),
        "unique_top3_horse_profiles": len(horse_profiles),
        "top3_horses_with_next_start": next_start_counts["found"],
        "top3_horses_without_next_start_in_profile": next_start_counts["not_found_in_profile"],
        "failures": failures,
        "reference_races": tracked,
    }
    Path(args.output).write_text(
        json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({
        "target_runners": len(runners),
        "history_rows": output["target_history_count"],
        "unique_reference_races": len(references),
        "reference_races_fetched": len(reference_results),
        "unique_top3_horse_profiles": len(horse_profiles),
        "top3_horses_with_next_start": next_start_counts["found"],
        "top3_horses_without_next_start_in_profile": next_start_counts["not_found_in_profile"],
        "failures": len(failures),
        "output": args.output,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
