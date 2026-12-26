#!/usr/bin/env python3
"""Polite JRA smartphone-page client with a local persistent HTML cache."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

ALLOWED_HOSTS = {"www.jra.go.jp", "jra.go.jp", "sp.jra.jp", "app.jra.jp", "jra.jp"}
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
        "Mobile/15E148 Safari/604.1"
    ),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
}


def extract_race_body_text(page_text: str) -> str:
    """Remove global JRA navigation before classifying the actual race."""
    text = str(page_text or "")
    if "ここから本文です" in text:
        text = text.split("ここから本文です", 1)[1]
    else:
        # Responsive JRA pages may omit the skip-link marker. Start at the
        # dated race heading so navigation labels such as GⅠ決定順 are ignored.
        match = re.search(r"20\d{2}年\s*\d{1,2}月\s*\d{1,2}日", text)
        if match:
            text = text[match.start():]
    return re.split(r"\s*(?:本賞金|払戻金)", text, maxsplit=1)[0].strip()


def parse_corner_order(value: str) -> dict[str, int]:
    """Map horse number to its position in a JRA corner-order string."""
    positions = {}
    rank = 1
    for grouped, single in re.findall(r"\(([^)]+)\)|(\d+)", value or ""):
        numbers = [int(x) for x in re.findall(r"\d+", grouped)] if grouped else [int(single)]
        for number in numbers:
            positions[str(number)] = rank
        rank += len(numbers)
    return positions


def parse_final_3f(value: str) -> float | None:
    """Extract JRA final 3F, excluding the unrelated trailing field in newer rows."""
    text = (value or "").replace("\xa0", " ")
    # New layout: ... / 34.1 / 105; 105 is not a sectional time.
    match = re.search(r"/\s*(\d{2}\.\d)\s*/\s*\d{2,3}\s*$", text)
    if not match:
        match = re.search(r"/\s*(\d{2}\.\d)\s*$", text)
    if not match:
        return None
    result = float(match.group(1))
    return result if 30.0 <= result <= 45.0 else None


def parse_race_events(page_text: str, result_page_valid: bool = False) -> dict:
    """Extract JRA event notes; distinguish a checked page with no section from unavailable data."""
    text = re.sub(r"\s+", " ", page_text or "").strip()
    marker = "競走中の出来事等"
    if marker not in text:
        return {
            "checked": bool(result_page_valid),
            # On a validated JRA result page, the absence of this optional
            # heading means no event note was reported on that page. It does
            # not prove there was no unrecorded trip loss.
            "status": "no_events_reported" if result_page_valid else "not_available",
            "items": [],
        }
    body = text.split(marker, 1)[1]
    for stop in ("開催選択へ", "開催選択へ戻る", "レース選択へ", "印刷用ページ", "ページトップへ"):
        if stop in body:
            body = body.split(stop, 1)[0]
    body = re.split(r"\s+1R\s+2R\s+3R(?:\s+4R)?", body, maxsplit=1)[0]
    body = body.replace("[Input]", "").strip()
    if not body:
        return {"checked": True, "status": "published_empty", "items": []}
    items = []
    for item in re.split(r"\s*・\s*", body):
        item = re.sub(r"\s+", " ", item).strip(" ・")
        if item and not re.fullmatch(r"(?:[0-9]+R?\s*)+", item):
            items.append(item)
    return {"checked": True, "status": "published", "items": items}


def parse_race_metrics(page_text: str) -> dict:
    """Extract JRA's official lap splits, closing sectionals and corner order."""
    lap_match = re.search(
        r"ハロンタイム\s*((?:\d+(?:\.\d+)?\s*-\s*)+\d+(?:\.\d+)?)",
        page_text or "",
    )
    laps = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", lap_match.group(1))] if lap_match else []
    uphill_match = re.search(r"上り\s*4F\s*([\d.]+)\s*-\s*3F\s*([\d.]+)", page_text or "")
    corner_maps = {}
    for corner in (3, 4):
        match = re.search(rf"{corner}コーナー\s*(.*?)(?=\s*[1-4]コーナー|\s*払戻金|$)", page_text or "")
        if match:
            corner_maps[str(corner)] = parse_corner_order(match.group(1))
    first3 = sum(laps[:3]) if len(laps) >= 3 else None
    last3 = sum(laps[-3:]) if len(laps) >= 3 else None
    # Compare equal-sized opening and closing halves of the full race.
    # Comparing only first/last 600m mislabels races of different distances
    # and overlaps the two sections in short races.
    # Split the complete lap sequence into two equal-distance halves.
    # When the number of 200m sections is odd, the central section contributes
    # half to each side instead of being silently discarded.
    half_count = len(laps) / 2
    early_total = late_total = 0.0
    early_weight = late_weight = 0.0
    for index, lap in enumerate(laps):
        early_part = max(0.0, min(index + 1.0, half_count) - index)
        late_part = max(0.0, (index + 1.0) - max(float(index), half_count))
        early_total += lap * early_part
        late_total += lap * late_part
        early_weight += early_part
        late_weight += late_part
    early_mean = (
        early_total / early_weight
        if early_weight >= 2.0 else None
    )
    late_mean = (
        late_total / late_weight
        if late_weight >= 2.0 else None
    )
    delta = (
        round(late_mean - early_mean, 3)
        if early_mean is not None and late_mean is not None and len(laps) >= 4
        else None
    )
    # A 0.35s per-200m change between equal halves is a meaningful pace shift.
    pace = ("前傾" if delta >= 0.35 else "後傾" if delta <= -0.35 else "均衡") if delta is not None else None
    return {
        "lap_times": laps,
        "closing_4f": float(uphill_match.group(1)) if uphill_match else None,
        "closing_3f": float(uphill_match.group(2)) if uphill_match else None,
        "corner_positions": corner_maps,
        "first_3f_sum": round(first3, 2) if first3 is not None else None,
        "last_3f_sum": round(last3, 2) if last3 is not None else None,
        "early_section_average": round(early_mean, 3) if early_mean is not None else None,
        "late_section_average": round(late_mean, 3) if late_mean is not None else None,
        "pace_comparison_split_count": half_count if delta is not None else 0,
        "early_late_delta": delta,
        "pace_shape": pace,
        "lap_data_available": bool(laps),
        "lap_data_verified": delta is not None,
        "corner_data_verified": bool(corner_maps),
    }


class JRAClient:
    def __init__(self, delay_seconds: float = 1.0, timeout: int = 25,
                 cache_dir: str = ".cache/jra"):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.delay_seconds = max(0.75, delay_seconds)
        self.timeout = timeout
        self._last_request = 0.0
        self._lock = threading.Lock()
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_hits = 0
        self.network_requests = 0

    def _cache_path(self, url: str) -> Path:
        key = hashlib.sha256(("jra-shift-jis-v2|" + url).encode("utf-8")).hexdigest()
        return self.cache_dir / f"{key}.json"

    def get_soup(self, url: str) -> BeautifulSoup:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
            raise ValueError(f"Refusing non-JRA URL: {url}")

        cache_path = self._cache_path(url)
        if "accessS.html" in parsed.path:
            ttl_seconds = 30 * 24 * 60 * 60
        elif "accessU.html" in parsed.path:
            ttl_seconds = 3 * 24 * 60 * 60
        elif "accessD.html" in parsed.path and not parsed.query:
            # The root entry-list menu changes when JRA publishes cards.
            ttl_seconds = 2 * 60
        else:
            ttl_seconds = 18 * 60 * 60
        if cache_path.exists():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                age = time.time() - float(cached["fetched_at"])
                if age <= ttl_seconds and cached.get("html"):
                    self.cache_hits += 1
                    return BeautifulSoup(cached["html"], "html.parser")
            except (OSError, ValueError, KeyError, TypeError):
                pass

        with self._lock:
            elapsed = time.monotonic() - self._last_request
            if self._last_request and elapsed < self.delay_seconds:
                time.sleep(self.delay_seconds - elapsed)
            response = self.session.get(url, timeout=(10, self.timeout))
            self._last_request = time.monotonic()
        response.raise_for_status()
        response.encoding = "shift_jis"
        html = response.text
        self.network_requests += 1
        try:
            cache_path.write_text(json.dumps({
                "fetched_at": time.time(),
                "html": html,
            }, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return BeautifulSoup(html, "html.parser")

    def post_cname(self, cname: str, endpoint: str = "accessD.html") -> BeautifulSoup:
        """Navigate JRA menus/cards/results using official CNAMEs and GET/POST fallbacks."""
        if not re.fullmatch(r"[A-Za-z0-9/]+", cname):
            raise ValueError(f"Invalid JRA CNAME: {cname}")
        if endpoint not in {"accessD.html", "accessS.html"}:
            raise ValueError(f"Unsupported JRA CNAME endpoint: {endpoint}")
        from urllib.parse import quote

        is_result_menu = endpoint == "accessS.html" and any(
            token in cname for token in ("sli", "skl", "srl")
        )
        is_menu = any(token in cname for token in ("dli", "drl")) or is_result_menu
        expected_menu_prefix = (
            r"(?:sw|pw)01s(?:de|rl)[A-Za-z0-9/]+"
            if is_result_menu else r"(?:sw|pw)01drl[A-Za-z0-9/]+"
        )
        hosts = (
            ("www.jra.go.jp", "sp.jra.jp", "app.jra.jp")
            if is_menu else
            ("sp.jra.jp", "www.jra.go.jp", "app.jra.jp")
        )
        ttl_seconds = 120 if "dli" in cname else 3600 if "drl" in cname else 21600
        attempted = []
        first_valid_soup = None
        host_errors = False

        for host in hosts:
            base_url = f"https://{host}/JRADB/{endpoint}"
            url = base_url if is_menu else base_url + "?CNAME=" + quote(cname, safe="/")
            cache_key = base_url + "?POST_CNAME=" + quote(cname, safe="/") if is_menu else url
            cache_path = self._cache_path(cache_key)

            if cache_path.exists():
                try:
                    cached = json.loads(cache_path.read_text(encoding="utf-8"))
                    age = time.time() - float(cached["fetched_at"])
                    if age <= ttl_seconds and cached.get("html"):
                        html = cached["html"]
                        has_expected_links = bool(re.search(r"access[US]\.html", html))
                        has_menu_items = bool(re.search(expected_menu_prefix, html))
                        if (is_menu and has_menu_items) or (not is_menu and has_expected_links):
                            self.cache_hits += 1
                            return BeautifulSoup(html, "html.parser")
                        attempted.append(f"{host}: ignored cached shell without official race/horse links")
                except (OSError, ValueError, KeyError, TypeError):
                    pass

            # JRA navigation links are generated by doAction forms. A GET
            # query can return only the global shell on some hosts; try the
            # equivalent official form POST before moving to another host.
            variants = (
                [("POST", "cname"), ("POST", "CNAME")]
                if is_menu else
                [("GET", None), ("POST", "cname"), ("POST", "CNAME")]
            )
            for method, field_name in variants:
                try:
                    with self._lock:
                        elapsed = time.monotonic() - self._last_request
                        if self._last_request and elapsed < self.delay_seconds:
                            time.sleep(self.delay_seconds - elapsed)
                        if method == "POST":
                            response = self.session.post(
                                base_url, data={field_name: cname},
                                timeout=(10, self.timeout),
                            )
                        else:
                            response = self.session.get(url, timeout=(10, self.timeout))
                        self._last_request = time.monotonic()
                    response.raise_for_status()
                    self.network_requests += 1
                except requests.RequestException as exc:
                    host_errors = True
                    attempted.append(
                        f"{host} {method} {field_name or 'query'}: {type(exc).__name__}: {exc}"
                    )
                    message = str(exc).lower()
                    if "403" in message or "forbidden" in message or "401" in message:
                        if method == "GET":
                            continue
                        break
                    continue

                response.encoding = "shift_jis"
                html = response.text
                soup = BeautifulSoup(html, "html.parser")
                title = soup.title.get_text(" ", strip=True) if soup.title else ""
                if "パラメータエラー" in title or "parameter error" in title.lower():
                    attempted.append(f"{host} {method}: JRA parameter-error page")
                    continue

                if is_menu:
                    valid = bool(re.search(expected_menu_prefix, html))
                else:
                    valid = bool(re.search(r"access[US]\.html", html))

                if not valid:
                    if first_valid_soup is None:
                        first_valid_soup = soup
                    attempted.append(f"{host} {method}: no official {'meeting' if is_menu else 'horse/result'} links")
                    continue

                try:
                    cache_path.write_text(json.dumps({
                        "fetched_at": time.time(), "html": html,
                    }, ensure_ascii=False), encoding="utf-8")
                except OSError:
                    pass
                return soup

        if first_valid_soup is not None and not host_errors:
            return first_valid_soup
        raise RuntimeError(
            f"JRA official CNAME navigation failed: cname={cname}; attempted={attempted}"
        )

    def post_json_cname(self, endpoint: str, cname: str) -> dict:
        """Call an official JRA JSON endpoint using its documented CNAME POST."""
        allowed = {
            "accessJ.html": "https://sp.jra.jp/JRADB/accessJ.html",
            "accessL.html": "https://sp.jra.jp/JRADB/accessL.html",
        }
        if endpoint not in allowed or not re.fullmatch(r"[A-Za-z0-9/]+", cname):
            raise ValueError(f"Unsupported JRA JSON request: {endpoint}")
        url = allowed[endpoint]
        cache_path = self._cache_path(url + "?POST_CNAME=" + cname)
        ttl_seconds = 2 * 60
        if cache_path.exists():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if time.time() - float(cached["fetched_at"]) <= ttl_seconds:
                    self.cache_hits += 1
                    return cached["data"]
            except (OSError, ValueError, KeyError, TypeError):
                pass
        with self._lock:
            elapsed = time.monotonic() - self._last_request
            if self._last_request and elapsed < self.delay_seconds:
                time.sleep(self.delay_seconds - elapsed)
            response = self.session.post(
                url, data={"CNAME": cname}, timeout=(10, self.timeout)
            )
            self._last_request = time.monotonic()
        response.raise_for_status()
        data = response.json()
        self.network_requests += 1
        try:
            cache_path.write_text(json.dumps({
                "fetched_at": time.time(), "data": data,
            }, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return data

    def race_result(self, url: str) -> dict:
        soup = self.get_soup(url)
        tables = soup.find_all("table")
        if not tables:
            raise RuntimeError(f"No result table found: {url}")
        # The current JRA responsive result page can place navigation tables
        # before the result table. Choose the table containing the most horse links.
        table = max(tables, key=lambda t: len(t.select("a[href*='accessU.html']")), default=None)
        if table is None or not table.select("a[href*='accessU.html']"):
            raise RuntimeError(f"No result rows with JRA horse links found: {url}")

        page_text = soup.get_text(" ", strip=True)
        # Keep scoring metadata inside the actual race body. The site-wide
        # navigation contains unrelated labels such as "GⅠレース出走馬決定順";
        # passing the whole page to class_tier falsely promoted maiden/debut
        # races to G1. Start after JRA's body marker and stop before prize/payout.
        race_body_text = extract_race_body_text(page_text)
        race_summary = race_body_text
        metrics = parse_race_metrics(page_text)
        # The result table was already validated above. If the optional event
        # heading is absent, record that no event note was reported on this
        # official page; later scoring uses only a low-confidence neutral value.
        race_events = parse_race_events(page_text, result_page_valid=True)
        runners = []
        for row in table.find_all("tr")[1:]:
            cells = row.find_all(["th", "td"])
            if len(cells) < 4:
                continue
            link = row.select_one("a[href*='accessU.html']")
            if not link:
                continue
            profile_url = urljoin(url, link.get("href", ""))
            horse_number = number_text = cells[2].get_text(" ", strip=True)
            try:
                horse_number = int(re.search(r"\d+", number_text).group(0))
            except (AttributeError, TypeError, ValueError):
                horse_number = None
            # JRA's responsive result table stores the horse name, time,
            # margin, corner order and final 3F in separate cells. The old
            # parser treated the horse-name cell as the entire result detail,
            # silently dropping evidence needed for margins and race quality.
            cell_texts = [cell.get_text(" ", strip=True) for cell in cells]
            time_index = next(
                (i for i, value in enumerate(cell_texts)
                 if re.search(r"(?<!\d)(\d+:\d{2}\.\d+)(?!\d)", value)),
                None,
            )
            time_match = (
                re.search(r"(?<!\d)(\d+:\d{2}\.\d+)(?!\d)", cell_texts[time_index])
                if time_index is not None else None
            )
            race_time = time_match.group(1) if time_match else None
            margin = ""
            if time_index is not None:
                inline_margin = re.search(
                    r"\d+:\d{2}\.\d+\s*\(([^)]+)\)", cell_texts[time_index]
                )
                if inline_margin:
                    margin = inline_margin.group(1)
                elif time_index + 1 < len(cell_texts):
                    margin = cell_texts[time_index + 1]
            final_3f = None
            # Support both JRA's split-column responsive table and cached/
            # legacy layouts where time and final 3F share the horse cell.
            for value in cell_texts[time_index:] if time_index is not None else cell_texts:
                parsed_3f = parse_final_3f(value)
                match_3f = re.fullmatch(r"\s*(\d{2}\.\d)\s*", value)
                candidate_3f = (
                    parsed_3f if parsed_3f is not None
                    else float(match_3f.group(1)) if match_3f else None
                )
                if candidate_3f is not None and 30.0 <= candidate_3f <= 45.0:
                    final_3f = candidate_3f
                    break
            result_detail = (
                f"{race_time} ({margin}) / {final_3f}"
                if race_time and final_3f is not None and margin
                else f"{race_time} / {final_3f}"
                if race_time and final_3f is not None
                else " ".join(x for x in (race_time, margin) if x)
            )
            runners.append({
                "finish": cells[0].get_text(" ", strip=True),
                "frame": cells[1].get_text(" ", strip=True),
                "horse_number": horse_number,
                "horse_name": link.get_text(" ", strip=True),
                "result_detail": result_detail,
                "race_time": race_time,
                "final_3f": final_3f,
                "corner_positions": {
                    corner: positions.get(str(horse_number))
                    for corner, positions in metrics["corner_positions"].items()
                } if horse_number is not None else {},
                "horse_profile_url": profile_url,
            })
        if not runners:
            raise RuntimeError(f"No runner rows with JRA horse links found: {url}")
        race_name = ""
        for heading in soup.find_all(["h1", "h2", "h3"]):
            heading_text = heading.get_text(" ", strip=True)
            if heading_text and re.search(
                r"新馬|未勝利|[123]勝クラス|オープン|ステークス|Ｓ|カップ|記念|杯|賞|G[123ⅠⅡⅢ]",
                heading_text,
            ):
                race_name = heading_text
                break
        return {
            "url": url,
            "title": soup.title.get_text(" ", strip=True) if soup.title else "",
            "race_name": race_name,
            # Full official page text contains the date, venue, race name,
            # age category and class; retain it for reference-race scoring.
            "race_summary": race_summary,
            "race_metrics": metrics,
            "race_events_checked": race_events["checked"],
            "race_events_status": race_events["status"],
            "race_events": race_events["items"],
            "runners": runners,
            "top3": [x for x in runners if x["finish"] in {"1", "2", "3"}],
        }

    def horse_history(self, profile_url: str, limit: int = 100) -> dict:
        parsed = urlparse(profile_url)
        hosts = [parsed.hostname] + [
            host for host in ("www.jra.go.jp", "app.jra.jp", "sp.jra.jp")
            if host != parsed.hostname
        ]
        selected = None
        best_row_count = -1
        attempted = []
        for host in hosts:
            candidate_url = parsed._replace(netloc=host).geturl()
            try:
                candidate_soup = self.get_soup(candidate_url)
            except requests.RequestException as exc:
                attempted.append(f"{candidate_url}: {type(exc).__name__}: {exc}")
                continue
            candidate_table = next((
                table for table in candidate_soup.find_all("table")
                if table.find("tr")
                and "年月日" in table.find("tr").get_text(" ", strip=True)
            ), None)
            if candidate_table is None:
                attempted.append(f"{candidate_url}: history table not found")
                continue
            dated_rows = []
            for row in candidate_table.find_all("tr")[1:]:
                cells = row.find_all(["th", "td"])
                if len(cells) >= 1 and re.search(r"20\d{2}年", cells[0].get_text(" ", strip=True)):
                    dated_rows.append(row)
            attempted.append(f"{candidate_url}: dated_rows={len(dated_rows)}")
            if len(dated_rows) > best_row_count:
                best_row_count = len(dated_rows)
                selected = (candidate_url, candidate_soup, candidate_table)
            if dated_rows:
                break

        if selected is None:
            raise RuntimeError(
                f"JRA horse history table not found: {profile_url}; attempted={attempted}"
            )
        selected_url, soup, history_table = selected
        history = []
        # Preserve dated rows even when JRA omits a result link. Such rows are
        # visible evidence but cannot be followed up or treated as a verified
        # official result until a link is available.
        for row in history_table.find_all("tr")[1:]:
            cells = row.find_all(["th", "td"])
            if len(cells) < 1:
                continue
            summary = cells[0].get_text(" ", strip=True)
            if not re.search(r"20\d{2}年", summary):
                continue
            result_link = row.select_one("a[href*='accessS.html']")
            history.append({
                "race_summary": summary,
                "result_summary": cells[1].get_text(" ", strip=True) if len(cells) > 1 else "",
                "race_result_url": (
                    urljoin(selected_url, result_link.get("href", ""))
                    if result_link else None
                ),
            })
            if len(history) >= limit:
                break

        name_section = soup.select_one(".bameiSection")
        direct_name_text = (
            [
                str(node).strip()
                for node in name_section.find_all(string=True, recursive=False)
                if str(node).strip()
            ]
            if name_section else []
        )
        horse_name = direct_name_text[0] if direct_name_text else ""
        if not horse_name:
            heading = soup.find("h1")
            heading_text = heading.get_text(" ", strip=True) if heading else ""
            match = re.search(
                r"競走馬情報\s*([ぁ-んァ-ヶ一-龠々ー・]+)",
                heading_text,
            )
            if match:
                horse_name = match.group(1)
        return {
            "url": selected_url,
            "title": soup.title.get_text(" ", strip=True) if soup.title else "",
            "horse_name": horse_name,
            "history": history,
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--race-url", required=True, help="JRA official race-result URL")
    parser.add_argument("--history-limit", type=int, default=4)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--cache-dir", default=".cache/jra")
    parser.add_argument("--output", default="jra_race_data.json")
    args = parser.parse_args()

    client = JRAClient(delay_seconds=args.delay, cache_dir=args.cache_dir)
    race = client.race_result(args.race_url)
    for runner in race["runners"]:
        history = client.horse_history(
            runner["horse_profile_url"], limit=max(args.history_limit, 100)
        )["history"]
        runner["recent_history"] = [
            item for item in history if item.get("race_result_url")
        ][:args.history_limit]
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official website",
        "race": race,
    }
    Path(args.output).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({
        "race_title": race["title"],
        "runners": len(race["runners"]),
        "runners_with_history": sum(bool(x["recent_history"]) for x in race["runners"]),
        "history_rows": sum(len(x["recent_history"]) for x in race["runners"]),
        "cache_hits": client.cache_hits,
        "network_requests": client.network_requests,
        "output": args.output,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
