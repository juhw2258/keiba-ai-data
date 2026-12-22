#!/usr/bin/env python3
"""Collect strictly post-race JRA results for pre-race probability backtesting."""
from __future__ import annotations

import argparse
import json
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from jra_client import JRAClient
from jra_prediction_snapshot import is_pre_race_snapshot


def parse_day(value):
    if not value:
        return None
    text = str(value)
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            pass
    return None


def extract_result_url(soup, page_url):
    for link in soup.select("a[href*='accessS.html']"):
        label = link.get_text(" ", strip=True)
        if "結果" in label:
            return urljoin(page_url, link.get("href", ""))
    return None


def make_backtest_entry(prediction_race, result, prediction_created_at):
    race_day = parse_day(prediction_race.get("date"))
    if not race_day or not is_pre_race_snapshot(prediction_created_at, race_day):
        return None
    ranking_rows = prediction_race.get("ranking", [])
    active = [h for h in ranking_rows
              if h.get("provisional_score", h.get("final_score")) is not None]
    if prediction_race.get("field_runner_count") is not None and prediction_race.get("field_complete") is not True:
        return None
    if prediction_race.get("field_runner_count") is not None and len(active) != int(prediction_race["field_runner_count"]):
        return None
    def norm(value):
        return unicodedata.normalize("NFKC", str(value or "")).strip()
    winner = next((h for h in result.get("runners", []) if norm(h.get("finish")) == "1"), None)
    if not winner:
        return None
    def active_index(result_horse):
        return next((i for i, h in enumerate(active)
                     if str(h.get("horse_number")) == str(result_horse.get("horse_number"))
                     and norm(h.get("horse_name")) == norm(result_horse.get("horse_name"))), None)
    winner_index = active_index(winner)
    if winner_index is None or len(active) < 3:
        return None
    top3_indices = []
    finishers = sorted(
        [h for h in result.get("runners", []) if norm(h.get("finish")).isdigit()
         and 1 <= int(norm(h.get("finish"))) <= 3],
        key=lambda h: int(norm(h.get("finish"))),
    )
    for finisher in finishers:
        index = active_index(finisher)
        if index is not None and index not in top3_indices:
            top3_indices.append(index)
    if len(finishers) < 3 or len(top3_indices) < 3 or top3_indices[0] != winner_index:
        return None
    return {
        "race_key": f"{race_day.isoformat()}|{prediction_race.get('venue')}|{prediction_race.get('race_number')}",
        "date": race_day.isoformat(),
        "venue": prediction_race.get("venue"),
        "race_number": prediction_race.get("race_number"),
        "prediction_created_at": prediction_created_at,
        "scores": [float(h.get("provisional_score", h.get("final_score"))) for h in active],
        "horse_numbers": [h.get("horse_number") for h in active],
        "horse_names": [h.get("horse_name") for h in active],
        "winner_index": winner_index,
        "top3_indices": top3_indices,
        "winner_horse_name": winner.get("horse_name"),
        "result_top3_complete": True,
        "field_complete": True,
        "source": "JRA official race result",
    }


def collect(source, prediction, ranking, history, client):
    prediction_created_at = ranking.get("prediction_created_at") or ranking.get("generated_at")
    history_rows = list(history.get("races", []))
    existing = {x.get("race_key") for x in history_rows}
    source_races = {
        (str(r.get("date")), r.get("venue"), str(r.get("race_number"))): r
        for r in source.get("races", [])
    }
    added = []
    skipped = []
    for predicted in prediction.get("races", []):
        race_day = parse_day(predicted.get("date"))
        race_prediction_created_at = predicted.get("prediction_created_at") or prediction_created_at
        if not race_day or not is_pre_race_snapshot(race_prediction_created_at, race_day):
            skipped.append({"race": predicted.get("race_title"), "reason": "prediction_not_verified_as_pre_race"})
            continue
        key = (race_day.strftime("%Y%m%d"), predicted.get("venue"), str(predicted.get("race_number")))
        card = source_races.get(key) or {"url": predicted.get("source_card_url")}
        if not card or not card.get("url"):
            skipped.append({"race": predicted.get("race_title"), "reason": "source_card_missing"})
            continue
        race_key = f"{race_day.isoformat()}|{predicted.get('venue')}|{predicted.get('race_number')}"
        if race_key in existing:
            continue
        try:
            soup = client.get_soup(card["url"])
            result_url = extract_result_url(soup, card["url"])
            if not result_url:
                skipped.append({"race": race_key, "reason": "result_not_published"})
                continue
            result = client.race_result(result_url)
            entry = make_backtest_entry(predicted, result, race_prediction_created_at)
            if entry:
                added.append(entry)
                existing.add(race_key)
            else:
                skipped.append({"race": race_key, "reason": "winner_not_in_scored_field"})
        except Exception as exc:
            skipped.append({"race": race_key, "reason": str(exc)})
    merged = history_rows + added
    merged.sort(key=lambda x: (x.get("date", ""), x.get("race_key", "")))
    return {
        "schema_version": "1.0.0",
        "source": "JRA official pre-race predictions joined to official results",
        "updated_at": (datetime.now(timezone.utc).isoformat() if added else history.get("updated_at") or datetime.now(timezone.utc).isoformat()),
        "races": merged,
        "new_races_added": len(added),
        "skipped": skipped,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", default="jra_week_data.json")
    p.add_argument("--prediction", default="jra_classic_prediction.json")
    p.add_argument("--ranking", default="jra_provisional_ranking.json")
    p.add_argument("--history", default="data/jra_probability_backtest.json")
    p.add_argument("--output", default="data/jra_probability_backtest.json")
    p.add_argument("--delay", type=float, default=0.8)
    p.add_argument("--cache-dir", default=".cache/jra")
    args = p.parse_args()
    source = json.loads(Path(args.source).read_text(encoding="utf-8"))
    prediction = json.loads(Path(args.prediction).read_text(encoding="utf-8"))
    ranking = json.loads(Path(args.ranking).read_text(encoding="utf-8"))
    history = json.loads(Path(args.history).read_text(encoding="utf-8")) if Path(args.history).is_file() else {}
    client = JRAClient(delay_seconds=args.delay, timeout=20, cache_dir=args.cache_dir)
    result = collect(source, prediction, ranking, history, client)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"new_races_added": result["new_races_added"],
                      "total_races": len(result["races"]),
                      "skipped": len(result["skipped"]),
                      "output": args.output}, ensure_ascii=False))


if __name__ == "__main__":
    main()
