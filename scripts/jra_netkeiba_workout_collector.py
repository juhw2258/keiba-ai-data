#!/usr/bin/env python3
"""Collect only publicly rendered final-workout rows from race-specific netkeiba pages.

The collector does not log in, bypass subscription gates, or infer missing rows.
Only the rows actually rendered in the public page are retained.
"""
from __future__ import annotations

import argparse
import json
import re
import time
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from bs4 import BeautifulSoup

TRACK_CODES = {
    "札幌": "01", "函館": "02", "福島": "03", "新潟": "04", "東京": "05",
    "中山": "06", "中京": "07", "京都": "08", "阪神": "09", "小倉": "10",
}
BASE_URL = "https://race.sp.netkeiba.com/?pid=oikiri&race_id={race_id}"


def normalize_name(value):
    value = unicodedata.normalize("NFKC", str(value or ""))
    value = re.sub(r"[\s\u3000]+", "", value)
    return value.replace("(外)", "").replace("（外）", "")


def race_id_from_cname(cname, venue):
    match = re.search(
        r"10(?P<track>\d{2})(?P<year>20\d{2})(?P<meeting>\d{2})(?P<day>\d{2})(?P<race>\d{2})",
        str(cname or ""),
    )
    if not match:
        return None
    expected_track = TRACK_CODES.get(venue)
    if not expected_track or match.group("track") != expected_track:
        return None
    return "".join(match.group(key) for key in ("year", "track", "meeting", "day", "race"))


def parse_time_cell(cell):
    text = cell.get_text(" ", strip=True)
    values = re.findall(r"\d+(?:\.\d+)?", text)
    return float(values[0]) if values else None


def parse_training_date(value, target_date):
    match = re.search(r"(\d{2})/(\d{1,2})/(\d{1,2})", str(value or ""))
    if not match:
        return None
    year = int(target_date[:4]) if target_date and len(str(target_date)) >= 4 else 2000 + int(match.group(1))
    if year % 100 != int(match.group(1)):
        year = (year // 100) * 100 + int(match.group(1))
    return f"{year:04d}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"


def parse_workout_page(html, race, source_url):
    soup = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
    records = []
    for table in soup.select("table.Stable_Time.oikiri"):
        current = None
        def finish_current():
            if current and current.get("horse_name") and current.get("date") and current.get("total_time_seconds") is not None:
                records.append(current.copy())

        for row in table.select("tbody tr"):
            if "HorseList" in (row.get("class") or []):
                finish_current()
                node = row.select_one(".Horse_Info .bamei")
                name = node.get_text(" ", strip=True) if node else ""
                current = {
                    "horse_name": name,
                    "normalized_horse_name": normalize_name(name),
                    "race_date": race.get("date"),
                    "race_venue": race.get("venue"),
                    "race_number": race.get("race_number"),
                    "training_type": "final",
                    "direction": None,
                    "source_url": source_url,
                }
                continue
            if current is None:
                continue
            place = row.select_one(".Training_Day")
            if place:
                raw = place.get_text(" ", strip=True)
                current["date"] = parse_training_date(raw, str(race.get("date", "")))
                current["training_place_raw"] = raw
                current["center"] = "栗東" if "栗" in raw else "美浦" if "美" in raw else None
                current["course"] = (
                    "坂路" if "坂" in raw else
                    "ウッド" if "W" in unicodedata.normalize("NFKC", raw).upper() else
                    "ポリ" if "ポリ" in raw else
                    "芝" if "芝" in raw else
                    "ダート" if "ダート" in raw else "その他"
                )
                current["going"] = next((x for x in ("不良", "重", "稍", "良") if x in raw), None)
                rating = row.select_one(".Training_Critic")
                if rating:
                    classes = " ".join(rating.get("class", [])) + " " + " ".join(
                        x for child in rating.select("*") for x in child.get("class", [])
                    )
                    grade = re.search(r"Rank_([ABCD])", classes)
                    current["provider_comment"] = rating.get_text(" ", strip=True)
                    current["provider_rating"] = grade.group(1) if grade else None
                continue
            time_row = row.select_one("td.TrainingTimeData") or (
                row if "TrainingTimeData" in (row.get("class") or []) else None
            )
            if time_row:
                cells = time_row.select("td")
                if len(cells) >= 5:
                    values = [parse_time_cell(cell) for cell in cells[:5]]
                    current["cumulative_times"] = values
                    current["total_distance_f"] = 6 if values[0] is not None else 4
                    current["total_time_seconds"] = values[0] if values[0] is not None else values[1]
                    current["last_1f_seconds"] = values[4]
                    if current["total_distance_f"] == 6:
                        split = re.findall(r"\((\d+(?:\.\d+)?)\)", cells[3].get_text(" ", strip=True))
                        current["last_2f_seconds"] = float(split[0]) if split else None
                    else:
                        current["last_2f_seconds"] = values[3]
                    current["workload"] = cells[5].get_text(" ", strip=True) if len(cells) > 5 else None
                continue
            comment = row.select_one("td.Comment_Cell")
            if comment:
                current["partner_comment"] = comment.get_text(" ", strip=True)
                partner = comment.select_one("a")
                current["partner_name"] = partner.get_text(" ", strip=True) if partner else None
                text = current["partner_comment"]
                current["partner_result"] = (
                    "先着" if "先着" in text else
                    "同入" if "併入" in text or "同入" in text else
                    "遅れ" if "遅れ" in text else None
                )
                normalized_comment = unicodedata.normalize("NFKC", text)
                tenths = re.search(r"(\d+)秒(\d)", normalized_comment)
                seconds = re.search(r"(\d+(?:\.\d+)?)秒", normalized_comment)
                current["partner_time_difference_seconds"] = (
                    float(f"{int(tenths.group(1))}.{tenths.group(2)}") if tenths else
                    float(seconds.group(1)) if seconds else None
                )
                if current.get("horse_name") and current.get("date") and current.get("total_time_seconds") is not None:
                    records.append(current)
                current = None
        finish_current()
    return records


def collect(source, delay=0.25, workers=4, timeout=20):
    races = source.get("races", [])
    jobs = []
    for race in races:
        race_id = race_id_from_cname(race.get("cname"), race.get("venue"))
        if race_id:
            jobs.append((race, BASE_URL.format(race_id=race_id)))
    session_headers = {
        "User-Agent": "Mozilla/5.0 (compatible; race-data-research/1.0)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
        "Referer": "https://race.sp.netkeiba.com/",
    }

    request_lock = threading.Lock()
    last_request_at = [0.0]

    def fetch(item):
        race, url = item
        with request_lock:
            wait = delay - (time.monotonic() - last_request_at[0])
            if wait > 0:
                time.sleep(wait)
            last_request_at[0] = time.monotonic()
        response = requests.get(url, headers=session_headers, timeout=timeout)
        response.raise_for_status()
        # Pass bytes to BeautifulSoup so its UTF-8 meta declaration is honored.
        records = parse_workout_page(response.content, race, url)
        return records, {"venue": race.get("venue"), "race_number": race.get("race_number"),
                         "race_id": url.rsplit("=", 1)[-1], "http_status": response.status_code,
                         "public_rows": len(records), "url": url}

    results = []
    errors = []
    with ThreadPoolExecutor(max_workers=max(1, min(int(workers), 4))) as pool:
        futures = [pool.submit(fetch, item) for item in jobs]
        for future, (race, url) in zip(futures, jobs):
            try:
                rows, audit = future.result()
                results.extend(rows)
                audit["status"] = "parsed" if rows else "no_public_rows"
                errors.append(audit)
            except Exception as exc:
                errors.append({"venue": race.get("venue"), "race_number": race.get("race_number"),
                               "url": url, "status": "fetch_error", "error": str(exc)})
    target_horses = {}
    for race in races:
        for horse in race.get("runners", []):
            name = horse.get("horse_name")
            target_horses.setdefault(normalize_name(name), {
                "horse_name": name, "horse_number": horse.get("horse_number"),
                "trainer": horse.get("trainer"), "workouts": [],
            })
    matched = 0
    for record in results:
        horse = target_horses.get(record["normalized_horse_name"])
        if horse:
            horse["workouts"].append(record)
            matched += 1
    output = {
        "schema_version": "1.0.0",
        "format": "netkeiba_public",
        "source": "netkeiba race-specific final-workout pages; publicly rendered rows only",
        "target_date": source.get("requested_date"),
        "target_race_count": len(races),
        "requested_page_count": len(jobs),
        "parsed_page_count": sum(x.get("status") == "parsed" for x in errors),
        "public_workout_row_count": len(results),
        "matched_target_horse_count": sum(bool(x["workouts"]) for x in target_horses.values()),
        "matched_workout_row_count": matched,
        "horses": {v["horse_name"]: v for v in target_horses.values()},
        "cohort_records": results,
        "page_audit": errors,
        "limitations": [
            "ログイン・有料会員制限の回避は行わず、公開ページに表示された行だけを取得。",
            "公開ページで非表示の馬は未取得のまま。未掲載を調教不良とは判定しない。",
            "時計は同日・同センター・同コース・同馬場状態の取得対象内順位で正規化。母数5頭未満は採点しない。",
            "併せ相手名・先着/同入/遅れは記録するが、相手能力が確認できない場合は相手レベル点に変換しない。",
            "提供元のA〜D評価・短評は原文で保持し、独自の数値に置き換えない。",
        ],
    }
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default="jra_week_data.json")
    parser.add_argument("--output", default="jra_workout_observations.json")
    parser.add_argument("--delay", type=float, default=0.25)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=20)
    args = parser.parse_args()
    source = json.loads(Path(args.source).read_text(encoding="utf-8"))
    output = collect(source, args.delay, args.workers, args.timeout)
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: output[k] for k in (
        "target_race_count", "requested_page_count", "parsed_page_count",
        "public_workout_row_count", "matched_target_horse_count", "matched_workout_row_count"
    )} | {"output": args.output}, ensure_ascii=False))


if __name__ == "__main__":
    main()
