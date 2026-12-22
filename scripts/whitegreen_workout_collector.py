#!/usr/bin/env python3
"""Add White&Green's explicitly pre-race workout table as a low-confidence fallback.

Only the table's three pre-race flags and final S/A/B/C grade are read. The
site's post-race narrative is intentionally ignored because it may be rewritten
after the target race. Existing clock data and existing provider grades always
take priority.
"""
from __future__ import annotations

import argparse
import json
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from bs4 import BeautifulSoup

VENUE_SLUGS = {
    "札幌": "sapporo", "函館": "hakodate", "福島": "fukushima",
    "新潟": "niigata", "東京": "tokyo", "中山": "nakayama",
    "中京": "chukyo", "京都": "kyoto", "阪神": "hanshin", "小倉": "kokura",
}
GRADE_VALUES = {"S", "A", "B", "C"}


def normalize_name(value: str | None) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).replace(" ", "").replace("　", "").strip()


def date_digits(value: str | None) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return digits[:8] if len(digits) >= 8 else ""


def page_url(race: dict) -> str | None:
    venue = str(race.get("venue") or "")
    slug = VENUE_SLUGS.get(venue)
    day = date_digits(race.get("date") or race.get("race_date"))
    try:
        number = int(race.get("race_number"))
    except (TypeError, ValueError):
        return None
    if not slug or len(day) != 8 or not 1 <= number <= 12:
        return None
    return f"https://white-green.jp/race/{day}-{slug}-{number:02d}/"


def parse_page(html: bytes | str, race: dict, url: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    header = soup.select_one("header.hero")
    if header is None:
        return []
    title = header.find("h1")
    subtitle = header.select_one("p.sub")
    title_text = title.get_text(" ", strip=True) if title else ""
    subtitle_text = subtitle.get_text(" ", strip=True) if subtitle else ""
    expected_venue = str(race.get("venue") or "")
    expected_date = date_digits(race.get("date") or race.get("race_date"))
    page_date_match = re.search(r"(20\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日", subtitle_text)
    if not page_date_match:
        return []
    page_date = (
        f"{int(page_date_match.group(1)):04d}"
        f"{int(page_date_match.group(2)):02d}"
        f"{int(page_date_match.group(3)):02d}"
    )
    if expected_date and page_date != expected_date:
        return []
    if expected_venue and expected_venue not in title_text:
        return []
    if not re.search(rf"{int(race.get('race_number'))}\s*R", title_text):
        return []
    # The publisher states that these three flags and grades were announced at
    # the time. Ignore every post-race narrative section below the table.
    page_text = soup.get_text(" ", strip=True)
    if "○×と判定は当時発表したもの" not in page_text:
        return []
    table = soup.select_one("table.all")
    if table is None:
        return []
    body = table.find("tbody") or table
    records = []
    for tr in body.find_all("tr"):
        cells = tr.find_all("td", recursive=False)
        if len(cells) < 6:
            continue
        try:
            horse_number = int(cells[0].get_text(" ", strip=True))
        except ValueError:
            continue
        horse_name = cells[1].get_text(" ", strip=True)
        flags = [cells[i].get_text(" ", strip=True) for i in (2, 3, 4)]
        grade = cells[5].get_text(" ", strip=True).upper()
        if not horse_name or any(flag not in {"○", "×"} for flag in flags):
            continue
        if grade not in GRADE_VALUES:
            grade = None
        records.append({
            "horse_number": horse_number,
            "horse_name": horse_name,
            "normalized_horse_name": normalize_name(horse_name),
            "provider_rating": grade,
            "provider_flags": {
                "volume": flags[0], "one_week_before": flags[1], "final": flags[2],
                "positive_count": sum(flag == "○" for flag in flags),
            },
            "provider_name": "White&Green（TARGET frontier JV由来の公開追い切り判定）",
            "provider_comment": (
                f"本数{flags[0]}・1週前{flags[1]}・最終{flags[2]}。"
                f"最終判定{grade or 'なし'}。判定は馬自身の過去との比較で、馬同士の能力順位ではない。"
            ),
            "source_url": url,
            "source_pre_race_table": True,
            "target_date": page_date,
        })
    return records


def collect(source: dict, existing: dict, delay: float = 0.5, workers: int = 4,
            cache_dir: str = ".cache/whitegreen") -> dict:
    races = source.get("races") or []
    jobs = [(race, page_url(race)) for race in races]
    jobs = [(race, url) for race, url in jobs if url]
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    session_headers = {
        "User-Agent": "Mozilla/5.0 (compatible; keiba-ranking-research/1.0)",
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
    }

    def fetch(item):
        race, url = item
        cache_file = cache / (re.sub(r"[^A-Za-z0-9]", "_", url) + ".html")
        if cache_file.exists():
            raw = cache_file.read_bytes()
            status = "cache"
        else:
            response = requests.get(url, headers=session_headers, timeout=25)
            if response.status_code == 404:
                return race, url, [], "not_published", 404
            response.raise_for_status()
            raw = response.content
            cache_file.write_bytes(raw)
            status = "fetched"
            if delay:
                time.sleep(delay)
        return race, url, parse_page(raw, race, url), status, 200

    fetched = []
    errors = []
    with ThreadPoolExecutor(max_workers=max(1, min(int(workers), 4))) as pool:
        futures = [pool.submit(fetch, item) for item in jobs]
        for future in as_completed(futures):
            try:
                race, url, records, source_status, http_status = future.result()
                fetched.extend(records)
                errors.append({
                    "venue": race.get("venue"), "race_number": race.get("race_number"),
                    "url": url, "status": "parsed" if records else source_status,
                    "http_status": http_status, "record_count": len(records),
                })
            except Exception as exc:
                errors.append({"status": "fetch_error", "error": str(exc)})

    horses = existing.get("horses", {}) or {}
    target_by_norm = {}
    for race in races:
        for runner in race.get("runners", []) or []:
            name = runner.get("horse_name")
            if name:
                target_by_norm[normalize_name(name)] = name

    applied = 0
    secondary = 0
    unmatched = 0
    for record in fetched:
        target_name = target_by_norm.get(record["normalized_horse_name"])
        if not target_name:
            unmatched += 1
            continue
        horse = horses.setdefault(target_name, {
            "horse_name": target_name, "workouts": [],
        })
        evidence = {
            "provider_name": record["provider_name"],
            "provider_rating": record["provider_rating"],
            "provider_flags": record["provider_flags"],
            "provider_comment": record["provider_comment"],
            "source_url": record["source_url"],
            "source_pre_race_table": True,
            "target_date": record["target_date"],
        }
        if record["provider_rating"] and not horse.get("provider_rating") and not horse.get("workouts"):
            horse["provider_rating"] = record["provider_rating"]
            horse["provider_comment"] = record["provider_comment"]
            horse["provider_name"] = record["provider_name"]
            horse["provider_source_url"] = record["source_url"]
            horse["provider_flags"] = record["provider_flags"]
            horse["provider_pre_race_only"] = True
            applied += 1
        else:
            horse.setdefault("secondary_provider_evidence", []).append(evidence)
            secondary += 1

    return {
        **existing,
        "horses": horses,
        "whitegreen_source": "white-green.jp; TARGET frontier JV-derived pre-race flags and within-horse readiness grade",
        "whitegreen_page_count": len(jobs),
        "whitegreen_parsed_page_count": sum(x["status"] == "parsed" for x in errors),
        "whitegreen_record_count": len(fetched),
        "whitegreen_fallback_grades_applied": applied,
        "whitegreen_secondary_records": secondary,
        "whitegreen_unmatched_records": unmatched,
        "whitegreen_page_audit": errors,
        "whitegreen_limitations": [
            "取り込むのは当時発表された全頭表の本数・1週前・最終の○×と最終S/A/B/C判定だけ。レース後に書き直された文章・着順・回顧は使用しない。",
            "S/A/B/C判定は馬自身の過去との比較であり、馬同士の能力順位ではない。時計がなく他の提供評価もない場合だけ低信頼度の補助評価として使う。",
        ],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default="jra_week_data.json")
    parser.add_argument("--input", default="jra_workout_observations.json")
    parser.add_argument("--output", default="jra_workout_observations_fallback.json")
    parser.add_argument("--delay", type=float, default=0.5)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--cache-dir", default=".cache/whitegreen")
    args = parser.parse_args()
    source = json.loads(Path(args.source).read_text(encoding="utf-8"))
    existing = json.loads(Path(args.input).read_text(encoding="utf-8"))
    output = collect(source, existing, args.delay, args.workers, args.cache_dir)
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "pages": output["whitegreen_page_count"],
        "parsed_pages": output["whitegreen_parsed_page_count"],
        "records": output["whitegreen_record_count"],
        "fallback_grades_applied": output["whitegreen_fallback_grades_applied"],
        "secondary_records": output["whitegreen_secondary_records"],
        "unmatched": output["whitegreen_unmatched_records"],
        "output": args.output,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
