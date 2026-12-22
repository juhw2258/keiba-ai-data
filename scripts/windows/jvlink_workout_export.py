#!/usr/bin/env python
"""Windows/JRA-VAN DataLab bridge for JRA training records (HC/SLOP and WC/WOOD).

Requires an installed and authorized JRA-VAN DataLab + JV-Link COM component.
Run on Windows with a Python architecture supported by the installed JV-Link.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

VENUE_CODES = {
    "札幌": "01", "函館": "02", "福島": "03", "新潟": "04", "東京": "05",
    "中山": "06", "中京": "07", "京都": "08", "阪神": "09", "小倉": "10",
}
CENTER_NAMES = {"0": "美浦", "1": "栗東"}
WOOD_COURSES = {"0": "A", "1": "B", "2": "C", "3": "D", "4": "E"}


def field(raw: bytes, position: int, length: int) -> bytes:
    """Extract a 1-based fixed-width JV-Data field."""
    return raw[position - 1: position - 1 + length]


def text_field(raw: bytes, position: int, length: int) -> str:
    return field(raw, position, length).decode("cp932", errors="ignore").strip()


def number_field(raw: bytes, position: int, length: int, scale=1.0):
    value = text_field(raw, position, length)
    if not value.isdigit():
        return None
    n = int(value)
    if n == 0 or n == (10 ** length - 1):
        return None
    return n / scale


def parse_se_record(raw: bytes):
    if raw[:2] != b"SE" or len(raw) < 76:
        return None
    year = text_field(raw, 12, 4)
    month_day = text_field(raw, 16, 4)
    venue_code = text_field(raw, 20, 2)
    race_number = text_field(raw, 26, 2)
    horse_number = text_field(raw, 29, 2)
    horse_id = text_field(raw, 31, 10)
    horse_name = text_field(raw, 41, 36)
    if not (year.isdigit() and month_day.isdigit() and horse_id and horse_name):
        return None
    return {
        "date": year + month_day,
        "venue_code": venue_code,
        "race_number": int(race_number) if race_number.isdigit() else None,
        "horse_number": int(horse_number) if horse_number.isdigit() else None,
        "horse_id": horse_id,
        "horse_name": horse_name,
    }


def parse_hc_record(raw: bytes):
    if raw[:2] != b"HC" or len(raw) < 60 or raw[2:3] != b"1":
        return None
    return {
        "horse_id": text_field(raw, 25, 10),
        "date": text_field(raw, 13, 8),
        "time": text_field(raw, 21, 4),
        "training_type": "HC",
        "center": CENTER_NAMES.get(text_field(raw, 12, 1), "不明"),
        "course": "坂路",
        "total_4f_seconds": number_field(raw, 35, 4, 10),
        "total_3f_seconds": number_field(raw, 42, 4, 10),
        "total_2f_seconds": number_field(raw, 49, 4, 10),
        "last_1f_seconds": number_field(raw, 56, 3, 10),
        "raw_record_length": len(raw),
    }


def parse_wc_record(raw: bytes):
    if raw[:2] != b"WC" or len(raw) < 105 or raw[2:3] != b"1":
        return None
    course_code = text_field(raw, 35, 1)
    direction_code = text_field(raw, 36, 1)
    return {
        "horse_id": text_field(raw, 25, 10),
        "date": text_field(raw, 13, 8),
        "time": text_field(raw, 21, 4),
        "training_type": "WC",
        "center": CENTER_NAMES.get(text_field(raw, 12, 1), "不明"),
        "course": "ウッド" + WOOD_COURSES.get(course_code, "?"),
        "direction": {"0": "右", "1": "左"}.get(direction_code, "不明"),
        "total_4f_seconds": number_field(raw, 80, 4, 10),
        "total_3f_seconds": number_field(raw, 87, 4, 10),
        "total_2f_seconds": number_field(raw, 94, 4, 10),
        "last_1f_seconds": number_field(raw, 101, 3, 10),
        "raw_record_length": len(raw),
    }


def normalize_name(value):
    return re.sub(r"\s+", "", str(value or "")).replace("\u3000", "")


def read_jv_records(jv, data_spec, from_time, option, wait_seconds=180):
    opened = jv.JVOpen(data_spec, from_time, option, 0, 0, "")
    open_code = int(opened[0] if isinstance(opened, tuple) else opened)
    if open_code < 0:
        raise RuntimeError(f"JVOpen({data_spec}) failed: {open_code}")
    empty_wait = 0
    try:
        while True:
            result = jv.JVGets("", 150000, "")
            if not isinstance(result, tuple) or len(result) < 2:
                raise RuntimeError(f"Unexpected JVGets response for {data_spec}: {result!r}")
            code = int(result[0])
            if code > 0:
                data = result[1]
                raw = data.tobytes() if hasattr(data, "tobytes") else (
                    data if isinstance(data, bytes) else str(data).encode("cp932", errors="ignore")
                )
                yield raw
                empty_wait = 0
            elif code == -1:
                break
            elif code == -3:
                empty_wait += 1
                if empty_wait * 0.25 > wait_seconds:
                    raise TimeoutError(f"Timed out waiting for {data_spec} records")
                time.sleep(0.25)
            elif code == 0:
                break
            else:
                raise RuntimeError(f"JVGets({data_spec}) failed: {code}")
    finally:
        jv.JVClose()


def collect_with_jvlink(source, target_date, output):
    if sys.platform != "win32":
        raise RuntimeError("JRA-VAN JV-Link is a Windows COM component; run this exporter on Windows.")
    try:
        import pythoncom
        import win32com.client
    except ImportError as exc:
        raise RuntimeError("Install pywin32 in the Windows environment before running this exporter.") from exc

    target = datetime.strptime(target_date, "%Y%m%d").date()
    start = target - timedelta(days=28)
    pythoncom.CoInitialize()
    jv = win32com.client.Dispatch("JVDTLab.JVLink")
    init_code = jv.JVInit("OakesAIClassic")
    if int(init_code) < 0:
        raise RuntimeError(f"JVInit failed: {init_code}")
    try:
        # RACE option 2 is the current-week race/entry data; SE records provide
        # the exact JRA horse registration number and horse name for each runner.
        se_map = {}
        for raw in read_jv_records(jv, "RACE", target.strftime("%Y%m%d") + "000000", 2):
            entry = parse_se_record(raw)
            if not entry or entry["date"] != target_date:
                continue
            key = (entry["date"], entry["venue_code"], entry["race_number"], entry["horse_number"])
            se_map[key] = entry

        target_ids = {}
        target_horses = {}
        for race in source.get("races", []):
            if str(race.get("date", target_date)) not in (target_date, target.strftime("%Y-%m-%d")):
                continue
            venue_code = VENUE_CODES.get(race.get("venue"))
            if not venue_code:
                continue
            for runner in race.get("runners", []):
                key = (target_date, venue_code, int(race.get("race_number")), int(runner.get("horse_number")))
                entry = se_map.get(key)
                if not entry or normalize_name(entry["horse_name"]) != normalize_name(runner.get("horse_name")):
                    continue
                horse_number = str(runner.get("horse_number"))
                horse_name = runner.get("horse_name")
                target_ids[entry["horse_id"]] = horse_name
                target_horses[horse_name] = {
                    "horse_name": horse_name,
                    "horse_number": runner.get("horse_number"),
                    "horse_id": entry["horse_id"],
                    "workouts": [],
                }

        if not target_ids:
            raise RuntimeError("No target runners matched JRA-VAN SE records. Check the target date and JV-Link RACE option 2 data.")

        all_records = []
        from_time = start.strftime("%Y%m%d") + "000000"
        for data_spec, parser in (("SLOP", parse_hc_record), ("WOOD", parse_wc_record)):
            for raw in read_jv_records(jv, data_spec, from_time, 1):
                record = parser(raw)
                if not record or not record.get("horse_id"):
                    continue
                if not (start.strftime("%Y%m%d") <= record["date"] <= target_date):
                    continue
                all_records.append(record)

        target_records = [x for x in all_records if x["horse_id"] in target_ids]
        cohort_keys = {
            (x["date"], x["training_type"], x["center"], x["course"], x.get("direction"))
            for x in target_records
        }
        cohort_records = [
            x for x in all_records
            if (x["date"], x["training_type"], x["center"], x["course"], x.get("direction")) in cohort_keys
        ]
        for record in target_records:
            horse_name = target_ids[record["horse_id"]]
            target_horses[horse_name]["workouts"].append(record)
        for horse in target_horses.values():
            horse["workouts"].sort(key=lambda x: (x["date"], x.get("time") or ""), reverse=True)

        result = {
            "schema_version": "1.0.0",
            "format": "jvlink_raw",
            "source": "JRA-VAN DataLab JV-Link SLOP/WOOD",
            "target_date": target_date,
            "lookback_days": 28,
            "horses": target_horses,
            "cohort_records": cohort_records,
            "matched_target_horses": len(target_horses),
            "cohort_record_count": len(cohort_records),
            "limitations": [
                "JV-Link HC/ WC records provide course, center, date and lap times; chase gap and workout partner level are not fields in these records.",
                "Missing chase/partner evidence remains missing. Add video-derived annotations to the same workout record when legitimately observed.",
                "The exporter requires a valid JRA-VAN DataLab subscription and installed JV-Link on Windows.",
            ],
        }
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"matched_target_horses": len(target_horses),
                          "target_workouts": len(target_records),
                          "cohort_records": len(cohort_records),
                          "output": output}, ensure_ascii=False))
        return result
    finally:
        try:
            jv.JVClose()
        except Exception:
            pass
        pythoncom.CoUninitialize()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", default="jra_week_data.json")
    p.add_argument("--target-date", default="")
    p.add_argument("--output", default="data/jra_workout_observations.json")
    args = p.parse_args()
    source = json.loads(Path(args.source).read_text(encoding="utf-8"))
    target_date = args.target_date or str(source.get("requested_date") or "")
    if len(target_date) != 8 or not target_date.isdigit():
        raise ValueError("target date must be YYYYMMDD")
    collect_with_jvlink(source, target_date, args.output)


if __name__ == "__main__":
    main()
