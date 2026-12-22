#!/usr/bin/env python3
"""Fit probability temperature on earlier races and evaluate on a later holdout."""
from __future__ import annotations

import argparse
import json
import math
from datetime import date, datetime, timezone
from pathlib import Path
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
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def softmax(scores, temperature):
    values = [float(x) for x in scores]
    peak = max(values)
    exps = [math.exp((x - peak) / temperature) for x in values]
    total = sum(exps)
    return [x / total for x in exps]


def valid_races(data):
    rows = []
    for race in data.get("races", []):
        if race.get("field_complete") is False or race.get("result_top3_complete") is False:
            continue
        race_day = parse_day(race.get("date"))
        # Same-day snapshots count only when saved before 08:45 JST.
        if not race_day or not is_pre_race_snapshot(race.get("prediction_created_at"), race_day):
            continue
        scores = race.get("scores", [])
        winner = race.get("winner_index")
        if not isinstance(scores, list) or len(scores) < 3:
            continue
        if not isinstance(winner, int) or winner < 0 or winner >= len(scores):
            continue
        try:
            clean = [float(x) for x in scores]
        except (TypeError, ValueError):
            continue
        top3 = race.get("top3_indices") or [winner]
        if not isinstance(top3, list):
            top3 = [winner]
        clean_top3 = []
        for index in top3[:3]:
            if isinstance(index, int) and 0 <= index < len(clean) and index not in clean_top3:
                clean_top3.append(index)
        if not clean_top3 or clean_top3[0] != winner:
            clean_top3 = [winner]
        rows.append({
            "date": race_day,
            "scores": clean,
            "winner": winner,
            "top3": clean_top3,
        })
    return sorted(rows, key=lambda x: x["date"])


def evaluate(races, temperature):
    logloss = 0.0
    brier = 0.0
    for race in races:
        probs = softmax(race["scores"], temperature)
        winner = race["winner"]
        top3 = race["top3"]
        brier += sum((p - (1.0 if i == winner else 0.0)) ** 2 for i, p in enumerate(probs))
        remaining = list(range(len(probs)))
        for index in top3:
            denominator = sum(probs[i] for i in remaining)
            logloss -= math.log(max(probs[index] / denominator, 1e-12))
            remaining.remove(index)
    count = len(races)
    positions = sum(len(row["top3"]) for row in races)
    return logloss / max(1, positions), brier / count


def fit(data, minimum_races=100, validation_fraction=0.2):
    races = valid_races(data)
    if len(races) < minimum_races:
        raise ValueError(f"確率校正には最低{minimum_races}件の事前予測レースが必要です。現在: {len(races)}")
    # Split by whole race dates, never placing races from the same day in
    # both training and holdout sets.
    unique_dates = sorted({row["date"] for row in races})
    if len(unique_dates) < 2:
        raise ValueError("時系列校正には最低2つの開催日が必要です。")
    date_split = int(len(unique_dates) * (1.0 - validation_fraction))
    date_split = max(1, min(date_split, len(unique_dates) - 1))
    holdout_start = unique_dates[date_split]
    training = [row for row in races if row["date"] < holdout_start]
    validation = [row for row in races if row["date"] >= holdout_start]
    if len(validation) < 20:
        raise ValueError(f"時系列検証には最低20レース必要です。現在: {len(validation)}")
    candidates = [0.5 + i * 0.05 for i in range(391)]  # 0.50..20.00
    scored = [(evaluate(training, t)[0], t) for t in candidates]
    _, temperature = min(scored)
    train_logloss, train_brier = evaluate(training, temperature)
    validation_logloss, validation_brier = evaluate(validation, temperature)
    return {
        "schema_version": "1.1.0",
        "validated": True,
        "method": "chronological_holdout_temperature_scaling",
        "temperature": round(temperature, 3),
        "race_count": len(races),
        "training_race_count": len(training),
        "validation_race_count": len(validation),
        "training_date_range": [training[0]["date"].isoformat(), training[-1]["date"].isoformat()],
        "validation_date_range": [validation[0]["date"].isoformat(), validation[-1]["date"].isoformat()],
        "training_log_loss": round(train_logloss, 5),
        "training_brier_score": round(train_brier, 5),
        "log_loss": round(validation_logloss, 5),
        "brier_score": round(validation_brier, 5),
        "source": data.get("source"),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "limitations": [
            "レース前に保存された予測だけを使用。前日以前、または当日08:45 JSTより前の記録のみ採用。",
            "日付順の前80%で温度を学習し、後20%を未使用の時系列ホールドアウトとして評価。",
            "ホールドアウトは学習に使用しない。新しい開催データが蓄積したら定期的に再評価。",
            "100レース未満、または検証20レース未満では校正モデルを発行しない。",
        ],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="data/jra_probability_backtest.json")
    parser.add_argument("--output", default="data/jra_probability_calibration.json")
    args = parser.parse_args()
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    result = fit(data)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in (
        "temperature", "race_count", "training_race_count", "validation_race_count",
        "log_loss", "brier_score"
    )}, ensure_ascii=False))


if __name__ == "__main__":
    main()
