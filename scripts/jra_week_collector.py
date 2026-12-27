#!/usr/bin/env python3
"""Collect JRA race cards and recent histories using current official race-card markup."""
from __future__ import annotations

# Current race CNAMEs must be discovered from official JRA links, not synthesized.

import argparse
import json
import re
import unicodedata
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlparse, parse_qs

from bs4 import BeautifulSoup

from jra_client import JRAClient, jra_action_url, parse_final_3f

BASE = "https://sp.jra.jp/JRADB/accessD.html"
HOME = "https://www.jra.go.jp/"
CALENDAR_BASE = "https://www.jra.go.jp/keiba/calendar{year}/{year}/{month}/{date}.html"
TRACK_CODES = {"札幌":"01","函館":"02","福島":"03","新潟":"04","東京":"05","中山":"06","中京":"07","京都":"08","阪神":"09","小倉":"10"}


def cname_from_tag(tag) -> str | None:
    href = tag.get("href", "")
    onclick = tag.get("onclick", "")
    for source in (href, onclick):
        match = re.search(
            r"doAction\(\s*['\"][^'\"]*accessD\.html['\"]\s*,\s*['\"]([^'\"]+)['\"]",
            source,
        )
        if match:
            return unquote(match.group(1))
    if "accessD.html" in href and "CNAME=" in href:
        values = parse_qs(urlparse(href).query)
        value = values.get("CNAME", [None])[0]
        return unquote(value) if value else None
    return None


def date_from_cname(cname: str) -> str | None:
    tokens = re.findall(r"20\d{6}", cname)
    return tokens[-1] if tokens else None


def meeting_from_cname(cname: str) -> dict | None:
    """Decode a server-issued JRA date/venue selector CNAME."""
    if not cname or not cname.startswith(("sw01drl", "pw01drl")):
        return None
    date_key = date_from_cname(cname)
    match = re.search(
        r"(?:sw|pw)01drl(?:00|10|01)(\d{2})20\d{2}(\d{2})(\d{2})20\d{6}",
        cname,
    )
    if not date_key or not match:
        return None
    track_code, meeting_no, day_no = match.groups()
    venue = next((name for name, code in TRACK_CODES.items() if code == track_code), None)
    if not venue:
        return None
    return {
        "label": venue, "date": date_key, "track_code": track_code,
        "meeting_no": int(meeting_no), "day_no": int(day_no),
    }


def race_meta_from_cname(cname: str) -> dict | None:
    """Decode an official JRA race-card CNAME without inventing its suffix."""
    if not cname or not cname.startswith(("sw01dde", "sw01ddd", "pw01dde", "pw01ddd")):
        return None
    date_key = date_from_cname(cname)
    race_number = race_number_from_cname(cname)
    match = re.search(
        r"(?:sw|pw)01dd[de](?:00|10|01)(\d{2})20\d{2}(\d{2})(\d{2})",
        cname,
    )
    if not date_key or race_number is None or not match:
        return None
    track_code, meeting_no, day_no = match.groups()
    venue = next((name for name, code in TRACK_CODES.items() if code == track_code), None)
    if not venue:
        return None
    return {
        "date": date_key, "venue": venue, "track_code": track_code,
        "meeting_no": int(meeting_no), "day_no": int(day_no),
        "race_number": race_number,
    }


def race_seed_meetings_from_schedule(schedule: dict, target_date: str | None = None,
                                     venue_filter: str | None = None) -> dict:
    """Choose one real JRA race-card CNAME per date/venue from official JSON."""
    grouped = {}
    for meeting_info in schedule.get("kaisai_info", []) or []:
        for race in meeting_info.get("race", []) or []:
            cname = race.get("para_sp")
            meta = race_meta_from_cname(cname) if cname else None
            if not meta:
                continue
            if target_date and meta["date"] != target_date:
                continue
            if venue_filter and venue_filter not in meta["venue"]:
                continue
            key = (meta["date"], meta["venue"])
            current = grouped.get(key)
            if current is None or meta["race_number"] < current["race_number"]:
                grouped[key] = {**meta, "cname": cname}
    return {
        item["cname"]: {
            "label": item["venue"], "date": item["date"],
            "track_code": item["track_code"], "meeting_no": item["meeting_no"],
            "day_no": item["day_no"],
        }
        for item in grouped.values()
    }


def race_cards_from_schedule(
    schedule: dict,
    target_date: str | None = None,
    venue_filter: str | None = None,
    race_number: int | None = None,
) -> dict[str, dict]:
    """Extract every exact server-issued JRA race-card CNAME from official schedule JSON."""
    cards = {}
    for meeting_info in schedule.get("kaisai_info", []) or []:
        for race in meeting_info.get("race", []) or []:
            cname = race.get("para_sp")
            meta = race_meta_from_cname(cname) if cname else None
            if not meta:
                continue
            if target_date and meta["date"] != target_date:
                continue
            if venue_filter and venue_filter not in meta["venue"]:
                continue
            if race_number is not None and meta["race_number"] != race_number:
                continue
            cards[cname] = {
                "cname": cname,
                "date": meta["date"],
                "venue": meta["venue"],
                "race_label": f"{meta['race_number']}R",
                "race_number": meta["race_number"],
                "url": card_url(cname),
                "schedule_source": "JRA_official_accessJ_para_sp",
            }
    return cards


def race_number_from_cname(cname: str) -> int | None:
    # JRA's per-race selector cards use dde; ddd is the separate detailed-card view.
    if not cname.startswith(("sw01dde", "sw01ddd", "pw01dde", "pw01ddd")):
        return None
    # CNAMEs encode the race number between meeting code and target race date.
    match = re.search(r"20\d{6}(\d{2})20\d{6}", cname)
    return int(match.group(1)) if match else None


def normalize_date(value: str | None) -> str | None:
    if not value:
        return None
    digits = re.sub(r"[^0-9]", "", value)
    if len(digits) != 8:
        raise ValueError("日付は YYYY-MM-DD または YYYYMMDD で指定してください")
    return digits


def card_url(cname: str) -> str:
    return BASE + "?CNAME=" + quote(cname, safe="/")


def parse_race_conditions(soup) -> dict:
    text = soup.get_text(" ", strip=True)
    course = re.search(
        r"コース\s*[:：]?\s*([\d,]+)\s*(?:m|メートル)\s*[（(]?\s*(芝|ダート)"
        r"(?:\s*[・ ]\s*(左|右))?(?:\s*(内|外))?",
        text,
    )
    turf_going = re.search(r"芝[:：]\s*(良|稍重|重|不良)", text)
    dirt_going = re.search(r"ダート[:：]\s*(良|稍重|重|不良)", text)
    weather = re.search(r"天候[:：]\s*(晴|曇|小雨|雨|雪)", text)
    return {
        "distance_m": int(course.group(1).replace(",", "")) if course else None,
        "surface": course.group(2) if course else None,
        "direction": course.group(3) if course else None,
        "course_variant": course.group(4) if course else None,
        "going": (
            turf_going.group(1) if course and course.group(2) == "芝" and turf_going
            else dirt_going.group(1) if course and course.group(2) == "ダート" and dirt_going
            else None
        ),
        "weather": weather.group(1) if weather else None,
    }


def is_non_start_history(item: dict) -> bool:
    """Identify official entries that did not become an actual start."""
    text = " ".join(str(item.get(key) or "") for key in ("race_summary", "result_summary"))
    text = unicodedata.normalize("NFKC", text)
    result = unicodedata.normalize(
        "NFKC", str(item.get("result_summary") or "")
    ).strip()
    # JRA's horse-history table abbreviates exclusion as the single character
    # "除" (not always the full word "除外").
    return bool(
        re.match(r"^(?:発走除外|除外?|出走取消|取消|取)", result)
        or re.search(r"発走除外|除外|取消", text)
    )


def actual_start_history(history: list[dict]) -> list[dict]:
    """Remove verified non-start entries while preserving all actual starts."""
    return [item for item in (history or []) if not is_non_start_history(item)]


def is_jra_official_result_history(item: dict) -> bool:
    """Only central JRA race-result links enter the ability-history window.

    JRA horse profiles can also list NAR/local starts and transfer notices.
    Those rows are deliberately excluded rather than occupying one of the
    latest-four JRA slots.
    """
    url = str(item.get("race_result_url") or "").strip()
    if not url:
        return False
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname in {"app.jra.jp", "www.jra.go.jp", "sp.jra.jp"}
        and parsed.path.endswith("/JRADB/accessS.html")
        and "CNAME=" in parsed.query
    )


def history_rows_before_target(history: list[dict], target_date: str) -> list[dict]:
    """Keep date-verified official history rows strictly before target, newest first."""
    target = normalize_date(target_date)
    if not target:
        return []
    dated_rows = []
    for item in history or []:
        match = re.search(
            r"(20\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日",
            str(item.get("race_summary") or ""),
        )
        if not match:
            continue
        row_date = (
            f"{match.group(1)}{int(match.group(2)):02d}{int(match.group(3)):02d}"
        )
        if row_date < target:
            dated_rows.append((row_date, item))
    dated_rows.sort(key=lambda pair: pair[0], reverse=True)
    unique_rows = []
    seen = set()
    for row_date, item in dated_rows:
        result_url = str(item.get("race_result_url") or "").strip()
        identity = (
            ("url", result_url) if result_url
            else ("summary", row_date, re.sub(r"\s+", " ", str(item.get("race_summary") or "")).strip())
        )
        if identity in seen:
            continue
        seen.add(identity)
        unique_rows.append(item)
    return unique_rows

def parse_runners(soup: BeautifulSoup, page_url: str) -> list[dict]:
    tables = soup.find_all("table")
    # JRA has served both table-based and div/list-based race-card layouts.
    # Prefer the table with the most official horse-profile links; if the
    # responsive layout has no table, recover each profile link's nearest row
    # or list item rather than silently returning an empty field.
    def profile_url_for(link):
        return jra_action_url(link, page_url, "accessU.html")

    profile_links = [a for a in soup.find_all("a") if profile_url_for(a)]
    table = max(
        tables,
        key=lambda t: sum(1 for a in t.find_all("a") if profile_url_for(a)),
        default=None,
    )
    if table is not None and any(profile_url_for(a) for a in table.find_all("a")):
        rows = table.find_all("tr")
    else:
        rows = []
        seen_rows = set()
        for profile_link in profile_links:
            row = profile_link.find_parent(["tr", "li"])
            if row is None:
                row = profile_link.parent
            if row is not None and id(row) not in seen_rows:
                rows.append(row)
                seen_rows.add(id(row))
    if not rows:
        return []
    runners = []
    seen = set()
    last_gate_number = None
    for index, row in enumerate(rows):
        links = [
            a for a in row.find_all("a")
            if profile_url_for(a)
        ]
        if not links:
            continue
        link = links[0]
        profile_url = profile_url_for(link)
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

        gate_cell = row.select_one("td.wban")
        if gate_cell:
            gate_match = re.search(r"\d+", gate_cell.get_text(" ", strip=True))
            if gate_match:
                last_gate_number = int(gate_match.group(0))
        uma_cell = row.select_one("td.uma")
        odds_node = row.select_one(".tanOz")
        odds_text = odds_node.get_text(" ", strip=True) if odds_node else ""
        odds_match = re.search(r"(?<!\d)(\d+(?:\.\d+)?)", odds_text)
        popularity_match = re.search(r"(\d+)番人気", odds_text)
        body_node = row.select_one(".batai")
        body_text = body_node.get_text(" ", strip=True) if body_node else ""
        body_match = re.search(r"(\d{3})kg\s*\(([+-]?\d+)\)", body_text)
        body_weight = int(body_match.group(1)) if body_match else None
        body_weight_change = int(body_match.group(2)) if body_match else None
        age_text = uma_cell.get_text(" ", strip=True) if uma_cell else ""
        age_match = re.search(r"([牡牝セ])\s*(\d+)", age_text)
        links_in_row = row.find_all("a")
        jockey = links_in_row[1].get_text(" ", strip=True) if len(links_in_row) > 1 else None
        trainer = links_in_row[2].get_text(" ", strip=True) if len(links_in_row) > 2 else None
        carried_match = re.search(r"\((\d{2}\.\d)\)", age_text)
        carried_weight = float(carried_match.group(1)) if carried_match else None

        history = []
        history_status = "missing"
        history_section_present = False
        if index + 1 < len(rows):
            history_row = rows[index + 1]
            history_text = history_row.get_text(" ", strip=True)
            if "前４走成績" in history_text or "前4走成績" in history_text:
                history_section_present = True
                history_status = "parsed"
                for item in history_row.find_all("li"):
                    summary = item.get_text(" ", strip=True)
                    result_url = next(
                        (url for link in item.find_all("a")
                         if (url := jra_action_url(link, page_url, "accessS.html"))),
                        None,
                    )
                    if not re.search(r"20\d{2}年", summary):
                        continue
                    history.append({
                        "race_summary": summary,
                        "result_summary": summary,
                        "race_result_url": result_url,
                    })
                date_count = len(re.findall(r"20\d{2}年", history_text))
                if date_count > len(history):
                    history_status = "missing"

        runners.append({
            "horse_number": int(number_match.group(0)) if number_match else None,
            "gate_number": last_gate_number,
            "horse_name": link.get_text(" ", strip=True),
            "sex": age_match.group(1) if age_match else None,
            "age": int(age_match.group(2)) if age_match else None,
            "win_odds": float(odds_match.group(1)) if odds_match else None,
            "popularity": int(popularity_match.group(1)) if popularity_match else None,
            "horse_weight": body_weight,
            "horse_weight_change": body_weight_change,
            "jockey": jockey,
            "carried_weight": carried_weight,
            "trainer": trainer,
            "horse_profile_url": profile_url,
            "recent_history": history,
            "history_parse_status": history_status,
            "history_section_present": history_section_present,
            "history_card_count": len(history),
        })
    return runners


def race_meta_from_result_cname(cname: str) -> dict | None:
    """Decode the date/venue/race number from an exact JRA-issued result CNAME."""
    if not cname or not cname.startswith(("sw01sde", "pw01sde")):
        return None
    date_key = date_from_cname(cname)
    race_match = re.search(r"20\d{6}(\d{2})20\d{6}", cname)
    match = re.search(
        r"(?:sw|pw)01sde(?:00|10|01)(\d{2})20\d{2}(\d{2})(\d{2})",
        cname,
    )
    if not date_key or not race_match or not match:
        return None
    track_code, meeting_no, day_no = match.groups()
    venue = next((name for name, code in TRACK_CODES.items() if code == track_code), None)
    if not venue:
        return None
    return {
        "date": date_key, "venue": venue, "track_code": track_code,
        "meeting_no": int(meeting_no), "day_no": int(day_no),
        "race_number": int(race_match.group(1)),
    }


def result_meeting_meta_from_cname(cname: str) -> dict | None:
    """Decode an exact JRA-issued past-results meeting selector CNAME."""
    if not cname or not cname.startswith(("sw01srl", "pw01srl")):
        return None
    date_key = date_from_cname(cname)
    match = re.search(
        r"(?:sw|pw)01srl(?:00|10|01)(\d{2})20\d{2}(\d{2})(\d{2})20\d{6}",
        cname,
    )
    if not date_key or not match:
        return None
    track_code, meeting_no, day_no = match.groups()
    venue = next((name for name, code in TRACK_CODES.items() if code == track_code), None)
    if not venue:
        return None
    return {
        "date": date_key, "venue": venue, "track_code": track_code,
        "meeting_no": int(meeting_no), "day_no": int(day_no),
    }


def official_result_matches_target(result: dict, race: dict, allow_identity_only: bool = False) -> bool:
    """Accept a JRA result only when its official CNAME or page identifies the exact target."""
    target_date = normalize_date(str(race.get("date") or ""))
    if not target_date:
        return False
    number = int(race.get("race_number") or 0)
    parsed_url = urlparse(str(result.get("url") or ""))
    result_cname = parse_qs(parsed_url.query).get("CNAME", [None])[0]
    result_meta = race_meta_from_result_cname(result_cname or "")
    if result_meta:
        if (
            parsed_url.scheme != "https"
            or parsed_url.hostname not in {"www.jra.go.jp", "sp.jra.jp"}
            or parsed_url.path != "/JRADB/accessS.html"
            or result_meta.get("date") != target_date
            or result_meta.get("venue") != str(race.get("venue") or "")
            or result_meta.get("race_number") != number
        ):
            return False
        return bool(result.get("runners"))

    text = " ".join(
        str(result.get(key) or "")
        for key in ("race_summary", "race_name", "title")
    )
    year, month, day = int(target_date[:4]), int(target_date[4:6]), int(target_date[6:8])
    if not re.search(rf"{year}年\s*{month}月\s*{day}日", text):
        return False
    if str(race.get("venue") or "") not in text:
        return False
    observed_number = result.get("race_number")
    if observed_number is None:
        match = re.search(rf"(?<![0-9]){number}\s*(?:R|レース)(?![0-9])", text)
        observed_number = number if match else None
    if number < 1 or (observed_number != number and not allow_identity_only):
        return False
    return bool(result.get("runners"))


def result_urls_from_race_cname(cname: str) -> list[str]:
    """Never synthesize a result CNAME; JRA must supply the actual result link."""
    return []


def result_url_from_race_cname(cname: str) -> str | None:
    urls = result_urls_from_race_cname(cname)
    return urls[0] if urls else None


def result_url_from_ended_card(soup: BeautifulSoup, page_url: str) -> str | None:
    """Resolve JRA result links whether exposed as href or doAction onclick."""
    for link in soup.find_all("a"):
        label = link.get_text(" ", strip=True)
        href = str(link.get("href") or "")
        onclick = str(link.get("onclick") or "")
        combined = href + " " + onclick
        if "accessS.html" not in combined:
            continue
        if label and not any(token in label for token in ("結果", "こちら")):
            continue
        match = re.search(
            r"doAction\(\s*['\"]([^'\"]*accessS\.html)['\"]\s*,\s*['\"]([^'\"]+)['\"]",
            combined,
        )
        if match:
            from urllib.parse import quote
            endpoint, cname = match.groups()
            cname = unquote(cname)
            paired_card_cname = cname.replace("01sde", "01dde", 1)
            if cname.startswith(("sw01sde", "pw01sde")) and race_meta_from_cname(paired_card_cname):
                return urljoin(page_url, endpoint) + "?CNAME=" + quote(cname, safe="/")
        if "accessS.html" in href:
            query_cname = parse_qs(urlparse(href).query).get("CNAME", [None])[0]
            paired_card_cname = unquote(query_cname or "").replace("01sde", "01dde", 1)
            if query_cname and query_cname.startswith(("sw01sde", "pw01sde")) and race_meta_from_cname(paired_card_cname):
                return urljoin(page_url, href)
    return None


def runners_from_official_result_identity(result: dict) -> list[dict]:
    """Recover target-field identities from JRA results after the entry card closes.

    Result-only fields (finish, time, margins, corner order and final 3F) are
    deliberately discarded so they cannot leak into a pre-race ability score.
    """
    runners = []
    seen = set()
    for row in result.get("runners", []) or []:
        name = str(row.get("horse_name") or "").strip()
        number_match = re.search(r"\d+", str(row.get("horse_number") or ""))
        profile_url = str(row.get("horse_profile_url") or "").strip()
        if not name or not number_match or not profile_url:
            continue
        number = int(number_match.group(0))
        if number in seen:
            continue
        seen.add(number)
        frame_match = re.search(r"\d+", str(row.get("frame") or ""))
        runners.append({
            "horse_number": number,
            "horse_name": name,
            "gate_number": int(frame_match.group(0)) if frame_match else None,
            "horse_profile_url": profile_url,
            "recent_history": [],
            "history_parse_status": "missing",
            "history_section_present": False,
            "history_card_count": 0,
            "entry_identity_source": "JRA_official_result_field_only",
        })
    return sorted(runners, key=lambda item: item["horse_number"])


def entry_field_coverage(runners: list[dict]) -> dict:
    """Report verified JRA entry-field coverage without filling missing values."""
    fields = {
        "gate_number": lambda h: h.get("gate_number") is not None,
        "carried_weight": lambda h: h.get("carried_weight") is not None,
        "jockey": lambda h: bool(h.get("jockey")),
        "horse_weight": lambda h: h.get("horse_weight") is not None,
        "horse_weight_change": lambda h: h.get("horse_weight_change") is not None,
        "win_odds": lambda h: h.get("win_odds") is not None,
    }
    total = len(runners)
    return {
        key: {
            "count": sum(bool(check(h)) for h in runners),
            "total": total,
            "coverage": round(sum(bool(check(h)) for h in runners) / total, 3) if total else 0.0,
        }
        for key, check in fields.items()
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", help="JRA開催日 YYYY-MM-DD（省略時はメニュー掲載中の全開催日）")
    parser.add_argument("--history-limit", type=int, default=4)
    parser.add_argument("--venue", help="開催場名の絞り込み（例：中山）")
    parser.add_argument("--race-number", type=int, help="レース番号の絞り込み（例：9）")
    parser.add_argument("--cname", help="JRA公式出馬表の正確なレースCNAME（任意。指定時は開催メニューを迂回）")
    parser.add_argument("--official-result-url", help="JRA公式結果URL（過去開催の出走馬識別専用。日付・場・Rを照合）")
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--cache-dir", default=".cache/jra")
    parser.add_argument("--output", default="jra_week_data.json")
    args = parser.parse_args()
    started = time.monotonic()
    target_date = normalize_date(args.date)

    main_client = JRAClient(delay_seconds=args.delay, cache_dir=args.cache_dir)
    errors = []

    def calendar_race_cards(day):
        """Find exact JRA race-result CNAMEs through the official past-results archive."""
        target_key = day.strftime("%Y%m%d")
        cards = {}

        # First accept any exact race/result links published directly on the
        # official date calendar. No CNAME is generated locally.
        calendar_url = CALENDAR_BASE.format(
            year=day.year, month=f"{day.month:02d}", date=f"{day.month:02d}{day.day:02d}"
        )
        calendar_soup = main_client.get_soup(calendar_url)
        for tag in calendar_soup.find_all(True):
            result_url = jra_action_url(
                tag, "https://sp.jra.jp/JRADB/accessS.html", "accessS.html"
            )
            if not result_url:
                continue
            cname = parse_qs(urlparse(result_url).query).get("CNAME", [None])[0]
            meta = race_meta_from_result_cname(cname or "")
            if not meta or meta["date"] != target_key:
                continue
            if args.venue and meta["venue"] != args.venue:
                continue
            if args.race_number is not None and meta["race_number"] != args.race_number:
                continue
            cards[cname] = {
                "cname": cname, "date": meta["date"], "venue": meta["venue"],
                "race_label": f"{meta['race_number']}R", "race_number": meta["race_number"],
                "url": result_url, "direct_result_url": result_url,
                "schedule_source": "JRA_official_date_calendar_result_link",
            }

        # JRA's historical calendar is a text-only timetable. The official
        # result archive exposes exact date/meeting selector CNAMEs, which then
        # expose exact per-race result CNAMEs. Both are server-issued links.
        if not cards:
            archive_cname = "pw01skl00999999/B3"
            archive = main_client.post_cname(archive_cname, endpoint="accessS.html")
            meeting_links = {}
            for tag in archive.find_all(True):
                result_url = jra_action_url(
                    tag, "https://sp.jra.jp/JRADB/accessS.html", "accessS.html"
                )
                if not result_url:
                    continue
                meeting_cname = parse_qs(urlparse(result_url).query).get("CNAME", [None])[0]
                meeting_meta = result_meeting_meta_from_cname(meeting_cname or "")
                if not meeting_meta or meeting_meta["date"] != target_key:
                    continue
                if args.venue and meeting_meta["venue"] != args.venue:
                    continue
                meeting_links[meeting_cname] = (result_url, meeting_meta)

            archive_debug = {
                "archive_title": archive.title.get_text(" ", strip=True) if archive.title else None,
                "meeting_links_found": len(meeting_links),
                "meeting_cnames": list(meeting_links)[:12],
                "target_date": target_key,
                "venue_filter": args.venue,
            }
            for meeting_cname, (meeting_url, meeting_meta) in meeting_links.items():
                result_page = main_client.post_cname(
                    meeting_cname, endpoint="accessS.html"
                )
                result_candidates = []
                for tag in result_page.find_all(True):
                    candidate_url = jra_action_url(
                        tag, "https://sp.jra.jp/JRADB/accessS.html", "accessS.html"
                    )
                    if candidate_url:
                        candidate_cname = parse_qs(urlparse(candidate_url).query).get("CNAME", [None])[0]
                        result_candidates.append({
                            "cname": candidate_cname,
                            "meta": race_meta_from_result_cname(candidate_cname or ""),
                            "text": tag.get_text(" ", strip=True)[:60],
                        })
                archive_debug.setdefault("meeting_pages", []).append({
                    "cname": meeting_cname,
                    "title": result_page.title.get_text(" ", strip=True) if result_page.title else None,
                    "result_candidates": result_candidates[:20],
                })
                for tag in result_page.find_all(True):
                    result_url = jra_action_url(
                        tag, "https://sp.jra.jp/JRADB/accessS.html", "accessS.html"
                    )
                    if not result_url:
                        continue
                    result_cname = parse_qs(urlparse(result_url).query).get("CNAME", [None])[0]
                    race_meta = race_meta_from_result_cname(result_cname or "")
                    if not race_meta or race_meta["date"] != target_key:
                        continue
                    if race_meta["venue"] != meeting_meta["venue"]:
                        continue
                    if args.race_number is not None and race_meta["race_number"] != args.race_number:
                        continue
                    cards[result_cname] = {
                        "cname": result_cname, "date": race_meta["date"],
                        "venue": race_meta["venue"],
                        "race_label": f"{race_meta['race_number']}R",
                        "race_number": race_meta["race_number"],
                        "url": result_url, "direct_result_url": result_url,
                        "schedule_source": "JRA_official_past_result_archive",
                        "meeting_selector_cname": meeting_cname,
                    }
        if not cards and "archive_debug" in locals():
            print("JRA_PAST_ARCHIVE_DEBUG=" + json.dumps(archive_debug, ensure_ascii=False))
        return cards

    def calendar_meetings(day):
        url = CALENDAR_BASE.format(
            year=day.year, month=f"{day.month:02d}", date=f"{day.month:02d}{day.day:02d}"
        )
        soup = main_client.get_soup(url)
        page_text = soup.get_text(" ", strip=True)
        found = []
        pattern = r"(\d+)回(札幌|函館|福島|新潟|東京|中山|中京|京都|阪神|小倉)(\d+)日"
        for match in re.finditer(pattern, page_text):
            meeting_no, venue, day_no = match.groups()
            found.append({
                "venue": venue,
                "meeting_no": int(meeting_no),
                "day_no": int(day_no),
                "track_code": TRACK_CODES[venue],
            })
        unique = {(x["venue"], x["meeting_no"], x["day_no"]): x for x in found}
        return list(unique.values())

    today_jst = datetime.now(ZoneInfo("Asia/Tokyo")).date()

    # Follow the exact JRA smartphone homepage action:
    # doAction('/JRADB/accessD.html', 'sw01dli00/80') submits form field
    # "cname" by POST. That response contains server-issued meeting CNAMEs.
    meetings = {}
    selector_debug = []
    menu_cname = "sw01dli00/80"
    if args.cname:
        # Optional exact race-card CNAME allows a user-pasted official card
        # reference to bypass the volatile current-meeting menu. This is useful
        # for reruns and historical validation; the CNAME is decoded and
        # checked against the requested date/venue/R before any fetch.
        meta = race_meta_from_cname(args.cname)
        if not meta:
            raise SystemExit("ERROR: --cname is not a valid official JRA race-card CNAME")
        if target_date and meta["date"] != target_date:
            raise SystemExit("ERROR: --cname date does not match --date")
        if args.venue and meta["venue"] != args.venue:
            raise SystemExit("ERROR: --cname venue does not match --venue")
        if args.race_number is not None and meta["race_number"] != args.race_number:
            raise SystemExit("ERROR: --cname race number does not match --race-number")
        target_date = meta["date"]
        meetings[args.cname] = {
            "date": meta["date"], "label": meta["venue"],
            "race_number": meta["race_number"], "direct_race": True,
        }
    else:
        try:
            if target_date and target_date < today_jst.strftime("%Y%m%d"):
                # Historical meeting menus are volatile; use the date-filtered
                # official schedule snapshot/archive instead of re-requesting them.
                selector = BeautifulSoup("<html></html>", "html.parser")
                selector_debug.append({
                    "source": "JRA_official_live_meeting_menu",
                    "skipped": "historical_target_date",
                    "target_date": target_date,
                })
            else:
                selector = main_client.post_cname(menu_cname)
            selector_html = str(selector)
            menu_cname_samples = sorted(set(
                unquote(value) for value in re.findall(
                    r"(?:sw|pw)01drl[A-Za-z0-9/%]+", selector_html
                )
            ))
            discovered = {
                value for value in (cname_from_tag(tag) for tag in selector.find_all(True))
                if value and value.startswith(("sw01drl", "pw01drl"))
            }
            discovered.update(menu_cname_samples)
            selector_debug.append({
                "source": "JRA_official_live_meeting_menu",
                "title": selector.title.get_text(" ", strip=True) if selector.title else None,
                "menu_cname_count": len(menu_cname_samples),
                "menu_cname_samples": menu_cname_samples[:12],
                "selector_text": selector.get_text(" ", strip=True)[:500],
            })
            for meeting_cname in sorted(discovered):
                meeting = meeting_from_cname(meeting_cname)
                if not meeting:
                    continue
                if target_date:
                    if meeting["date"] != target_date:
                        continue
                elif meeting["date"] < today_jst.strftime("%Y%m%d"):
                    # Before Thursday's card publication JRA may still show last
                    # weekend. Never silently rank already completed races as the
                    # upcoming weekend when the date filter is omitted.
                    continue
                if args.venue and args.venue not in meeting["label"]:
                    continue
                meetings[meeting_cname] = meeting
        except Exception as exc:
            errors.append({
                "kind": "official_menu_post",
                "menu_cname": menu_cname,
                "error": str(exc),
            })

        if not meetings:
            connection_errors = [
                item for item in errors
                if item.get("kind") in {"official_menu_post", "official_schedule_json"}
            ]
            schedule_rows = []
            for item in selector_debug:
                if item.get("source") == "JRA_official_accessJ_schedule_json":
                    schedule_rows = item.get("target_meetings") or []
                    break
            if schedule_rows and all(int(row.get("race_count") or 0) == 0 for row in schedule_rows):
                discovery_message = "JRA公式開催JSONには対象日の開催枠がありますが、出走表データ（race配列）がまだ空です。公式出馬表が公開されるまで取得できません。"
            else:
                discovery_message = (
                "JRA公式メニュー／開催JSONへの接続に失敗しました。公式ホスト別の取得エラーを確認してください。"
                if connection_errors else
                "JRA公式の出馬表メニューに対象開催CNAMEがありません。出馬表公開前の可能性があります。"
                "通常は木曜16時頃の公開後に再実行してください。"
            )
            errors.append({
                "kind": "meeting_discovery",
                "error": discovery_message,
                "requested_date": target_date,
                "today_jst": today_jst.isoformat(),
            })

    races = {}
    for meeting_cname, meeting in meetings.items():
        try:
            if meeting.get("direct_race"):
                current_number = meeting["race_number"]
                races[meeting_cname] = {
                    "cname": meeting_cname, "date": meeting["date"],
                    "venue": meeting["label"], "race_label": f"{current_number}R",
                    "race_number": current_number, "url": card_url(meeting_cname),
                }
                continue
            page = main_client.post_cname(meeting_cname)
            current_label = ""
            for heading in page.find_all(["h1", "h2", "h3"]):
                heading_text = heading.get_text(" ", strip=True)
                race_match = re.search(r"(\d{1,2})R", heading_text)
                if race_match:
                    current_label = f"{race_match.group(1)}R"
                    break
            current_number = race_number_from_cname(meeting_cname)
            if current_number is None and current_label:
                current_number = int(current_label[:-1])
            if current_number is not None:
                races[meeting_cname] = {
                    "cname": meeting_cname, "date": meeting["date"],
                    "venue": meeting["label"], "race_label": f"{current_number}R",
                    "race_number": current_number, "url": card_url(meeting_cname),
                }
            # Some JRA race-selector controls are image-only elements with no
            # visible label. Scan every element and the raw HTML for CNAMEs,
            # then recover the race number from the official CNAME structure.
            candidate_cnames = {
                value for value in (cname_from_tag(tag) for tag in page.find_all(True))
                if value
            }
            candidate_cnames.update(unquote(x) for x in re.findall(r"(?:sw|pw)01dd[de][A-Za-z0-9/%]+", str(page)))
            race_cname_candidates = sorted(
                value for value in candidate_cnames
                if race_number_from_cname(value) is not None
            )
            if len(race_cname_candidates) < 12:
                relevant_elements = []
                for element in page.find_all(True):
                    attrs = element.attrs
                    attr_text = str(attrs)
                    text_value = element.get_text(" ", strip=True)
                    if (
                        "accessD.html" in attr_text or "CNAME" in attr_text
                        or "doAction" in attr_text
                        or re.fullmatch(r"\d{1,2}R", str(attrs.get("value", "")))
                        or re.fullmatch(r"\d{1,2}R", str(attrs.get("aria-label", "")))
                    ):
                        relevant_elements.append({
                            "tag": element.name,
                            "attrs": {k: str(v)[:240] for k, v in attrs.items()},
                            "text": text_value[:80],
                        })
                selector_nodes = page.find_all(string=re.compile("開催・レース選択"))
                selector_html = ""
                if selector_nodes:
                    ancestor = selector_nodes[0].parent
                    for _ in range(4):
                        if ancestor and ancestor.parent:
                            ancestor = ancestor.parent
                    selector_html = str(ancestor)[:12000] if ancestor else ""
                selector_debug.append({
                    "venue": meeting["label"],
                    "meeting_cname": meeting_cname,
                    "candidate_cnames": race_cname_candidates,
                    "elements": relevant_elements[:60],
                    "selector_html": selector_html,
                    "scripts": [
                        script.get_text(" ", strip=True)[:1200]
                        for script in page.find_all("script")
                        if any(token in script.get_text() for token in ("CNAME", "accessD.html", "doAction"))
                    ][:5],
                })
            for cname in candidate_cnames:
                if not cname.startswith(("sw01dde", "sw01ddd", "pw01dde", "pw01ddd")) or date_from_cname(cname) != meeting["date"]:
                    continue
                number = race_number_from_cname(cname)
                meta = re.search(
                    r"(?:sw|pw)01dd[de](?:00|10|01)(\d{2})20\d{2}(\d{2})(\d{2})",
                    cname,
                )
                if number is None or not meta:
                    continue
                track_code, meeting_no, day_no = meta.groups()
                if (
                    track_code != meeting.get("track_code")
                    or int(meeting_no) != meeting.get("meeting_no")
                    or int(day_no) != meeting.get("day_no")
                ):
                    continue
                races[cname] = {
                    "cname": cname, "date": meeting["date"],
                    "venue": meeting["label"], "race_label": f"{number}R",
                    "race_number": number, "url": card_url(cname),
                }
        except Exception as exc:
            errors.append({
                "kind": "meeting_page", "cname": meeting_cname,
                "venue": meeting["label"], "error": str(exc),
            })

    # Independently merge exact race-card CNAMEs from JRA's official schedule
    # JSON. This protects normal live collection when the HTML menu markup or
    # its selector shell changes; no CNAME suffix is ever synthesized.
    if not args.cname:
        schedule_date = target_date
        if not schedule_date:
            days_to_sunday = (6 - today_jst.weekday()) if today_jst.weekday() < 5 else 0
            schedule_date = (today_jst + timedelta(days=days_to_sunday)).strftime("%Y%m%d")
        try:
            official_schedule = main_client.post_json_cname(
                "accessJ.html", "pw01iwtS3/CD",
                required_date=(
                    target_date if target_date and target_date < today_jst.strftime("%Y%m%d")
                    else None
                ),
                required_venue=args.venue,
                required_race_number=args.race_number,
            )
            schedule_cards = race_cards_from_schedule(
                official_schedule,
                target_date=schedule_date,
                venue_filter=args.venue,
                race_number=args.race_number,
            )
            for cname, card in schedule_cards.items():
                races[cname] = card
            if schedule_cards:
                # The official JSON is an independent, complete source of
                # server-issued race-card links; a missing HTML menu is no
                # longer a collection error when this source filled the cards.
                errors = [
                    item for item in errors
                    if item.get("kind") != "meeting_discovery"
                ]
            kaisai_rows = official_schedule.get("kaisai_info") or [] if isinstance(official_schedule, dict) else []
            target_meetings = [
                {
                    "date": row.get("kaisai_ymd"),
                    "venue": row.get("jyoname"),
                    "decided_link": row.get("decided_link_para_sp"),
                    "race_count": len(row.get("race") or []),
                }
                for row in kaisai_rows
                if str(row.get("kaisai_ymd") or "") == schedule_date
                and (not args.venue or args.venue in str(row.get("jyoname") or ""))
            ]
            selector_debug.append({
                "source": "JRA_official_accessJ_schedule_json",
                "target_date": schedule_date,
                "race_cards_found": len(schedule_cards),
                "top_level_keys": sorted(official_schedule.keys()) if isinstance(official_schedule, dict) else None,
                "kaisai_info_type": type(official_schedule.get("kaisai_info")).__name__ if isinstance(official_schedule, dict) else None,
                "kaisai_info_count": len(kaisai_rows),
                "target_meetings": target_meetings,
            })
        except Exception as exc:
            errors.append({
                "kind": "official_schedule_json",
                "error": str(exc),
                "requested_date": schedule_date,
            })

    # Historical-date startup fallback: the live meeting menu is volatile and
    # may omit completed meetings. Retry against JRA's official date calendar,
    # accepting only exact race-card CNAMEs present in official page links.
    if not races and target_date:
        try:
            from datetime import datetime as _datetime
            target_day = _datetime.strptime(target_date, "%Y%m%d").date()
            calendar_cards = calendar_race_cards(target_day)
            races.update(calendar_cards)
            selector_debug.append({
                "source": "JRA_official_date_calendar",
                "target_date": target_date,
                "race_cards_found": len(calendar_cards),
            })
            if calendar_cards:
                errors = [item for item in errors if item.get("kind") != "meeting_discovery"]
        except Exception as exc:
            errors.append({
                "kind": "official_date_calendar_fallback",
                "error": str(exc),
                "requested_date": target_date,
            })

    # A venue's initial selector CNAME can be a menu shell rather than the
    # canonical 1R card. Always inspect a numbered page (normally 2R), which
    # exposes the canonical 1R selector link, and prefer that link if present.
    for meeting in meetings.values():
        venue_rows = [
            item for item in races.values()
            if item["venue"] == meeting["label"] and item["date"] == meeting["date"]
            and item["race_number"] > 1
        ]
        if not venue_rows:
            continue
        seed_race = min(venue_rows, key=lambda item: item["race_number"])
        try:
            selector_page = main_client.post_cname(seed_race["cname"])
            selector_cnames = {
                value for value in (cname_from_tag(tag) for tag in selector_page.find_all(True))
                if value
            }
            selector_cnames.update(
                unquote(value) for value in re.findall(
                    r"(?:sw|pw)01dd[de][A-Za-z0-9/%]+", str(selector_page)
                )
            )
            first_race_cname = next((
                cname for cname in selector_cnames
                if cname.startswith(("sw01dde", "sw01ddd", "pw01dde", "pw01ddd"))
                and date_from_cname(cname) == meeting["date"]
                and race_number_from_cname(cname) == 1
                and (meta := re.search(
                    r"(?:sw|pw)01dd[de](?:00|10|01)(\d{2})20\d{2}(\d{2})(\d{2})",
                    cname,
                ))
                and meta.group(1) == meeting.get("track_code")
            ), None)
            if first_race_cname:
                for old_cname, item in list(races.items()):
                    if (
                        item["venue"] == meeting["label"]
                        and item["date"] == meeting["date"]
                        and item["race_number"] == 1
                    ):
                        del races[old_cname]
                races[first_race_cname] = {
                    "cname": first_race_cname, "date": meeting["date"],
                    "venue": meeting["label"], "race_label": "1R",                    "race_number": 1, "url": card_url(first_race_cname),
                }
        except Exception as exc:
            errors.append({
                "kind": "first_race_discovery", "venue": meeting["label"],
                "seed_cname": seed_race["cname"], "error": str(exc),
            })

    # The selector page itself may be a 1R card while also exposing a
    # separate 1R race-card CNAME. Prefer the race-specific CNAME and keep
    # exactly one row per date/venue/race number.
    deduplicated = {}
    for item in races.values():
        key = (item["date"], item["venue"], item["race_number"])
        previous = deduplicated.get(key)
        if previous is None or ("ddd" in item["cname"] and "ddd" not in previous["cname"]):
            deduplicated[key] = item
    races = {item["cname"]: item for item in deduplicated.values()}

    # Meeting pages may expose non-race CNAME links alongside numbered races.
    # Keep only actual numbered race cards before fetching entrants.
    races = {k: v for k, v in races.items() if v.get("race_number") is not None}
    if args.venue:
        races = {k: v for k, v in races.items() if args.venue in v.get("venue", "")}
    if args.race_number is not None:
        races = {k: v for k, v in races.items() if v.get("race_number") == args.race_number}

    race_rows = []
    profile_jobs = {}
    for race in sorted(races.values(), key=lambda item: (item["date"], TRACK_CODES.get(item["venue"], "99"), item["race_number"] or 0)):
        try:
            result_url = None
            if race.get("direct_result_url"):
                # The date calendar supplied an exact JRA result link for this
                # historical race. Use it only for entrant identities.
                official_result = main_client.race_result(race["direct_result_url"])
                if not official_result_matches_target(official_result, race):
                    raise RuntimeError("JRA公式カレンダーの結果リンクが対象日・競馬場・Rと一致しません")
                runners = runners_from_official_result_identity(official_result)
                if not runners:
                    raise RuntimeError("JRA公式結果ページから出走馬プロフィールリンクを取得できません")
                result_url = race["direct_result_url"]
                page = BeautifulSoup(
                    "<html><head><title>JRA official result identity only</title></head><body></body></html>",
                    "html.parser",
                )
            else:
                try:
                    page = main_client.post_cname(race["cname"])
                    runners = parse_runners(page, race["url"])
                except Exception as card_error:
                    # Historical entry-card URLs can be blocked or retired even
                    # while JRA's official result endpoint remains available.
                    # When an exact result URL is supplied, use it only to recover
                    # horse identities; result-derived performance is discarded.
                    if not args.official_result_url:
                        raise
                    official_result = main_client.race_result(args.official_result_url)
                    if not official_result_matches_target(
                        official_result, race, allow_identity_only=True
                    ):
                        raise RuntimeError(
                            "JRA公式結果ページの日付・競馬場・Rが対象と一致しません"
                        ) from card_error
                    runners = runners_from_official_result_identity(official_result)
                    if not runners:
                        raise RuntimeError(
                            "JRA公式結果ページから出走馬プロフィールリンクを取得できません"
                        ) from card_error
                    result_url = args.official_result_url
                    page = BeautifulSoup(
                        "<html><head><title>JRA official result identity fallback</title></head><body></body></html>",
                        "html.parser",
                    )
            # JRA removes the entry table after race day but retains the official
            # result link. Use that page only to recover the entrant identities;
            # all result-derived performance fields are discarded before scoring.
            if not runners:
                # Historical card CNAMEs can become invalid after the race.
                # JRA keeps the paired result endpoint under the corresponding
                # sde CNAME; use it only for entrant identity, never result scores.
                result_url = result_url_from_ended_card(page, race["url"])
                result_urls = [result_url] if result_url else result_urls_from_race_cname(race["cname"])
                if args.official_result_url:
                    parsed_result_url = urlparse(args.official_result_url)
                    result_cname = parse_qs(parsed_result_url.query).get("CNAME", [None])[0]
                    if (
                        parsed_result_url.scheme != "https"
                        or parsed_result_url.hostname not in {"www.jra.go.jp", "sp.jra.jp"}
                        or parsed_result_url.path != "/JRADB/accessS.html"
                        or not result_cname
                        or not result_cname.startswith(("sw01sde", "pw01sde"))
                    ):
                        raise ValueError("--official-result-url must be an exact JRA official accessS.html URL")
                    result_urls = [args.official_result_url] + [
                        candidate for candidate in result_urls
                        if candidate != args.official_result_url
                    ]
                result_errors = []
                for candidate_url in result_urls:
                    try:
                        official_result = main_client.race_result(candidate_url)
                        if not official_result_matches_target(
                            official_result, race,
                            allow_identity_only=(
                                bool(args.official_result_url)
                                and candidate_url == args.official_result_url
                            ),
                        ) and not (
                            bool(args.official_result_url)
                            and candidate_url == args.official_result_url
                            and bool(official_result.get("runners"))
                        ):
                            raise RuntimeError(
                                "JRA公式結果ページの日付・競馬場・Rが対象と一致しません"
                            )
                        runners = runners_from_official_result_identity(official_result)
                        if runners:
                            result_url = candidate_url
                            break
                    except Exception as result_error:
                        result_errors.append(f"{candidate_url}: {result_error}")
                if not runners and result_errors:
                    errors.append({
                        "kind": "historical_result_identity",
                        "cname": race["cname"],
                        "errors": result_errors,
                    })
            target_day = race["date"]
            for runner in runners:
                history = runner.get("recent_history", [])
                runner["recent_history"] = [
                    item for item in history
                    if not (
                        (date_match := re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", item.get("race_summary", "")))
                        and f"{date_match.group(1)}{int(date_match.group(2)):02d}{int(date_match.group(3)):02d}" == target_day
                    )
                ]
            if not runners:
                # Preserve compact diagnostics from the official response so a
                # JRA markup/CNAME change can be repaired without guessing.
                anchors = [
                    {"text": a.get_text(" ", strip=True)[:80], "href": str(a.get("href", ""))[:240]}
                    for a in page.find_all("a")
                    if any(token in str(a.get("href", "")) for token in ("accessU", "accessS", "accessD", "CNAME"))
                ][:30]
                page_text = page.get_text(" ", strip=True)[:1200]
                raise RuntimeError(
                    "出馬表の出走馬リンクを抽出できませんでした; "
                    + json.dumps({
                        "title": page.title.get_text(" ", strip=True) if page.title else None,
                        "text": page_text, "candidate_links": anchors,
                        "html_prefix": str(page)[:1200],
                    }, ensure_ascii=False)
                )
            for runner in runners:
                # Four complete card rows are sufficient for the requested
                # latest-four window. Fewer than four rows must be checked against
                # the official horse profile to distinguish a genuinely short
                # career from a truncated/missing card history.
                if (
                    runner.get("history_parse_status") != "parsed"
                    or len(runner.get("recent_history", [])) < args.history_limit
                    or any(not item.get("race_result_url") for item in runner.get("recent_history", [])[:args.history_limit])
                    or any(is_non_start_history(item) for item in runner.get("recent_history", [])[:args.history_limit])
                ):
                    profile_jobs.setdefault(
                        runner["horse_profile_url"], runner["horse_name"]
                    )
            title = ""
            race_heading_pattern = re.compile(
                r"(新馬|未勝利|[123]勝クラス|オープン|ステークス|Ｓ|カップ|記念|杯|賞|Ｇ[ⅠⅡⅢ]|G[123])"
            )
            for heading in page.find_all(["h1", "h2", "h3"]):
                heading_text = heading.get_text(" ", strip=True)
                if heading_text and race_heading_pattern.search(heading_text):
                    title = heading_text
                    break
            race_label = race.get("race_label", "")
            if title and race_label not in title:
                title = f"{race_label} {title}"
            if not title:
                page_text = page.get_text(" ", strip=True)
                venue_pattern = r"(?:札幌|函館|福島|新潟|東京|中山|中京|京都|阪神|小倉)"
                title_match = re.search(
                    r"20\d{2}年\s*\d{1,2}月\s*\d{1,2}日.*?\d+回"
                    + venue_pattern + r"\d+日\s*"
                    + re.escape(race_label)
                    + r"\s*(.*?)\s*コース",
                    page_text,
                )
                if title_match:
                    title = f"{race_label} {title_match.group(1).strip()}"
                else:
                    title = race_label
            race_rows.append({
                **race,
                "race_title": title,
                "conditions": parse_race_conditions(page),
                "result_url": result_url,
                "entry_field_source": (
                    "JRA_official_result_identity_only" if result_url
                    else "JRA_official_entry_card"
                ),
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
                profile_url, limit=max(args.history_limit, 500)
            )
            profile_name = unicodedata.normalize(
                "NFKC", re.sub(r"\s+", " ", str(profile.get("horse_name") or "")).strip()
            )
            expected_name = unicodedata.normalize(
                "NFKC", re.sub(r"\s+", " ", str(horse_name or "")).strip()
            )
            # The profile URL is taken directly from the already matched JRA
            # entry-card runner. Current JRA markup may omit a parseable name
            # heading; in that case retain the official history table instead
            # of discarding every past start. A present but different name still
            # fails closed to prevent cross-horse contamination.
            if profile_name and profile_name != expected_name:
                raise RuntimeError(
                    f"JRA馬プロフィール名が出馬表と一致しません: "
                    f"出馬表={expected_name!r}, プロフィール={profile_name!r}"
                )
            profile["horse_name"] = expected_name
            all_history = profile.get("history", []) or []
            profile["history_checked"] = True
            # Keep the full retrieved window until the target-date cutoff is
            # applied. This prevents post-target starts from counting as history.
            profile["history"] = all_history
            return profile_url, profile, None
        except Exception as exc:
            return profile_url, {
                "horse_name": horse_name, "history": [],
                "history_total_starts": None, "history_checked": False,
            }, str(exc)

    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 6))) as pool:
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
            profile = profiles.get(runner["horse_profile_url"])
            card_history = runner.get("recent_history", [])
            runner["race_date"] = race["date"]
            target_day = str(runner.get("race_date") or "")
            if profile and profile.get("history_checked"):
                all_past_profile_history = history_rows_before_target(
                    profile.get("history", []), target_day
                )
                non_start_rows = [
                    item for item in all_past_profile_history if is_non_start_history(item)
                ]
                actual_profile_starts = actual_start_history(all_past_profile_history)
                # The horse profile may interleave JRA starts, NAR starts and
                # transfer notices. Keep only JRA official result links BEFORE
                # taking the latest four, otherwise local races can hide older
                # central starts and create false missing-history gaps.
                jra_profile_starts = [
                    item for item in actual_profile_starts
                    if is_jra_official_result_history(item)
                ]
                runner["recent_history"] = jra_profile_starts[:args.history_limit]
                runner["history_checked"] = True
                runner["history_total_starts"] = len(jra_profile_starts)
                runner["history_jra_starts_in_profile_window"] = len(jra_profile_starts)
                runner["history_excluded_non_jra_records"] = len(actual_profile_starts) - len(jra_profile_starts)
                runner["history_scope"] = "JRA_official_only"
                runner["history_non_start_records"] = [
                    item.get("race_summary") for item in non_start_rows
                ]
                runner["history_source"] = "official_horse_profile"
            else:
                all_past_card_history = history_rows_before_target(card_history, target_day)
                non_start_rows = [
                    item for item in all_past_card_history if is_non_start_history(item)
                ]
                past_card_history = actual_start_history(all_past_card_history)
                runner["recent_history"] = past_card_history[:args.history_limit]
                card_has_four = (
                    runner.get("history_parse_status") == "parsed"
                    and len(past_card_history) >= args.history_limit
                    and all(item.get("race_result_url") for item in past_card_history[:args.history_limit])
                    and not non_start_rows
                )
                runner["history_checked"] = bool(card_has_four)
                runner["history_total_starts"] = args.history_limit if card_has_four else None
                runner["history_non_start_records"] = [
                    item.get("race_summary") for item in non_start_rows
                ]
                runner["history_source"] = "official_race_card_four_rows" if card_has_four else "unverified_or_incomplete"
            runner.pop("history_parse_status", None)
            runner.pop("history_section_present", None)
            runner.pop("history_card_count", None)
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
        "schema_version": "1.1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official website",
        "requested_date": target_date,
        "status": "complete" if not errors else "partial",
        "meeting_count": max(len(meetings), len({(item["date"], item["venue"]) for item in races.values()})),
        "race_count": len(race_rows),
        "runner_entries": len(flat_runners),
        "unique_target_horse_profiles": len({r["horse_profile_url"] for r in flat_runners}),
        "fallback_profile_fetches": len(profile_jobs),
        "history_rows": sum(len(r.get("recent_history", [])) for r in flat_runners),
        "entry_field_coverage": entry_field_coverage(flat_runners),
        "cache_hits": cache_hits,
        "network_requests": network_requests,
        "elapsed_seconds": round(time.monotonic() - started, 2),
        "errors": errors,
        "selector_debug": selector_debug,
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
        raise SystemExit("ERROR: 取得レース数が0件です。 " + json.dumps({
            "requested_date": target_date,
            "meeting_count": len(meetings),
            "discovered_meeting_cnames": sorted(meetings)[:20],
            "selector_debug": selector_debug,
            "errors": errors,
        }, ensure_ascii=False))
    print(json.dumps({
        k: output[k] for k in [
            "status", "requested_date", "meeting_count", "race_count",
            "runner_entries", "unique_target_horse_profiles", "fallback_profile_fetches", "history_rows",
            "entry_field_coverage", "cache_hits", "network_requests", "elapsed_seconds",
        ]
    } | {"errors": len(errors), "output": args.output},
        ensure_ascii=False, indent=2
    ))


if __name__ == "__main__":
    main()