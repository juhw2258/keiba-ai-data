#!/usr/bin/env python3
"""Persist immutable pre-race score snapshots for future chronological calibration.

Prior-day snapshots or same-day snapshots before 08:45 JST are retained. Same-race
refreshes replace older snapshots, while completed/old races are never rewritten.
"""
from __future__ import annotations
import argparse
import json
from datetime import datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


SAME_DAY_PRE_RACE_CUTOFF = time(8, 45)  # Conservative margin before JRA's first race.

def is_pre_race_snapshot(created_at: str, race_day) -> bool:
    """Accept prior-day snapshots and same-day snapshots before 08:45 JST."""
    try:
        created = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        local = created.astimezone(ZoneInfo("Asia/Tokyo"))
        return local.date() < race_day or (
            local.date() == race_day and local.time().replace(tzinfo=None) < SAME_DAY_PRE_RACE_CUTOFF
        )
    except (TypeError, ValueError):
        return False


def snapshot(prediction: dict, ranking: dict, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    created_at = now.astimezone(timezone.utc).isoformat()
    today_jst = now.astimezone(ZoneInfo("Asia/Tokyo")).date()
    races = []
    source_races = ranking.get("race", {}).get("races", []) or ranking.get("races", [])
    def normalized_race_number(value):
        digits = "".join(ch for ch in str(value or "") if ch.isdigit())
        return str(int(digits)) if digits else ""
    def normalized_day(value):
        digits = "".join(ch for ch in str(value or "") if ch.isdigit())
        return digits[:8] if len(digits) >= 8 else str(value or "")
    source_index = {(normalized_day(x.get("date")), x.get("venue"), normalized_race_number(x.get("race_number"))): x for x in source_races}
    for race in prediction.get("races", []):
        raw_date = str(race.get("date") or "")
        try:
            race_day = datetime.strptime(raw_date[:10], "%Y-%m-%d").date() if "-" in raw_date else datetime.strptime(raw_date[:8], "%Y%m%d").date()
        except ValueError:
            continue
        # Same-day predictions are accepted only before the conservative 08:45 JST cutoff.
        if race_day < today_jst or not is_pre_race_snapshot(created_at, race_day):
            continue
        all_runners = list(race.get("ranking", []))
        active = [h for h in all_runners if h.get("provisional_score", h.get("final_score")) is not None]
        if len(active) < 3:
            continue
        field_complete = (
            len(active) == len(all_runners)
            and all(h.get("horse_number") is not None and h.get("horse_name") for h in all_runners)
        )
        races.append({
            "race_key": f"{race_day.isoformat()}|{race.get('venue')}|{race.get('race_number')}",
            "date": race_day.isoformat(),
            "venue": race.get("venue"),
            "race_number": race.get("race_number"),
            "race_title": race.get("race_title"),
            "prediction_created_at": created_at,
            "scores": [float(h.get("provisional_score", h.get("final_score"))) for h in active],
            "ranking": [{"horse_number": h.get("horse_number"), "horse_name": h.get("horse_name"), "provisional_score": (float(h.get("provisional_score", h.get("final_score"))) if h.get("provisional_score", h.get("final_score")) is not None else None)} for h in all_runners],
            "horse_numbers": [h.get("horse_number") for h in all_runners],
            "horse_names": [h.get("horse_name") for h in all_runners],
            "field_runner_count": len(all_runners),
            "scored_runner_count": len(active),
            "field_complete": field_complete,
            "source_card_url": (source_index.get((race_day.strftime("%Y%m%d"), race.get("venue"), normalized_race_number(race.get("race_number")))) or {}).get("url"),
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
    if not fresh.get("races"):
        if existing:
            return {**existing, "snapshot_count": len(by_key)}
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
