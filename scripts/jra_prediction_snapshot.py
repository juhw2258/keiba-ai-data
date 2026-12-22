#!/usr/bin/env python3
"""Persist immutable pre-race score snapshots for future chronological calibration.

Only races dated after the snapshot's JST calendar date are retained. Same-race
refreshes replace older snapshots, while completed/old races are never rewritten.
"""
from __future__ import annotations
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


def snapshot(prediction: dict, ranking: dict, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    created_at = now.astimezone(timezone.utc).isoformat()
    today_jst = now.astimezone(ZoneInfo("Asia/Tokyo")).date()
    races = []
    for race in prediction.get("races", []):
        raw_date = str(race.get("date") or "")
        try:
            race_day = datetime.strptime(raw_date[:10], "%Y-%m-%d").date() if "-" in raw_date else datetime.strptime(raw_date[:8], "%Y%m%d").date()
        except ValueError:
            continue
        # Strictly pre-race calendar-day snapshots avoid post-race leakage.
        if race_day <= today_jst:
            continue
        active = [h for h in race.get("ranking", []) if h.get("final_score") is not None]
        if len(active) < 3:
            continue
        races.append({
            "race_key": f"{race_day.isoformat()}|{race.get('venue')}|{race.get('race_number')}",
            "date": race_day.isoformat(),
            "venue": race.get("venue"),
            "race_number": race.get("race_number"),
            "race_title": race.get("race_title"),
            "prediction_created_at": created_at,
            "scores": [float(h["final_score"]) for h in active],
            "horse_numbers": [h.get("horse_number") for h in active],
            "horse_names": [h.get("horse_name") for h in active],
            "source_card_url": next((x.get("url") for x in ranking.get("source_races", [])
                                     if x.get("date") == race_day.strftime("%Y%m%d")
                                     and x.get("venue") == race.get("venue")
                                     and str(x.get("race_number")) == str(race.get("race_number"))), None),
            "source": "Oakes AI Classic pre-race snapshot",
        })
    return {
        "schema_version": "1.0.0",
        "updated_at": created_at,
        "source": "Chronological pre-race score snapshots; outcomes joined separately from JRA official results",
        "races": races,
    }


def merge(existing: dict, fresh: dict) -> dict:
    by_key = {x.get("race_key"): x for x in existing.get("races", []) if x.get("race_key")}
    for row in fresh.get("races", []):
        key = row.get("race_key")
        if not key:
            continue
        previous = by_key.get(key)
        if not previous or row.get("prediction_created_at", "") > previous.get("prediction_created_at", ""):
            by_key[key] = row
    rows = sorted(by_key.values(), key=lambda x: (x.get("date", ""), x.get("race_key", "")))
    return {**fresh, "races": rows, "snapshot_count": len(rows)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--prediction", default="jra_classic_prediction.json")
    p.add_argument("--ranking", default="jra_week_data.json")
    p.add_argument("--history", default="data/jra_prediction_snapshots.json")
    p.add_argument("--output", default="data/jra_prediction_snapshots.json")
    args = p.parse_args()
    prediction = json.loads(Path(args.prediction).read_text(encoding="utf-8"))
    ranking = json.loads(Path(args.ranking).read_text(encoding="utf-8"))
    existing = json.loads(Path(args.history).read_text(encoding="utf-8")) if Path(args.history).is_file() else {}
    result = merge(existing, snapshot(prediction, ranking))
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"new_snapshot_total": result["snapshot_count"], "output": args.output}, ensure_ascii=False))


if __name__ == "__main__":
    main()
