#!/usr/bin/env python3
"""Collect all JRA race cards listed for a date and their runners' recent histories."""
from __future__ import annotations

import argparse
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlparse, parse_qs

from bs4 import BeautifulSoup

from jra_client import JRAClient

BASE = "https://app.jra.jp/JRADB/accessD.html"
HOME = "https://www.jra.go.jp/keiba/"


def cname_from_tag(tag) -> str | None:
    onclick = tag.get("onclick", "")
    match = re.search(
        r"doAction\(\s*['\"]/JRADB/accessD\.html['\"]\s*,\s*['\"]([^'\"]+)['\"]",
        onclick,
    )
    if match:
        return match.group(1)
    href = tag.get("href", "")
    if "accessD.html" in href and "CNAME=" in href:
        values = parse_qs(urlparse(href).query)
        value = values.get("CNAME", [None])[0]
        return unquote(value) if value else None
    return None


def date_from_cname(cname: str) -> str | None:
    tokens = re.findall(r"20\d{6}", cname)
    return tokens[-1] if tokens else None


def normalize_date(value: str | None) -> str | None:
    if not value:
        return None
    digits = re.sub(r"[^0-9]", "", value)
    if len(digits) != 8:
        raise ValueError("日付は YYYY-MM-DD または YYYYMMDD で指定してください")
    return digits


def card_url(cname: str) -> str:
    return BASE + "?CNAME=" + quote(cname, safe="/")


def parse_runners(soup: BeautifulSoup, page_url: str) -> list[dict]:
    tables = soup.find_all("table")
    if not tables:
        return []
    runners = []
    seen = set()
    # The first table contains current entrants. Each entrant is followed by
    # a separate "前４走成績" row; later tables contain unrelated history links.
    rows = tables[0].find_all("tr")
    for index, row in enumerate(rows):
        links = [
            a for a in row.find_all("a")
            if "accessU.html" in a.get("href", "")
        ]
        if not links:
            continue
        link = links[0]
        profile_url = urljoin(page_url, link.get("href", ""))
        if profile_url in seen:
            continue
        seen.add(profile_url)
        cells = row.find_all(["th", "td"])
        number_text = ""
        if len(cells) >= 3:
            number_text = cells[1].get_text(" ", strip=True)
        elif len(cells) == 2:
            number_text = cells[0].get_text(" ", strip=True)
        number_match = re.match(r"\d+", number_text)

        history = []
        history_status = "missing"
        if index + 1 < len(rows):
            history_row = rows[index + 1]
            history_text = history_row.get_text(" ", strip=True)
            if "前４走成績" in history_text or "前4走成績" in history_text:
                history_status = "parsed"
                for item in history_row.find_all("li"):
                    summary = item.get_text(" ", strip=True)
                    result_link = next(
                        (
                            a for a in item.find_all("a")
                            if "accessS.html" in a.get("href", "")
                        ),
                        None,
                    )
                    if not result_link or not re.search(r"20\d{2}年", summary):
                        continue
                    history.append({
                        "race_summary": summary,
                        "result_summary": summary,
                        "race_result_url": urljoin(page_url, result_link.get("href", "")),
                    })
                date_count = len(re.findall(r"20\d{2}年", history_text))
                if date_count > len(history):
                    history_status = "missing"

        runners.append({
            "horse_number": int(number_match.group(0)) if number_match else None,
            "horse_name": link.get_text(" ", strip=True),
            "horse_profile_url": profile_url,
            "recent_history": history,
            "history_parse_status": history_status,
        })
    return runners

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", help="JRA開催日 YYYY-MM-DD（省略時はメニュー掲載中の全開催日）")
    parser.add_argument("--history-limit", type=int, default=4)
    parser.add_argument("--venue", help="開催場名の絞り込み（例：中山）")
    parser.add_argument("--race-number", type=int, help="レース番号の絞り込み（例：9）")
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--cache-dir", default=".cache/jra")
    parser.add_argument("--output", default="jra_week_data.json")
    args = parser.parse_args()
    started = time.monotonic()
    target_date = normalize_date(args.date)

    main_client = JRAClient(delay_seconds=args.delay, cache_dir=args.cache_dir)
    # Establish the official JRA session before submitting its navigation form.
    main_client.get_soup(HOME)
    menu = main_client.post_cname("sw01dli00/80")

    all_meetings = {}
    for tag in menu.find_all(["a", "area"]):
        cname = cname_from_tag(tag)
        if cname and "drl" in cname:
            all_meetings[cname] = {
                "label": tag.get_text(" ", strip=True),
                "date": date_from_cname(cname),
            }

    errors = []
    if target_date is not None:
        meetings = {
            cname: meeting for cname, meeting in all_meetings.items()
            if meeting["date"] == target_date
        }
    else:
        today_jst = datetime.now(ZoneInfo("Asia/Tokyo")).date()
        upcoming_dates = set()
        for meeting in all_meetings.values():
            if not meeting["date"]:
                continue
            meeting_day = datetime.strptime(meeting["date"], "%Y%m%d").date()
            if today_jst <= meeting_day <= today_jst + timedelta(days=14):
                upcoming_dates.add(meeting["date"])
        meetings = {
            cname: meeting for cname, meeting in all_meetings.items()
            if meeting["date"] in upcoming_dates
        }
        if not meetings:
            errors.append({
                "kind": "meeting_discovery",
                "error": "JRA公式メニューに今後4日以内の開催がありません。出馬表公開前の可能性があります。",
                "today_jst": today_jst.isoformat(),
                "menu_dates": sorted({m["date"] for m in all_meetings.values() if m["date"]}),
            })

    if target_date is not None and not meetings:
        errors.append({
            "kind": "meeting_discovery",
            "error": "指定日に一致する開催がJRA公式出馬表メニューにありません。出馬表公開前、または開催日が異なる可能性があります。",
            "requested_date": target_date,
        "requested_venue": args.venue,
        "requested_race_number": args.race_number,
        })

    races = {}
    for meeting_cname, meeting in meetings.items():
        try:
            page = main_client.post_cname(meeting_cname)
            for tag in page.find_all(["a", "area"]):
                cname = cname_from_tag(tag)
                if not cname or "dde" not in cname:
                    continue
                actual_date = date_from_cname(cname)
                if target_date is not None and actual_date != target_date:
                    continue
                label = tag.get_text(" ", strip=True)
                if re.match(r"^\d{1,2}R\b", label):
                    races[cname] = {
                        "cname": cname,
                        "date": actual_date,
                        "venue": meeting["label"],
                        "race_label": label,
                        "race_number": int(re.match(r"^(\d{1,2})R", label).group(1)),
                        "url": card_url(cname),
                    }
                elif cname not in races:
                    races[cname] = {
                        "cname": cname,
                        "date": actual_date,
                        "venue": meeting["label"],
                        "race_label": "",
                        "race_number": None,
                        "url": card_url(cname),
                    }
        except Exception as exc:
            errors.append({
                "kind": "meeting_page",
                "cname": meeting_cname,
                "venue": meeting["label"],
                "error": str(exc),
            })

    # Meeting pages may expose non-race CNAME links alongside numbered races.
    # Keep only actual numbered race cards before fetching entrants.
    races = {k: v for k, v in races.items() if v.get("race_number") is not None}
    if args.venue:
        races = {k: v for k, v in races.items() if args.venue in v.get("venue", "")}
    if args.race_number is not None:
        races = {k: v for k, v in races.items() if v.get("race_number") == args.race_number}

    race_rows = []
    profile_jobs = {}
    for race in races.values():
        try:
            page = main_client.post_cname(race["cname"])
            runners = parse_runners(page, race["url"])
            if not runners:
                raise RuntimeError("出馬表の出走馬リンクを抽出できませんでした")
            for runner in runners:
                if runner.get("history_parse_status") != "parsed":
                    profile_jobs.setdefault(
                        runner["horse_profile_url"], runner["horse_name"]
                    )
            title = ""
            for heading in page.find_all(["h1", "h2", "h3"]):
                text = heading.get_text(" ", strip=True)
                if text and text != "出馬表":
                    title = text
                    break
            race_rows.append({
                **race,
                "race_title": title,
                "runner_count": len(runners),
                "runners": runners,
            })
        except Exception as exc:
            errors.append({
                "kind": "race_card",
                "cname": race["cname"],
                "race_label": race["race_label"],
                "error": str(exc),
            })

    thread_state = threading.local()
    profile_clients = []
    profile_clients_lock = threading.Lock()

    def get_profile_client() -> JRAClient:
        if not hasattr(thread_state, "client"):
            thread_state.client = JRAClient(
                delay_seconds=args.delay,
                timeout=20,
                cache_dir=args.cache_dir,
            )
            with profile_clients_lock:
                profile_clients.append(thread_state.client)
        return thread_state.client

    def fetch_profile(item):
        profile_url, horse_name = item
        try:
            profile = get_profile_client().horse_history(
                profile_url, limit=max(args.history_limit, 100)
            )
            profile["history"] = [
                item for item in profile.get("history", [])
                if item.get("race_result_url")
            ][:args.history_limit]
            return profile_url, profile, None
        except Exception as exc:
            return profile_url, {"horse_name": horse_name, "history": []}, str(exc)

    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 4))) as pool:
        profile_rows = list(pool.map(fetch_profile, profile_jobs.items()))

    profiles = {}
    for profile_url, profile, error in profile_rows:
        profiles[profile_url] = profile
        if error:
            errors.append({
                "kind": "horse_profile",
                "url": profile_url,
                "error": error,
            })

    flat_runners = []
    for race in race_rows:
        for runner in race["runners"]:
            if runner.get("history_parse_status") != "parsed":
                runner["recent_history"] = profiles.get(
                    runner["horse_profile_url"], {}
                ).get("history", [])
            runner.pop("history_parse_status", None)
            runner["race_date"] = race["date"]
            runner["race_number"] = race["race_number"]
            runner["race_label"] = race["race_label"]
            runner["venue"] = race["venue"]
            flat_runners.append(runner)

    cache_hits = main_client.cache_hits + sum(c.cache_hits for c in profile_clients)
    network_requests = main_client.network_requests + sum(
        c.network_requests for c in profile_clients
    )
    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official website",
        "requested_date": target_date,
        "status": "complete" if not errors else "partial",
        "meeting_count": len(meetings),
        "race_count": len(race_rows),
        "runner_entries": len(flat_runners),
        "unique_target_horse_profiles": len({r["horse_profile_url"] for r in flat_runners}),
        "fallback_profile_fetches": len(profile_jobs),
        "history_rows": sum(len(r.get("recent_history", [])) for r in flat_runners),
        "cache_hits": cache_hits,
        "network_requests": network_requests,
        "elapsed_seconds": round(time.monotonic() - started, 2),
        "errors": errors,
        "races": race_rows,
        "race": {
            "url": race_rows[0]["url"] if race_rows else BASE,
            "runners": flat_runners,
            "races": [
                {k: v for k, v in r.items() if k != "runners"}
                for r in race_rows
            ],
        },
    }
    Path(args.output).write_text(
        json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if not race_rows:
        raise SystemExit(
            "ERROR: 取得レース数が0件です。開催日またはJRA公式メニューを確認してください。"
        )
    print(json.dumps({
        k: output[k] for k in [
            "status", "requested_date", "meeting_count", "race_count",
            "runner_entries", "unique_target_horse_profiles", "fallback_profile_fetches", "history_rows",
            "cache_hits", "network_requests", "elapsed_seconds",
        ]
    } | {"errors": len(errors), "output": args.output},
        ensure_ascii=False, indent=2
    ))


if __name__ == "__main__":
    main()
