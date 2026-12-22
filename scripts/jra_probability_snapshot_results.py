#!/usr/bin/env python3
"""Join saved pre-race snapshots to JRA official results after race day."""
from __future__ import annotations
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from jra_client import JRAClient
from jra_probability_backtest import extract_result_url, make_backtest_entry


def collect(snapshots: dict, history: dict, client, today=None) -> dict:
    today = today or datetime.now(ZoneInfo("Asia/Tokyo")).date()
    rows = list(history.get("races", []))
    existing = {x.get("race_key") for x in rows}
    added, skipped = [], []
    for saved in snapshots.get("races", []):
        key = saved.get("race_key")
        if not key or key in existing:
            continue
        try:
            race_day = datetime.strptime(saved.get("date", ""), "%Y-%m-%d").date()
        except ValueError:
            skipped.append({"race": key, "reason": "invalid_race_date"})
            continue
        if race_day > today:
            continue
        try:
            created = saved.get("prediction_created_at")
            created_day = datetime.fromisoformat(str(created).replace("Z", "+00:00")).astimezone(ZoneInfo("Asia/Tokyo")).date()
            if created_day >= race_day:
                skipped.append({"race": key, "reason": "snapshot_not_pre_race"})
                continue
            card_url = saved.get("source_card_url")
            if not card_url:
                skipped.append({"race": key, "reason": "official_card_url_missing"})
                continue
            soup = client.get_soup(card_url)
            result_url = extract_result_url(soup, card_url)
            if not result_url:
                skipped.append({"race": key, "reason": "official_result_not_published"})
                continue
            result = client.race_result(result_url)
            ranking = [
                {"horse_number": number, "horse_name": name, "final_score": score}
                for number, name, score in zip(
                    saved.get("horse_numbers", []),
                    saved.get("horse_names", []),
                    saved.get("scores", []),
                )
            ]
            predicted = {
                "date": saved.get("date"), "venue": saved.get("venue"),
                "race_number": saved.get("race_number"), "ranking": ranking,
            }
            entry = make_backtest_entry(predicted, result, created)
            if entry:
                entry["source_card_url"] = card_url
                added.append(entry)
                existing.add(key)
            else:
                skipped.append({"race": key, "reason": "winner_not_in_scored_field"})
        except Exception as exc:
            skipped.append({"race": key, "reason": str(exc)})
    merged = rows + added
    merged.sort(key=lambda x: (x.get("date", ""), x.get("race_key", "")))
    return {
        "schema_version": "1.0.0",
        "source": "JRA official results joined to persisted pre-race snapshots",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "races": merged,
        "new_races_added": len(added),
        "skipped": skipped,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--snapshots", default="data/jra_prediction_snapshots.json")
    p.add_argument("--history", default="data/jra_probability_backtest.json")
    p.add_argument("--output", default="data/jra_probability_backtest.json")
    p.add_argument("--delay", type=float, default=0.8)
    args = p.parse_args()
    snapshots = json.loads(Path(args.snapshots).read_text(encoding="utf-8"))
    history = json.loads(Path(args.history).read_text(encoding="utf-8")) if Path(args.history).is_file() else {}
    client = JRAClient(delay_seconds=args.delay, timeout=20, cache_dir=".cache/jra")
    result = collect(snapshots, history, client)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"new_races_added": result["new_races_added"],
                      "total_races": len(result["races"]),
                      "skipped": len(result["skipped"]), "output": args.output}, ensure_ascii=False))


if __name__ == "__main__":
    main()
