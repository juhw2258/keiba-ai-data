#!/usr/bin/env python3
"""Select one target JRA race from a verified date-wide collection."""
from __future__ import annotations
import argparse
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="jra_week_data.json")
    parser.add_argument("--output", default="jra_week_data_selected.json")
    parser.add_argument("--venue", default="all", help="Venue name or all")
    parser.add_argument("--race-number", default="all", help="Race number or all")
    args = parser.parse_args()

    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    venue_filter = None if args.venue.lower() == "all" else args.venue
    race_filter = None if args.race_number.lower() == "all" else int(args.race_number)

    races = [
        item for item in data.get("races", [])
        if (venue_filter is None or item.get("venue") == venue_filter)
        and (race_filter is None or int(item.get("race_number") or 0) == race_filter)
    ]
    if not races:
        raise SystemExit(
            f"No race matched venue={args.venue!r}, race_number={args.race_number!r}"
        )

    selected_keys = {
        (item.get("date"), item.get("venue"), int(item.get("race_number") or 0))
        for item in races
    }
    race_data = data.get("race", {})
    runners = [
        runner for runner in race_data.get("runners", [])
        if (
            runner.get("race_date"),
            runner.get("venue"),
            int(runner.get("race_number") or 0),
        ) in selected_keys
    ]
    if not runners:
        raise SystemExit("Selected race metadata exists, but no matching runners were found")

    data["races"] = races
    data["race_count"] = len(races)
    data["runner_entries"] = len(runners)
    data["unique_target_horse_profiles"] = len({
        x.get("horse_profile_url") for x in runners if x.get("horse_profile_url")
    })
    data["history_rows"] = sum(len(x.get("recent_history", [])) for x in runners)
    race_data["races"] = races
    race_data["runners"] = runners
    race_data["url"] = races[0].get("url")
    data["race"] = race_data
    data["selection"] = {
        "venue": args.venue,
        "race_number": args.race_number,
        "race_count": len(races),
        "runner_count": len(runners),
    }
    Path(args.output).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(data["selection"], ensure_ascii=False))


if __name__ == "__main__":
    main()
