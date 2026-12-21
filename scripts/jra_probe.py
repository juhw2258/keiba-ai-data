#!/usr/bin/env python3
"""Probe JRA official English race-result pages from GitHub Actions."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
import requests
from bs4 import BeautifulSoup

TESTS = [
    ("jra_english_home", "https://jra.jp/JRAEN/AP/common/main"),
    ("known_official_english_result",
     "https://jra.jp/JRAEN/AP/kaisai/running?raceHi=07&raceJoCd=05&raceKai=02&raceNo=11&raceYmd=20240511"),
    ("jra_public_faq", "https://jra.jp/faq/pop02/1_6.html"),
]
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; keiba-ai-data/0.1; official JRA public page test)",
    "Accept": "text/html,application/xhtml+xml",
}

def main() -> None:
    session = requests.Session()
    session.headers.update(HEADERS)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official domains only",
        "steps": [],
    }
    for name, url in TESTS:
        try:
            response = session.get(url, timeout=(10, 20))
            response.raise_for_status()
            response.encoding = response.apparent_encoding or "utf-8"
            soup = BeautifulSoup(response.text, "html.parser")
            report["steps"].append({
                "step": name,
                "status": response.status_code,
                "final_url": response.url,
                "title": soup.title.get_text(" ", strip=True) if soup.title else "",
                "bytes": len(response.content),
                "tables_found": len(soup.find_all("table")),
                "text_sample": soup.get_text(" ", strip=True)[:2200],
                "links": [
                    {"label": a.get_text(" ", strip=True), "url": a.get("href")}
                    for a in soup.select("a[href]")[:30]
                ],
                "iframes": [x.get("src") for x in soup.select("iframe[src]")],
                "scripts": [x.get("src") for x in soup.select("script[src]")[:30]],
            })
        except Exception as exc:
            report["steps"].append({"step": name, "error": f"{type(exc).__name__}: {exc}"})
    Path("jra_probe.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
