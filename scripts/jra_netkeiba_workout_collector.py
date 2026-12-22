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
BASE_URL = "https://race.netkeiba.com/race/oikiri.html?race_id={race_id}&type={view_type}"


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
    match = re.search(r"(?:20)?(\d{2})/(\d{1,2})/(\d{1,2})", str(value or ""))
    if not match:
        return None
    year = int(target_date[:4]) if target_date and len(str(target_date)) >= 4 else 2000 + int(match.group(1))
    if year % 100 != int(match.group(1)):
        year = (year // 100) * 100 + int(match.group(1))
    return f"{year:04d}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"


def parse_workout_page(html, race, source_url):
    soup = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
    table = soup.select_one("table.OikiriTable.Stable_Time")
    if table is None:
        return []
    records = []
    for row in table.select("tr.HorseList"):
        name_node = row.select_one(".Horse_Info .Horse_Name a") or row.select_one(".Horse_Info .bamei")
        name = name_node.get_text(" ", strip=True) if name_node else ""
        date_node = row.select_one("td.Training_Day")
        time_node = row.select_one(".TrainingTimeData")
        if not name or date_node is None or time_node is None:
            continue
        date_value = parse_training_date(date_node.get_text(" ", strip=True), str(race.get("date", "")))
        time_cells = time_node.select(".TrainingTimeDataList li") or time_node.select("li")
        if not date_value or len(time_cells) < 5:
            continue
        values = [parse_time_cell(cell) for cell in time_cells[:5]]
        total_distance = 6 if values[0] is not None else 4
        total_time = values[0] if values[0] is not None else values[1]
        if total_time is None:
            continue

        cells = row.select("td")
        date_index = next((i for i, cell in enumerate(cells) if "Training_Day" in (cell.get("class") or [])), None)
        course_raw = cells[date_index + 1].get_text(" ", strip=True) if date_index is not None and len(cells) > date_index + 1 else ""
        going = cells[date_index + 2].get_text(" ", strip=True) if date_index is not None and len(cells) > date_index + 2 else None
        jockey = cells[date_index + 3].get_text(" ", strip=True) if date_index is not None and len(cells) > date_index + 3 else None
        normalized_course = unicodedata.normalize("NFKC", course_raw).upper()
        center = "栗東" if "栗" in course_raw else "美浦" if "美" in course_raw else None
        course = (
            "坂路" if "坂" in course_raw else
            "ウッド" if "W" in normalized_course or "CW" in normalized_course else
            "ポリ" if "ポリ" in course_raw else
            "芝" if "芝" in course_raw else
            "ダート" if "ダート" in course_raw else "その他"
        )
        if total_distance == 6:
            split = re.findall(r"\((\d+(?:\.\d+)?)\)", time_cells[3].get_text(" ", strip=True))
            last_2f = float(split[0]) if split else None
        else:
            last_2f = values[3]

        comment = row.select_one(".Comment_Cell")
        comment_text = comment.get_text(" ", strip=True) if comment else ""
        partners = comment.select("a") if comment else []
        partner = partners[0] if partners else None
        partner_names = [x.get_text(" ", strip=True) for x in partners if x.get_text(" ", strip=True)]
        normalized_comment = unicodedata.normalize("NFKC", comment_text)
        tenths = re.search(r"(\d+)秒(\d)", normalized_comment)
        seconds = re.search(r"(\d+(?:\.\d+)?)秒", normalized_comment)
        partner_difference = (
            float(f"{int(tenths.group(1))}.{tenths.group(2)}") if tenths else
            float(seconds.group(1)) if seconds else None
        )
        partner_result = (
            "先着" if "先着" in comment_text else
            "同入" if "併入" in comment_text or "同入" in comment_text else
            "遅れ" if "遅れ" in comment_text else None
        )
        rank_cell = next((cell for cell in cells if any(
            re.fullmatch(r"Rank_[ABCD]", class_name) for class_name in (cell.get("class") or [])
        )), None)
        provider_rating = None
        if rank_cell:
            rank_match = re.search(r"\b([ABCD])\b", rank_cell.get_text(" ", strip=True))
            provider_rating = rank_match.group(1) if rank_match else None
        critic = row.select_one(".Training_Critic")
        workload = row.select_one(".TrainingLoad")
        number = row.select_one(".Umaban")
        frame = row.select_one("td[class*='Waku']")
        records.append({
            "horse_name": name,
            "normalized_horse_name": normalize_name(name),
            "horse_number": number.get_text(" ", strip=True) if number else None,
            "gate_number": frame.get_text(" ", strip=True) if frame else None,
            "race_date": race.get("date"),
            "race_venue": race.get("venue"),
            "race_number": race.get("race_number"),
            "date": date_value,
            "training_type": "final",
            "center": center,
            "course": course,
            "course_raw": course_raw,
            "direction": None,
            "going": going,
            "jockey": jockey,
            "total_distance_f": total_distance,
            "total_time_seconds": total_time,
            "cumulative_times": values,
            "last_2f_seconds": last_2f,
            "last_1f_seconds": values[4],
            "workload": workload.get_text(" ", strip=True) if workload else None,
            "provider_comment": critic.get_text(" ", strip=True) if critic else None,
            "provider_rating": provider_rating,
            "partner_name": partner.get_text(" ", strip=True) if partner else None,
            "partner_names": partner_names,
            "partner_comment": comment_text or None,
            "partner_result": partner_result,
            "partner_time_difference_seconds": partner_difference,
            "source_url": source_url,
        })
    return records

def parse_provider_grade_page(html, race, source_url):
    """Read the publicly rendered provider A-D assessment without inventing clock values."""
    soup = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
    table = soup.select_one("table.OikiriTable.Stable_Time")
    if table is None:
        return []
    race_date = str(race.get("date") or "")
    assessment_date = f"{race_date[:4]}-{race_date[4:6]}-{race_date[6:8]}" if len(race_date) == 8 else None
    records = []
    for row in table.select("tr.HorseList"):
        name_node = row.select_one(".Horse_Info .Horse_Name a") or row.select_one(".Horse_Info .bamei")
        number = row.select_one(".Umaban")
        critic = row.select_one(".Training_Critic")
        rank_cell = next((cell for cell in row.select("td") if any(
            class_name.startswith("Rank_") for class_name in (cell.get("class") or [])
        )), None)
        if not name_node or not rank_cell:
            continue
        grade_match = re.search(r"\b([ABCD])\b", rank_cell.get_text(" ", strip=True))
        if not grade_match:
            continue
        name = name_node.get_text(" ", strip=True)
        frame = row.select_one("td[class*='Waku']")
        records.append({
            "horse_name": name,
            "normalized_horse_name": normalize_name(name),
            "horse_number": number.get_text(" ", strip=True) if number else None,
            "gate_number": frame.get_text(" ", strip=True) if frame else None,
            "race_date": race_date,
            "race_venue": race.get("venue"),
            "race_number": race.get("race_number"),
            "date": assessment_date,
            "training_type": "provider_grade",
            "provider_rating": grade_match.group(1),
            "provider_comment": critic.get_text(" ", strip=True) if critic else None,
            "provider_name": "デイリースポーツ提供（netkeiba公開調教評価）",
            "source_url": source_url,
        })
    return records


def collect(source, delay=0.25, workers=4, timeout=20):
    races = source.get("races", [])
    jobs = []
    for race in races:
        race_id = race_id_from_cname(race.get("cname"), race.get("venue"))
        if race_id:
            for view_type in ("2", "3"):
                jobs.append((race, BASE_URL.format(race_id=race_id, view_type=view_type), view_type))
    session_headers = {
        "User-Agent": "Mozilla/5.0 (compatible; race-data-research/1.0)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
        "Referer": "https://race.netkeiba.com/",
    }

    request_lock = threading.Lock()
    last_request_at = [0.0]

    def fetch(item):
        race, url, view_type = item
        with request_lock:
            wait = delay - (time.monotonic() - last_request_at[0])
            if wait > 0:
                time.sleep(wait)
            last_request_at[0] = time.monotonic()
        response = requests.get(url, headers=session_headers, timeout=timeout)
        response.raise_for_status()
        # Pass bytes to BeautifulSoup so its UTF-8 meta declaration is honored.
        records = (parse_workout_page(response.content, race, url) if view_type == "2"
                   else parse_provider_grade_page(response.content, race, url))
        return records, {"venue": race.get("venue"), "race_number": race.get("race_number"),
                         "view_type": view_type, "race_id": url.split("race_id=", 1)[-1].split("&", 1)[0],
                         "http_status": response.status_code, "public_rows": len(records), "url": url}

    results = []
    errors = []
    with ThreadPoolExecutor(max_workers=max(1, min(int(workers), 4))) as pool:
        futures = [pool.submit(fetch, item) for item in jobs]
        for future, (race, url, view_type) in zip(futures, jobs):
            try:
                rows, audit = future.result()
                results.extend(rows)
                audit["status"] = "parsed" if rows else "no_public_rows"
                errors.append(audit)
            except Exception as exc:
                errors.append({"venue": race.get("venue"), "race_number": race.get("race_number"),
                               "view_type": view_type, "url": url, "status": "fetch_error", "error": str(exc)})
    target_horses = {}
    for race in races:
        for horse in race.get("runners", []):
            name = horse.get("horse_name")
            target_horses.setdefault(normalize_name(name), {
                "horse_name": name, "horse_number": horse.get("horse_number"),
                "trainer": horse.get("trainer"), "workouts": [],
            })
    clock_records = [x for x in results if x.get("total_time_seconds") is not None]
    grade_records = [x for x in results if x.get("training_type") == "provider_grade"]
    matched_clock_rows = 0
    matched_grade_rows = 0
    for record in results:
        horse = target_horses.get(record["normalized_horse_name"])
        if not horse:
            continue
        if record.get("training_type") == "provider_grade":
            horse["provider_rating"] = record.get("provider_rating")
            horse["provider_comment"] = record.get("provider_comment")
            horse["provider_name"] = record.get("provider_name")
            horse["provider_source_url"] = record.get("source_url")
            matched_grade_rows += 1
        else:
            horse["workouts"].append(record)
            if record.get("provider_rating") and not horse.get("provider_rating"):
                horse["provider_rating"] = record.get("provider_rating")
                horse["provider_comment"] = record.get("provider_comment")
                horse["provider_name"] = "デイリースポーツ提供（netkeiba公開調教評価）"
                horse["provider_source_url"] = record.get("source_url")
            matched_clock_rows += 1
    grade_horse_count = sum(bool(x.get("provider_rating")) for x in target_horses.values())
    clock_horse_count = sum(bool(x["workouts"]) for x in target_horses.values())
    output = {
        "schema_version": "1.1.0",
        "format": "netkeiba_public",
        "source": "netkeiba race-specific final-workout clocks and public provider A-D grades; publicly rendered rows only",
        "target_date": source.get("requested_date"),
        "target_race_count": len(races),
        "requested_page_count": len(jobs),
        "parsed_page_count": sum(x.get("status") == "parsed" for x in errors),
        "target_runner_count": len(target_horses),
        "public_workout_row_count": len(clock_records),
        "public_clock_record_count": len(clock_records),
        "public_grade_record_count": len(grade_records),
        "matched_clock_horse_count": clock_horse_count,
        "matched_grade_horse_count": grade_horse_count,
        "matched_target_horse_count": sum(bool(x["workouts"] or x.get("provider_rating")) for x in target_horses.values()),
        "matched_workout_row_count": matched_clock_rows + matched_grade_rows,
        "horses": {v["horse_name"]: v for v in target_horses.values()},
        "cohort_records": clock_records,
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
        "target_race_count", "target_runner_count", "requested_page_count", "parsed_page_count",
        "public_workout_row_count", "public_clock_record_count", "public_grade_record_count",
        "matched_clock_horse_count", "matched_grade_horse_count", "matched_target_horse_count",
        "matched_workout_row_count"
    )} | {"output": args.output}, ensure_ascii=False))


if __name__ == "__main__":
    main()
