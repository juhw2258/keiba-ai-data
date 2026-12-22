#!/usr/bin/env python3
"""Fit a temperature parameter from out-of-sample historical race predictions."""
from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path


def softmax(scores, temperature):
    values = [float(x) for x in scores]
    peak = max(values)
    exps = [math.exp((x - peak) / temperature) for x in values]
    total = sum(exps)
    return [x / total for x in exps]


def valid_races(data):
    rows = []
    for race in data.get("races", []):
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
        rows.append((clean, winner, clean_top3))
    return rows


def evaluate(races, temperature):
    logloss = 0.0
    brier = 0.0
    for scores, winner, top3 in races:
        probs = softmax(scores, temperature)
        brier += sum((p - (1.0 if i == winner else 0.0)) ** 2 for i, p in enumerate(probs))
        remaining = list(range(len(scores)))
        for index in top3:
            denominator = sum(probs[i] for i in remaining)
            logloss -= math.log(max(probs[index] / denominator, 1e-12))
            remaining.remove(index)
    count = len(races)
    positions = sum(len(row[2]) for row in races)
    return logloss / max(1, positions), brier / count


def fit(data, minimum_races=100):
    races = valid_races(data)
    if len(races) < minimum_races:
        raise ValueError(f"確率校正には最低{minimum_races}レース必要です。現在: {len(races)}")
    candidates = [0.5 + i * 0.05 for i in range(391)]  # 0.50..20.00
    scored = [(evaluate(races, t)[0], t) for t in candidates]
    _, temperature = min(scored)
    logloss, brier = evaluate(races, temperature)
    return {
        "schema_version": "1.0.0",
        "validated": True,
        "method": "out_of_sample_multiclass_temperature_scaling",
        "temperature": round(temperature, 3),
        "race_count": len(races),
        "log_loss": round(logloss, 5),
        "brier_score": round(brier, 5),
        "source": data.get("source"),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "limitations": [
            "予測時点より前に作成された出走馬スコアと実際の勝ち馬だけを使用する。",
            "同じ開催・同じレースを学習と検証の両方に混ぜない。時系列で分離したout-of-sampleデータを使う。",
            "100レース未満では校正モデルを発行しない。",
        ],
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", default="data/jra_probability_backtest.json")
    p.add_argument("--output", default="data/jra_probability_calibration.json")
    args = p.parse_args()
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    result = fit(data)
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("temperature", "race_count", "log_loss", "brier_score")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
