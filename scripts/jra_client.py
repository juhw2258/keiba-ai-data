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
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from urllib3.util.retry import Retry
from requests.adapters import HTTPAdapter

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


def jra_action_url(tag, page_url: str, endpoint: str = "accessS.html") -> str | None:
    """Resolve JRA navigation links whether markup uses href, query, or doAction onclick."""
    href = str(tag.get("href") or "")
    onclick = str(tag.get("onclick") or "")
    pattern = re.compile(
        rf'''doAction\(\s*['"]([^'"]*{re.escape(endpoint)})['"]\s*,\s*['"]([^'"]+)['"]'''
    )
    for source in (href, onclick):
        match = pattern.search(source)
        if match:
            action, cname = (unquote(value) for value in match.groups())
            if re.fullmatch(r"[A-Za-z0-9/]+", cname):
                return urljoin(page_url, action) + "?CNAME=" + quote(cname, safe="/")
    for source in (href, onclick):
        if endpoint not in source:
            continue
        parsed = urlparse(source)
        values = parse_qs(parsed.query)
        cname = values.get("CNAME", values.get("cname", [None]))[0]
        if cname:
            cname = unquote(cname)
            if re.fullmatch(r"[A-Za-z0-9/]+", cname):
                action = parsed.path if endpoint in parsed.path else f"/JRADB/{endpoint}"
                return urljoin(page_url, action) + "?CNAME=" + quote(cname, safe="/")
    return None

def extract_race_body_text(page_text: str) -> str:
    """Strip global JRA navigation and keep the actual dated race section."""
    text = str(page_text or "")
    if "ここから本文です" in text:
        text = text.split("ここから本文です", 1)[1]
    else:
        # Current JRA pages use a skip-link label, not the older body marker.
        # Global navigation has month/day links; the race body has a full date.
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



def schedule_cache_contains_date(data: dict, target_date: str, venue: str | None = None, race_number: int | None = None) -> bool:
    """Return true only when cached official schedule has a server-issued race CNAME for this date."""
    if not isinstance(data, dict) or not re.fullmatch(r"20\d{6}", str(target_date or "")):
        return False
    for meeting in data.get("kaisai_info", []) or []:
        if str(meeting.get("kaisai_ymd") or "") != str(target_date):
            continue
        if venue and str(meeting.get("jyoname") or "") != str(venue):
            continue
        for race in meeting.get("race", []) or []:
            cname = str(race.get("para_sp") or "").strip()
            dates = re.findall(r"20\d{6}", cname)
            if (
                cname.startswith(("sw01dde", "sw01ddd", "pw01dde", "pw01ddd"))
                and dates and dates[-1] == str(target_date)
            ):
                number_match = re.search(r"20\d{6}(\d{2})20\d{6}", cname)
                if race_number is not None and (
                    not number_match or int(number_match.group(1)) != int(race_number)
                ):
                    continue
                return True
    return False


class JRAClient:
    def __init__(self, delay_seconds: float = 1.0, timeout: int = 25,
                 cache_dir: str = ".cache/jra"):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        retry = Retry(
            total=4, connect=3, read=3, status=4,
            backoff_factor=0.8,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET", "POST"}),
            respect_retry_after_header=True,
            raise_on_status=True,
        )
        adapter = HTTPAdapter(max_retries=retry, pool_connections=12, pool_maxsize=12)
        self.session.mount("https://", adapter)
        self.delay_seconds = max(0.75, delay_seconds)
        self.timeout = timeout
        self._last_request = 0.0
        self._lock = threading.Lock()
        # All thread-local clients share one polite request-start limiter.
        # This prevents worker count from multiplying the configured JRA rate.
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
                        # Some JRA hosts reject query-string GETs from cloud
                        # runners but still accept the site's original form POST.
                        # Do not abandon the host until both POST field spellings
                        # have been attempted.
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
                    # A historical or current race page must expose a horse
                    # profile/result link; a generic JRA navigation shell is
                    # never accepted or cached as a successful card.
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

    def post_json_cname(self, endpoint: str, cname: str, required_date: str | None = None, required_venue: str | None = None, required_race_number: int | None = None) -> dict:
        """Call official JRA JSON; reuse a stale schedule only when it contains the requested past date."""
        paths = {"accessJ.html", "accessL.html"}
        if endpoint not in paths or not re.fullmatch(r"[A-Za-z0-9/]+", cname):
            raise ValueError(f"Unsupported JRA JSON request: {endpoint}")
        if required_date is not None and not re.fullmatch(r"20\d{6}", str(required_date)):
            raise ValueError(f"Invalid required JRA schedule date: {required_date}")
        hosts = ("sp.jra.jp", "www.jra.go.jp", "app.jra.jp")
        ttl_seconds = 120
        attempted = []
        for host in hosts:
            url = f"https://{host}/JRADB/{endpoint}"
            cache_path = self._cache_path(url + "?POST_CNAME=" + cname)
            if cache_path.exists():
                try:
                    cached = json.loads(cache_path.read_text(encoding="utf-8"))
                    fresh = time.time() - float(cached["fetched_at"]) <= ttl_seconds
                    historical_match = (
                        endpoint == "accessJ.html"
                        and required_date is not None
                        and schedule_cache_contains_date(cached.get("data"), required_date, required_venue, required_race_number)
                    )
                    cache_usable = (
                        historical_match if required_date is not None else fresh
                    )
                    if cache_usable:
                        self.cache_hits += 1
                        return cached["data"]
                except (OSError, ValueError, KeyError, TypeError):
                    pass
            try:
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
            except (requests.RequestException, ValueError) as exc:
                attempted.append(f"{host}: {type(exc).__name__}: {exc}")
                message = str(exc).lower()
                if "403" in message or "forbidden" in message or "401" in message:
                    continue
                continue
            self.network_requests += 1
            try:
                cache_path.write_text(json.dumps({
                    "fetched_at": time.time(), "data": data,
                }, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
            return data
        raise RuntimeError(
            f"JRA official JSON endpoint failed: endpoint={endpoint}; attempted={attempted}"
        )

    def post_endpoint_soup(self, endpoint: str, cname: str, host: str,
                           field_name: str = "cname") -> BeautifulSoup:
        """Submit a server-issued JRA CNAME through its official form endpoint."""
        if endpoint not in {"accessS.html"} or host not in ALLOWED_HOSTS:
            raise ValueError(f"Unsupported JRA form endpoint: {endpoint}")
        if not re.fullmatch(r"[A-Za-z0-9/]+", cname):
            raise ValueError(f"Invalid JRA CNAME: {cname}")
        url = f"https://{host}/JRADB/{endpoint}"
        cache_key = url + f"?POST_{field_name}=" + cname
        cache_path = self._cache_path(cache_key)
        if cache_path.exists():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if time.time() - float(cached["fetched_at"]) <= 30 * 24 * 60 * 60 and cached.get("html"):
                    self.cache_hits += 1
                    return BeautifulSoup(cached["html"], "html.parser")
            except (OSError, ValueError, KeyError, TypeError):
                pass
        with self._lock:
            elapsed = time.monotonic() - self._last_request
            if self._last_request and elapsed < self.delay_seconds:
                time.sleep(self.delay_seconds - elapsed)
            response = self.session.post(
                url, data={field_name: cname}, timeout=(10, self.timeout)
            )
            self._last_request = time.monotonic()
        response.raise_for_status()
        response.encoding = "shift_jis"
        html = response.text
        self.network_requests += 1
        try:
            cache_path.write_text(json.dumps({
                "fetched_at": time.time(), "html": html,
            }, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return BeautifulSoup(html, "html.parser")

    def race_result(self, url: str) -> dict:
        # JRA's official result pages are intermittently served differently by
        # www/app/sp hosts. Try the equivalent official hosts before declaring
        # a missing result table; the CNAME and all parsed fields stay identical.
        parsed = urlparse(url)
        hosts = [parsed.hostname] + [
            host for host in ("www.jra.go.jp", "app.jra.jp", "sp.jra.jp")
            if host != parsed.hostname
        ]
        soup = None
        table = None
        attempted = []
        cname = parse_qs(parsed.query).get("CNAME", [None])[0]
        for host in hosts:
            candidate_url = parsed._replace(netloc=host).geturl()
            attempted.append(candidate_url)
            try:
                candidate_soup = self.get_soup(candidate_url)
            except requests.RequestException as exc:
                # JRA sometimes blocks query-string GETs from cloud runners while
                # accepting the equivalent official form POST. Try POST on the
                # same host before moving to another official host.
                attempted.append(f"{candidate_url} -> {type(exc).__name__}: {exc}")
                message = str(exc).lower()
                if cname and ("403" in message or "forbidden" in message or "401" in message):
                    for field_name in ("cname", "CNAME"):
                        attempted.append(f"POST https://{host}/JRADB/accessS.html [{field_name}] after GET block")
                        try:
                            posted = self.post_endpoint_soup("accessS.html", cname, host, field_name)
                        except requests.RequestException as post_exc:
                            attempted.append(f"POST {host} [{field_name}] -> {type(post_exc).__name__}: {post_exc}")
                            continue
                        posted_tables = posted.find_all("table")
                        posted_table = max(
                            posted_tables,
                            key=lambda t: sum(
                                1 for a in t.find_all("a")
                                if jra_action_url(a, f"https://{host}/JRADB/accessS.html?CNAME={cname}", "accessU.html")
                            ),
                            default=None,
                        )
                        if posted_table is not None and any(
                            jra_action_url(a, f"https://{host}/JRADB/accessS.html?CNAME={cname}", "accessU.html")
                            for a in posted_table.find_all("a")
                        ):
                            url, soup, table = (
                                f"https://{host}/JRADB/accessS.html?CNAME={cname}",
                                posted, posted_table,
                            )
                            break
                    if table is not None:
                        break
                continue
            candidate_tables = candidate_soup.find_all("table")
            candidate_table = max(
                candidate_tables,
                key=lambda t: sum(
                    1 for a in t.find_all("a")
                    if jra_action_url(a, candidate_url, "accessU.html")
                ),
                default=None,
            )
            if candidate_table is not None and any(
                jra_action_url(a, candidate_url, "accessU.html")
                for a in candidate_table.find_all("a")
            ):
                url, soup, table = candidate_url, candidate_soup, candidate_table
                break
            # JRA's doAction links may require form POST rather than query GET.
            if cname:
                for field_name in ("cname", "CNAME"):
                    attempted.append(f"POST https://{host}/JRADB/accessS.html [{field_name}]")
                    try:
                        posted = self.post_endpoint_soup("accessS.html", cname, host, field_name)
                    except requests.RequestException:
                        continue
                    posted_tables = posted.find_all("table")
                    posted_table = max(
                        posted_tables,
                        key=lambda t: sum(
                            1 for a in t.find_all("a")
                            if jra_action_url(a, f"https://{host}/JRADB/accessS.html?CNAME={cname}", "accessU.html")
                        ),
                        default=None,
                    )
                    if posted_table is not None and any(
                        jra_action_url(a, f"https://{host}/JRADB/accessS.html?CNAME={cname}", "accessU.html")
                        for a in posted_table.find_all("a")
                    ):
                        url, soup, table = (
                            f"https://{host}/JRADB/accessS.html?CNAME={cname}",
                            posted, posted_table,
                        )
                        break
                if table is not None:
                    break
        if table is None or soup is None:
            raise RuntimeError(
                f"No result rows with JRA horse links found; attempted={attempted}; "
                f"last_title={soup.title.get_text(' ', strip=True) if soup and soup.title else ''}"
            )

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
            link = next(
                (a for a in row.find_all("a")
                 if jra_action_url(a, url, "accessU.html")),
                None,
            )
            if not link:
                continue
            profile_url = jra_action_url(link, url, "accessU.html")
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
        race_number = None
        for image in soup.find_all("img"):
            image_label = str(image.get("alt") or "").strip()
            number_match = re.search(r"(\d{1,2})\s*レース", image_label)
            if number_match:
                race_number = int(number_match.group(1))
                break
        if race_number is None:
            number_match = re.search(r"(?<![0-9])(\d{1,2})\s*(?:レース|R)(?![0-9])", page_text)
            if number_match:
                race_number = int(number_match.group(1))
        return {
            "url": url,
            "title": soup.title.get_text(" ", strip=True) if soup.title else "",
            "race_number": race_number,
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
        soup = None
        history_table = None
        attempted = []
        for host in hosts:
            candidate_url = parsed._replace(netloc=host).geturl()
            attempted.append(candidate_url)
            try:
                candidate_soup = self.get_soup(candidate_url)
            except requests.RequestException as exc:
                attempted.append(f"{candidate_url} -> {type(exc).__name__}: {exc}")
                continue
            candidate_table = next((
                table for table in candidate_soup.find_all("table")
                if table.find("tr")
                and "年月日" in table.find("tr").get_text(" ", strip=True)
            ), None)
            if candidate_table is not None:
                profile_url, soup, history_table = candidate_url, candidate_soup, candidate_table
                break
            attempted.append(f"{candidate_url} -> horse history table not found")
        if history_table is None or soup is None:
            raise RuntimeError(
                f"JRA horse history table not found: {profile_url}; attempted={attempted}"
            )
        history = []
        for row in history_table.find_all("tr")[1:]:
            cells = row.find_all(["th", "td"])
            if len(cells) < 2:
                continue
            text = cells[0].get_text(" ", strip=True)
            if not re.search(r"20\d{2}年", text):
                continue
            result_url = next(
                (jra_action_url(link, profile_url, "accessS.html")
                 for link in row.find_all("a")
                 if jra_action_url(link, profile_url, "accessS.html")),
                None,
            )
            history.append({
                "race_summary": text,
                "result_summary": cells[1].get_text(" ", strip=True),
                "race_result_url": result_url,
            })
            if len(history) >= limit:
                break
        # JRA's current horse profile uses the generic h1 "競走馬情報".
        # The actual Japanese horse name is the direct text in .bameiSection;
        # the nested span contains only its romanized name.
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
        # Current www.jra.go.jp profile markup no longer exposes .bameiSection.
        # Its h1 is rendered as "競走馬情報テンダネスTenderness（JPN）".
        # Recover only the Japanese horse-name token; never infer it from URL IDs.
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
            "url": profile_url,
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
