#!/usr/bin/env python3
"""Merge workflow-local prediction history with the latest main-branch history."""
from __future__ import annotations
import argparse
import json
from pathlib import Path


def load(path: str) -> dict:
    file = Path(path)
    return json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {}


def merge_rows(remote_rows: list[dict], local_rows: list[dict], key: str) -> tuple[list[dict], int]:
    merged = {str(row[key]): row for row in remote_rows if row.get(key)}
    changes = 0
    for row in local_rows:
        value = row.get(key)
        if not value:
            continue
        identity = str(value)
        previous = merged.get(identity)
        if previous is None:
            merged[identity] = row
            changes += 1
        elif str(row.get("prediction_created_at", "")) > str(previous.get("prediction_created_at", "")):
            merged[identity] = row
            changes += 1
    return sorted(merged.values(), key=lambda x: (x.get("date", ""), str(x.get(key, "")))), changes


def merge_snapshot_history(remote: dict, local: dict) -> tuple[dict, int]:
    rows, changes = merge_rows(remote.get("races", []), local.get("races", []), "race_key")
    if changes == 0:
        return remote or local, 0
    result = {
        **(remote or local),
        "schema_version": "1.0.0",
        "source": "Chronological pre-race score snapshots; outcomes joined separately from JRA official results",
        "updated_at": max(str(remote.get("updated_at", "")), str(local.get("updated_at", ""))),
        "races": rows,
        "snapshot_count": len(rows),
    }
    return result, changes


def merge_backtest_history(remote: dict, local: dict) -> tuple[dict, int]:
    rows, changes = merge_rows(remote.get("races", []), local.get("races", []), "race_key")
    if changes == 0:
        return remote or local, 0
    result = {
        **(remote or local),
        "schema_version": "1.0.0",
        "source": "JRA official pre-race predictions joined to official results",
        "updated_at": max(str(remote.get("updated_at", "")), str(local.get("updated_at", ""))),
        "races": rows,
        "new_races_added": changes,
        "skipped": [],
    }
    return result, changes


def write_if_changed(path: str, value: dict, remote: dict) -> None:
    if value == remote:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--local-snapshots", required=True)
    p.add_argument("--remote-snapshots", required=True)
    p.add_argument("--local-backtest", required=True)
    p.add_argument("--remote-backtest", required=True)
    args = p.parse_args()
    local_snapshots = load(args.local_snapshots)
    remote_snapshots = load(args.remote_snapshots)
    local_backtest = load(args.local_backtest)
    remote_backtest = load(args.remote_backtest)
    snapshots, snapshot_changes = merge_snapshot_history(remote_snapshots, local_snapshots)
    backtest, backtest_changes = merge_backtest_history(remote_backtest, local_backtest)
    write_if_changed(args.remote_snapshots, snapshots, remote_snapshots)
    write_if_changed(args.remote_backtest, backtest, remote_backtest)
    print(json.dumps({
        "snapshot_changes": snapshot_changes,
        "snapshot_total": len(snapshots.get("races", [])),
        "backtest_changes": backtest_changes,
        "backtest_total": len(backtest.get("races", [])),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
