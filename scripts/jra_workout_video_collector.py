#!/usr/bin/env python3
"""Collect public JRA Racing Viewer workout-video listings and match target horses.

This records video availability only and merges repeated horse/trainer entries
across race and 2yo sections. It does not pretend that the HTML list contains
the workout clock or a visual evaluation; those require the video or an
authorized structured workout-data source.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import requests
from bs4 import BeautifulSoup

TRAINING_URL = "https://prc.jp/jraracingviewer/contents/training/"


def normalize_name(value):
    return re.sub(r"\s+", "", str(value or "")).replace("\u3000", "")


def parse_training_page(html):
    soup = BeautifulSoup(html, "html.parser", from_encoding="utf-8")
    records = []
    tables = soup.select("table.tr_list")
    if not tables:
        raise ValueError("JRA Racing Viewer markup changed or no training tables were returned.")
    for table in tables:
        race_line = table.find_parent(class_="race_line")
        section = race_line.get("id") if race_line else None
        caption = table.select_one("caption h2")
        heading = caption.get_text(" ", strip=True) if caption else ""
        for row in table.select("tbody tr"):
            name_node = row.select_one("td.name .horse")
            if not name_node:
                continue
            name = name_node.get_text(" ", strip=True)
            age_node = row.select_one("td.age")
            trainer_node = row.select_one("td.trainer")
            dates = []
            for link in row.select("td.movie a[title]"):
                title = link.get("title", "").strip()
                if title:
                    dates.append(title)
            records.append({
                "horse_name": name,
                "normalized_horse_name": normalize_name(name),
                "age_text": age_node.get_text(" ", strip=True) if age_node else None,
                "trainer": trainer_node.get_text(" ", strip=True) if trainer_node else None,
                "training_dates": dates,
                "video_available": bool(dates),
                "section": section,
                "section_heading": heading,
                "source_url": TRAINING_URL,
            })
    return records


def match_to_target(source, records):
    by_name = {}
    for record in records:
        by_name.setdefault(record["normalized_horse_name"], []).append(record)
    matches = {}
    runners = []
    for race in source.get("races", []):
        for runner in race.get("runners", []):
            key = "|".join(str(x or "") for x in (
                race.get("date"), race.get("venue"), race.get("race_number"), runner.get("horse_number")
            ))
            candidates = by_name.get(normalize_name(runner.get("horse_name")), [])
            trainer = normalize_name(runner.get("trainer"))
            if trainer:
                trainer_matches = [x for x in candidates if trainer in normalize_name(x.get("trainer"))]
                if trainer_matches:
                    candidates = trainer_matches
            groups = {}
            for record in candidates:
                group_key = normalize_name(record.get("trainer"))
                groups.setdefault(group_key, []).append(record)
            unique = []
            if len(groups) == 1 and candidates:
                group = next(iter(groups.values()))
                merged = dict(group[0])
                merged["training_dates"] = sorted(
                    {day for record in group for day in record.get("training_dates", [])},
                    key=lambda value: tuple(int(x) for x in value.split("/") if x.isdigit()),
                )
                merged["sections"] = sorted({
                    record.get("section") for record in group if record.get("section")
                })
                merged["section_headings"] = sorted({
                    record.get("section_heading") for record in group if record.get("section_heading")
                })
                merged["video_available"] = bool(merged["training_dates"])
                unique = [merged]
            item = {
                "horse_number": runner.get("horse_number"),
                "horse_name": runner.get("horse_name"),
                "video_records": unique,
                "video_available": bool(unique and unique[0]["video_available"]),
                "match_status": "matched" if len(unique) == 1 else "ambiguous" if candidates else "not_listed",
            }
            matches[key] = item
            runners.append(item)
    return {
        "schema_version": "1.0.0",
        "source": "JRA Racing Viewer public training-video listing",
        "source_url": TRAINING_URL,
        "target_date": source.get("requested_date"),
        "target_runner_count": len(runners),
        "matched_video_count": sum(x["video_available"] for x in runners),
        "ambiguous_match_count": sum(x["match_status"] == "ambiguous" for x in runners),
        "horses": matches,
        "runners": runners,
        "limitations": [
            "一覧ページから確認できるのは馬名・厩舎・調教映像の日付まで。動画内の時計・追走差・併せ相手の動きは取得していない。",
            "掲載対象は重賞・2歳馬等に限られ、全レース全馬を網羅しない。",
            "美浦・栗東の坂路・ウッドチップの調教タイムはJRA発表データ、その他のコースは競馬ブック提供とページに明記。",
            "映像未掲載を調教不良とは判定しない。別の構造化データ入力が必要。",
        ],
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", default="jra_week_data.json")
    p.add_argument("--url", default=TRAINING_URL)
    p.add_argument("--output", default="jra_workout_videos.json")
    args = p.parse_args()
    response = requests.get(args.url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
    response.raise_for_status()
    records = parse_training_page(response.content)
    source = json.loads(Path(args.source).read_text(encoding="utf-8"))
    result = match_to_target(source, records)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in (
        "target_runner_count", "matched_video_count", "ambiguous_match_count"
    )} | {"output": args.output}, ensure_ascii=False))


if __name__ == "__main__":
    main()
