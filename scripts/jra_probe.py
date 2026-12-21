#!/usr/bin/env python3
"""Discover JRA's official monthly results index and one result page.

Only JRA-owned pages are requested. This is a low-volume verification probe,
not a full historical crawler.
"""
from __future__ import annotations
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

BASE = "https://www.jra.go.jp"
ACCESS = BASE + "/JRADB/accessS.html"
SENTINEL = "pw01skl00999999/B3"
HEADERS = {
    "User-Agent": "keiba-ai-data/0.1 (JRA official public-page probe)",
    "Accept": "text/html,application/xhtml+xml",
}

def post_cname(session: requests.Session, cname: str) -> requests.Response:
    response = session.post(ACCESS, data={"cname": cname}, timeout=(10, 20))
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "shift_jis"
    return response

def main() -> None:
    session = requests.Session()
    session.headers.update(HEADERS)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official website only",
        "steps": [],
    }
    try:
        token_page = post_cname(session, SENTINEL)
        token_html = token_page.text
        matches = re.findall(
            r"""objParam\s*\[\s*["'](\d{6})["']\s*\]\s*=\s*["']([^"']+)["']""",
            token_html,
        )
        month_codes = dict(matches)
        token_soup = BeautifulSoup(token_html, "html.parser")
        report["steps"].append({
            "step": "official_month_code_table",
            "status": token_page.status_code,
            "final_url": token_page.url,
            "title": token_soup.title.get_text(" ", strip=True) if token_soup.title else "",
            "month_codes_found": len(month_codes),
            "sample_months": list(month_codes.items())[:8],
        })
        if not month_codes:
            raise RuntimeError("JRA month-code table was not found in the official response")

        now = datetime.now()
        wanted = now.strftime("%Y%m")
        month = wanted if wanted in month_codes else sorted(month_codes)[-1]
        month_cname = f"pw01skl10{month}/{month_codes[month]}"
        time.sleep(1)
        month_page = post_cname(session, month_cname)
        soup = BeautifulSoup(month_page.text, "html.parser")
        race_links = []
        for a in soup.select("a[href]"):
            href = urljoin(month_page.url, a.get("href", ""))
            if "JRADB/accessS.html?CNAME=pw01sde" in href:
                race_links.append({"label": a.get_text(" ", strip=True), "url": href})
        seen = set()
        race_links = [x for x in race_links if not (x["url"] in seen or seen.add(x["url"]))]
        report["steps"].append({
            "step": "official_monthly_results_index",
            "month": month,
            "status": month_page.status_code,
            "final_url": month_page.url,
            "title": soup.title.get_text(" ", strip=True) if soup.title else "",
            "race_result_links_found": len(race_links),
            "sample_race_links": race_links[:10],
        })

        if race_links:
            time.sleep(1)
            result_response = session.get(race_links[0]["url"], timeout=(10, 20))
            result_response.raise_for_status()
            result_response.encoding = result_response.apparent_encoding or "shift_jis"
            result_soup = BeautifulSoup(result_response.text, "html.parser")
            report["steps"].append({
                "step": "one_official_race_result_page",
                "status": result_response.status_code,
                "final_url": result_response.url,
                "title": result_soup.title.get_text(" ", strip=True) if result_soup.title else "",
                "tables_found": len(result_soup.find_all("table")),
                "horse_names_detected": sum(
                    1 for a in result_soup.select("a[href]") if a.get_text(" ", strip=True)
                ),
                "text_sample": result_soup.get_text(" ", strip=True)[:1800],
            })
        else:
            report["steps"].append({
                "step": "one_official_race_result_page",
                "status": "not_run",
                "reason": "No race-result links were found on the monthly index",
            })
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"

    Path("jra_probe.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
