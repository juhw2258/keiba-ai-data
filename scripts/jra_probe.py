#!/usr/bin/env python3
"""Verify access to actual JRA official public pages from GitHub Actions.

Tests the official smartphone domain (sp.jra.jp), a known race result page,
a horse profile page, and the official annual results index. No bulk crawling.
"""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
import requests
from bs4 import BeautifulSoup

TESTS = [
    ("jra_smartphone_home", "https://sp.jra.jp/"),
    ("known_official_race_result",
     "https://sp.jra.jp/JRADB/accessS.html?CNAME=sw01sde1003202503050120251122%2FDD"),
    ("official_horse_profile",
     "https://sp.jra.jp/JRADB/accessU.html?CNAME=sj01ude101988104366%2FCE"),
    ("official_annual_results_index",
     "https://www.jra.go.jp/datafile/seiseki/report/2025.html"),
]
HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
}

def main() -> None:
    session = requests.Session()
    session.headers.update(HEADERS)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official domains listed in JRA site terms",
        "steps": [],
    }
    for name, url in TESTS:
        try:
            response = session.get(url, timeout=(10, 25))
            response.encoding = response.apparent_encoding or "utf-8"
            soup = BeautifulSoup(response.text, "html.parser")
            report["steps"].append({
                "step": name,
                "http_status": response.status_code,
                "final_url": response.url,
                "title": soup.title.get_text(" ", strip=True) if soup.title else "",
                "bytes": len(response.content),
                "tables_found": len(soup.find_all("table")),
                "has_race_result_text": "レース結果" in soup.get_text(" ", strip=True),
                "has_known_horse_name": "ウィングブルー" in soup.get_text(" ", strip=True),
                "text_sample": soup.get_text(" ", strip=True)[:900],
            })
        except Exception as exc:
            report["steps"].append({"step": name, "error": f"{type(exc).__name__}: {exc}"})
    Path("jra_probe.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
