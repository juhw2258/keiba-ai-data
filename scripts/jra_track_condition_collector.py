#!/usr/bin/env python3
"""Collect JRA official daily track-condition measurements for active venues."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.jra.go.jp/keiba/baba/index.html"
KNOWN_VENUE_URLS = {
    "中山": "https://www.jra.go.jp/keiba/baba/index.html",
    "阪神": "https://www.jra.go.jp/keiba/baba/index2.html",
    "中京": "https://www.jra.go.jp/keiba/baba/index3.html",
}


def numeric(text):
    if not text:
        return None
    m = re.search(r"\d+(?:\.\d+)?", str(text).replace(",", ""))
    return float(m.group(0)) if m else None


def parse_venue_page(html, url, venue):
    soup = BeautifulSoup(html, "html.parser")
    condition = soup.select_one("#condition")
    if not condition:
        return None
    title = condition.select_one("h2")
    title_text = title.get_text(" ", strip=True) if title else ""
    date_match = re.search(r"(20\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日", title_text)
    meeting_date = (
        f"{int(date_match.group(1)):04d}-{int(date_match.group(2)):02d}-{int(date_match.group(3)):02d}"
        if date_match else None
    )
    baba = soup.select_one("#baba")
    course = baba.get("data-current-course") if baba else None
    cushion_node = (
        soup.select_one("#cushion_num strong")
        or soup.select_one("#cushion_data .content strong")
        or soup.select_one(".cushion_data strong")
        or soup.select_one("#cushion_num")
    )
    cushion = numeric(cushion_node.get_text(" ", strip=True) if cushion_node else None)
    turf_line = soup.select_one("#turf_line")
    dirt_line = soup.select_one("#dirt_line")

    def moisture(row):
        if not row:
            return {"goal": None, "fourth_corner": None}
        return {
            "goal": numeric(row.select_one("td.gm").get_text(" ", strip=True) if row.select_one("td.gm") else None),
            "fourth_corner": numeric(row.select_one("td.c4").get_text(" ", strip=True) if row.select_one("td.c4") else None),
        }

    course_node = soup.select_one(".course .content")
    turf_node = soup.select_one(".turf_condition .content")
    cushion_time = soup.select_one("#cushion_list option[selected]") or soup.select_one("#cushion_data select option[selected]")
    moisture_time = soup.select_one("#moist_list option[selected]") or soup.select_one("#moist_data select option[selected]")
    weather = None
    for row in soup.select("table tr"):
        cells = row.find_all(["th", "td"])
        if cells and cells[0].get_text(" ", strip=True) == "天候":
            weather = cells[-1].get_text(" ", strip=True)
            break
    text = condition.get_text(" ", strip=True)
    declared_turf = re.search(r"芝[:：]?\s*(良|稍重|重|不良)", text)
    declared_dirt = re.search(r"ダート[:：]?\s*(良|稍重|重|不良)", text)
    return {
        "venue": venue,
        "meeting_title": title_text,
        "meeting_date": meeting_date,
        "course_usage_code": course,
        "course_usage_text": course_node.get_text(" ", strip=True) if course_node else None,
        "turf_condition": turf_node.get_text(" ", strip=True) if turf_node else None,
        "cushion_value": cushion,
        "cushion_measurement_time": cushion_time.get_text(" ", strip=True) if cushion_time else None,
        "moisture": {"turf": moisture(turf_line), "dirt": moisture(dirt_line)},
        "moisture_measurement_time": moisture_time.get_text(" ", strip=True) if moisture_time else None,
        "declared_going": {
            "turf": declared_turf.group(1) if declared_turf else None,
            "dirt": declared_dirt.group(1) if declared_dirt else None,
        },
        "weather": weather,
        "source_url": url,
        "status": "matched_date" if meeting_date else "date_not_parsed",
    }


def discover_venues(html, base_url=BASE_URL):
    soup = BeautifulSoup(html, "html.parser")
    venues = {}
    for link in soup.select("a[href*='/keiba/baba/index']"):
        label = link.get_text(" ", strip=True)
        if not label.endswith("競馬場"):
            continue
        venue = label.replace("競馬場", "").strip()
        url = urljoin(base_url, link.get("href", ""))
        venues[venue] = url
    return venues


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", default="jra_week_data.json")
    p.add_argument("--output", default="jra_track_conditions.json")
    args = p.parse_args()
    source = json.loads(Path(args.source).read_text(encoding="utf-8"))
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})
    home = session.get(BASE_URL, timeout=25)
    home.raise_for_status()
    venue_urls = discover_venues(home.content)
    target_venues = sorted({r.get("venue") for r in source.get("races", []) if r.get("venue")})
    records = {}
    for venue in target_venues:
        url = venue_urls.get(venue) or KNOWN_VENUE_URLS.get(venue)
        if not url:
            continue
        response = session.get(url, timeout=25)
        response.raise_for_status()
        record = parse_venue_page(response.content, url, venue)
        if record:
            records[venue] = record
    target_date = str(source.get("requested_date") or "")
    target_date = f"{target_date[:4]}-{target_date[4:6]}-{target_date[6:8]}" if len(target_date) == 8 else target_date
    for record in records.values():
        record["matches_target_date"] = record.get("meeting_date") == target_date
    result = {
        "schema_version": "1.0.0",
        "source": "JRA official daily track-condition pages",
        "target_date": target_date,
        "venues": records,
        "matched_venues": sum(x.get("matches_target_date") for x in records.values()),
        "requested_venues": target_venues,
        "discovered_venues": sorted(venue_urls),
        "limitations": [
            "JRA公式の含水率・クッション値・使用コース・芝の状態を記録する。",
            "ページに明記されない芝・ダートの馬場状態や走行レーンの有利不利は推測しない。",
            "内外の伸び・前後のバイアスは当日レース結果やユーザー確認の別根拠が必要。",
        ],
    }
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"target_date": target_date, "venues": len(records),
                      "matched_venues": result["matched_venues"], "output": args.output},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
