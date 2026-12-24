#!/usr/bin/env python3
"""Build the minimal verified manual-input envelope from a JRA-collected target race.

This is an input convenience adapter only. It does not score or alter any
prediction stage; the official JRA collector remains the source of entrants.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--date", required=True)
    parser.add_argument("--venue", required=True)
    parser.add_argument("--race-number", required=True, type=int)
    args = parser.parse_args()

    source = json.loads(Path(args.source).read_text(encoding="utf-8"))
    date = str(args.date).replace("-", "")
    runners = source.get("race", {}).get("runners") or []
    if not runners:
        raise SystemExit("JRA公式取得データに対象レースの出走馬がありません")
    normalized = []
    for row in runners:
        number = row.get("horse_number")
        name = str(row.get("horse_name") or "").strip()
        if number is None or not name:
            raise SystemExit(f"JRA公式出走馬データが不足しています: {row}")
        normalized.append({"horse_number": int(number), "horse_name": name})
    normalized.sort(key=lambda x: x["horse_number"])
    payload = {
        "date": f"{date[:4]}-{date[4:6]}-{date[6:8]}",
        "venue": args.venue,
        "race_number": args.race_number,
        "ranking_only": True,
        "runners": normalized,
        "fixture_note": "日付・競馬場・R指定による自動起動。出走馬はJRA公式取得データから構成。",
    }
    Path(args.output).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({
        "status": "created_from_official_jra_data",
        "date": payload["date"],
        "venue": args.venue,
        "race_number": args.race_number,
        "runner_count": len(normalized),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
