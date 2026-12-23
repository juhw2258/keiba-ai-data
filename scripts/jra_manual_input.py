#!/usr/bin/env python3
"""Merge user-pasted race-card/workout data into verified JRA historical source.

The pasted card is the target-field authority. Official JRA collection remains
the source for past starts and reference-race URLs; this adapter refuses to
silently rank a different or incomplete field.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

from jra_client import JRAClient


def compact_date(value: str) -> str:
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) >= 8:
        return digits[:8]
    raise ValueError(f"開催日をYYYY-MM-DDで指定してください: {value!r}")


def load_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


WORKOUT_WEIGHTS = {
    "chase": 0.25, "partner": 0.22, "finish": 0.18,
    "total_time": 0.15, "final_work": 0.12, "condition_fit": 0.08,
}


def normalize_workout(value, horse_key: str) -> dict:
    item = dict(value) if isinstance(value, dict) else {"score": value}
    components = item.get("component_scores") or {}
    if components and item.get("score") is None:
        weighted, weight_sum = 0.0, 0.0
        for key, raw in components.items():
            if key not in WORKOUT_WEIGHTS:
                raise ValueError(f"未対応の調教評価項目: {horse_key}/{key}")
            score = float(raw)
            if not 0 <= score <= 100:
                raise ValueError(f"調教構成点は0〜100: {horse_key}/{key}")
            weighted += WORKOUT_WEIGHTS[key] * score
            weight_sum += WORKOUT_WEIGHTS[key]
        if weight_sum >= 0.35:
            item["score"] = round(weighted / weight_sum, 1)
            item.setdefault("confidence", round(weight_sum, 2))
        else:
            item["score"] = None
            item.setdefault("confidence", 0.0)
            item["status"] = "insufficient_workout_evidence"
    score = item.get("score")
    if score is not None:
        score = float(score)
        if not 0 <= score <= 100:
            raise ValueError(f"調教点は0〜100: {horse_key}")
        item["score"] = score
    confidence = float(item.get("confidence", 0.5 if score is not None else 0.0))
    if not 0 <= confidence <= 1:
        raise ValueError(f"調教信頼度は0〜1: {horse_key}")
    item["confidence"] = confidence
    item.setdefault("status", "user_supplied")
    return item



def normalize_workout_observations(data: dict, valid_horse_numbers: set[int]) -> dict | None:
    """Validate source-attributed raw workout sessions for the scoring engine."""
    raw = data.get("workout_observations")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("workout_observations はJSONオブジェクトで指定してください")
    fmt = raw.get("format")
    if fmt not in {"jvlink_raw", "netkeiba_public", "jra_paste"}:
        raise ValueError("workout_observations.format は jvlink_raw / netkeiba_public / jra_paste")
    horses = raw.get("horses") or {}
    if not isinstance(horses, dict) or not horses:
        raise ValueError("workout_observations.horses が空です")
    normalized = {}
    for key, horse in horses.items():
        horse_key = str(key)
        if not horse_key.isdigit() or int(horse_key) not in valid_horse_numbers:
            raise ValueError(f"調教観測データの馬番が出走馬に存在しません: {horse_key}")
        sessions = horse.get("workouts") if isinstance(horse, dict) else None
        if not isinstance(sessions, list) or not sessions:
            raise ValueError(f"調教観測データにworkoutsがありません: {horse_key}")
        for session in sessions:
            if not isinstance(session, dict) or not session.get("date"):
                raise ValueError(f"調教観測データに日付またはセッションがありません: {horse_key}")
        normalized[horse_key] = {**horse, "workouts": sessions}
    return {
        "schema_version": "1.0.0",
        "format": fmt,
        "source": str(raw.get("source") or "user_supplied_source_attributed_workout_observations"),
        "target_date": compact_date(data.get("date")),
        "horses": normalized,
        "cohort_records": raw.get("cohort_records") or [],
    }

def normalize_manual(data: dict) -> tuple[dict, dict]:
    date = compact_date(data.get("date"))
    venue = str(data.get("venue") or "").strip()
    race_number = int(data.get("race_number") or 0)
    valid_venues = {"札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉"}
    if venue not in valid_venues or not 1 <= race_number <= 12:
        raise ValueError("venue はJRA10競馬場の正式表記、race_number は1〜12で指定してください")
    runners = data.get("runners") or []
    if not runners:
        raise ValueError("runners が空です")
    seen_numbers, seen_names = set(), set()
    normalized = []
    for row in runners:
        number = int(row.get("horse_number") or 0)
        name = str(row.get("horse_name") or "").strip()
        if number < 1 or not name:
            raise ValueError("全出走馬に horse_number と horse_name が必要です")
        if number in seen_numbers or name in seen_names:
            raise ValueError(f"馬番または馬名が重複しています: {number} {name}")
        gate_raw = row.get("gate_number", row.get("frame_number"))
        gate_number = None if gate_raw in (None, "") else int(gate_raw)
        if gate_number is not None and not 1 <= gate_number <= 8:
            raise ValueError(f"gate_number は1〜8で指定してください: {number}/{gate_number}")
        seen_numbers.add(number)
        seen_names.add(name)
        normalized_row = {"horse_number": number, "horse_name": name}
        if gate_number is not None:
            normalized_row["gate_number"] = gate_number
        normalized.append(normalized_row)
    workouts = {}
    for key, value in (data.get("workouts") or {}).items():
        horse_key = str(key)
        if not horse_key.isdigit() or int(horse_key) not in seen_numbers:
            raise ValueError(f"調教情報の馬番が出走馬に存在しません: {horse_key}")
        workouts[horse_key] = normalize_workout(value, horse_key)
    race = {
        "date": date,
        "venue": venue,
        "race_number": race_number,
        "race_title": str(data.get("race_title") or ""),
        "conditions": dict(data.get("conditions") or {}),
        "runners": normalized,
    }
    return race, {"horses": workouts, "source": "user_supplied_workout_input"}


def verified_result_going(manual: dict, target: dict) -> dict | None:
    """Fetch an explicitly supplied JRA result page and verify identity before using its going."""
    result_url = str(manual.get("official_result_url") or "").strip()
    if not result_url:
        return None
    if not result_url.startswith("https://www.jra.go.jp/JRADB/accessS.html?CNAME="):
        raise ValueError("official_result_url はJRA公式レース結果URLで指定してください")
    result = JRAClient(delay_seconds=0.25).race_result(result_url)
    summary = str(result.get("race_summary") or "")
    if target["date"][:4] + "年" not in summary or target["venue"] not in summary:
        raise ValueError("公式レース結果ページの日付・競馬場が対象レースと一致しません")
    # The result-page URL is explicitly supplied and the complete horse
    # number/name map is checked below. JRA layouts do not expose a stable
    # textual race-number format across desktop and mobile pages.
    actual_rows = {
        int(row.get("horse_number")): str(row.get("horse_name") or "")
        for row in result.get("runners", []) if row.get("horse_number") is not None
    }
    expected_rows = {row["horse_number"]: row["horse_name"] for row in target["runners"]}
    if actual_rows != expected_rows:
        raise ValueError("公式レース結果ページの出走馬・馬番が貼付対象と一致しません")
    match = re.search(r"(?:芝|ダート|ダ)\s*[:：]?\s*(良|稍重|重|不良)", summary)
    if not match:
        raise ValueError("公式レース結果ページから芝・ダートの馬場状態を確認できません")
    return {"going": match.group(1), "source_url": result_url,
            "race_summary": summary, "verified_runner_count": len(actual_rows)}


def merge_source(source: dict, manual: dict) -> tuple[dict, dict]:
    target, workout_data = normalize_manual(manual)
    races = source.get("races") or source.get("race", {}).get("races") or []
    candidates = [
        r for r in races
        if compact_date(r.get("date") or source.get("requested_date")) == target["date"]
        and str(r.get("venue") or "") == target["venue"]
        and int(r.get("race_number") or 0) == target["race_number"]
    ]
    if len(candidates) != 1:
        raise ValueError(
            f"公式取得データに対象レースが一意にありません: "
            f"{target['date']} {target['venue']} {target['race_number']}R"
        )
    official = candidates[0]
    by_number = {int(x.get("horse_number") or 0): x for x in official.get("runners", [])}
    manual_by_number = {x["horse_number"]: x["horse_name"] for x in target["runners"]}
    if set(by_number) != set(manual_by_number):
        missing = sorted(set(manual_by_number) - set(by_number))
        extra = sorted(set(by_number) - set(manual_by_number))
        raise ValueError(f"出走馬の馬番が公式データと不一致: 公式にない={missing}, 貼付にない={extra}")
    mismatches = [
        (number, manual_name, str(by_number[number].get("horse_name") or ""))
        for number, manual_name in manual_by_number.items()
        if manual_name != str(by_number[number].get("horse_name") or "")
    ]
    if mismatches:
        raise ValueError(f"馬番と馬名の組合せが公式データと不一致: {mismatches}")
    # JRA's responsive race-card parser may omit frame numbers. Preserve a
    # user-pasted frame number only when the official row has no value; if
    # both sources provide one, reject a conflict instead of guessing.
    manual_gates = {
        row["horse_number"]: row.get("gate_number")
        for row in target["runners"] if row.get("gate_number") is not None
    }
    for number, gate_number in manual_gates.items():
        official_gate = by_number[number].get("gate_number")
        if official_gate not in (None, "") and int(official_gate) != gate_number:
            raise ValueError(
                f"枠番がJRA公式データと不一致: 馬番{number} "
                f"公式={official_gate} 貼付={gate_number}"
            )
        if official_gate in (None, ""):
            by_number[number]["gate_number"] = gate_number
    # Official JRA target conditions are authoritative. User input may fill
    # fields absent from the official page, but may never silently overwrite
    # a verified surface/distance/going/course condition.
    official_conditions = dict(official.get("conditions") or {})
    verified_result = verified_result_going(manual, target)
    conflicts = {
        key: (official_conditions[key], value)
        for key, value in target["conditions"].items()
        if key in official_conditions and official_conditions[key] not in (None, "")
        and value not in (None, "") and official_conditions[key] != value
    }
    if verified_result and "going" in conflicts:
        conflicts.pop("going")
    if conflicts:
        raise ValueError(f"入力条件がJRA公式条件と不一致: {conflicts}")
    official["conditions"] = {
        **target["conditions"],
        **{k: v for k, v in official_conditions.items() if v not in (None, "")},
    }
    if verified_result:
        official["conditions"]["going"] = verified_result["going"]
        official["official_result_conditions"] = verified_result
    if target["race_title"]:
        official["manual_race_title"] = target["race_title"]
    official["manual_input_verified"] = True
    official["runners"] = sorted(official["runners"], key=lambda x: int(x.get("horse_number") or 0))
    # Narrow every downstream stage to the pasted target race only.
    # The tracker reads source["race"]["runners"]; the ranking builder reads
    # source["races"], so both views must contain the same verified field.
    source["races"] = [official]
    source["race"] = {
        **(source.get("race") or {}),
        "url": official.get("url") or (source.get("race") or {}).get("url"),
        "runners": official["runners"],
        "races": [official],
    }
    source["race_count"] = 1
    source["runner_entries"] = len(official["runners"])
    source["manual_input"] = {
        "verified": True,
        "target": {k: target[k] for k in ("date", "venue", "race_number")},
        "runner_count": len(target["runners"]),
    }
    return source, workout_data


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, help="jra_week_collector.py の公式取得JSON")
    parser.add_argument("--input", required=True, help="貼り付けた出馬表・調教JSON")
    parser.add_argument("--output", default="jra_week_data_manual.json")
    parser.add_argument("--workouts-output", default="jra_manual_workouts.json")
    parser.add_argument("--observations-output", default="jra_manual_workout_observations.json")
    args = parser.parse_args()
    source, manual = load_json(args.source), load_json(args.input)
    merged, workouts = merge_source(source, manual)
    observations = normalize_workout_observations(
        manual, {int(x["horse_number"]) for x in manual.get("runners", [])}
    )
    Path(args.output).write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    Path(args.workouts_output).write_text(json.dumps(workouts, ensure_ascii=False, indent=2), encoding="utf-8")
    if observations:
        Path(args.observations_output).write_text(
            json.dumps(observations, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps({
        "status": "verified",
        "target": merged["manual_input"]["target"],
        "runner_count": merged["manual_input"]["runner_count"],
        "workout_entries": len(workouts["horses"]),
        "source_history_rows": sum(len(x.get("recent_history", [])) for r in merged.get("races", []) for x in r.get("runners", [])),
        "output": args.output,
        "workouts_output": args.workouts_output,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
