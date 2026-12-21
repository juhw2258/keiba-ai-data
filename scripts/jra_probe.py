#!/usr/bin/env python3
"""Probe GET access to JRA's official monthly index and a public result page."""
from __future__ import annotations
import json
import re
from datetime import datetime, timezone
from pathlib import Path
import requests
from bs4 import BeautifulSoup

BASE = "https://www.jra.go.jp"
ACCESS = BASE + "/JRADB/accessS.html"
SENTINEL = "pw01skl00999999/B3"
SAMPLE_RESULT = (
    BASE + "/JRADB/accessS.html?"
    "CNAME=pw01sde1001202601010720260725%2FD4"
)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; keiba-ai-data/0.1; JRA official public-page probe)",
    "Accept": "text/html,application/xhtml+xml",
}

def fetch(session: requests.Session, url: str) -> tuple[requests.Response, BeautifulSoup]:
    response = session.get(url, timeout=(10, 20))
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "shift_jis"
    return response, BeautifulSoup(response.text, "html.parser")

def main() -> None:
    session = requests.Session()
    session.headers.update(HEADERS)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official website only",
        "steps": [],
    }
    tests = [
        ("official_month_code_table", ACCESS + "?CNAME=" + requests.utils.quote(SENTINEL, safe="")),
        ("known_official_race_result", SAMPLE_RESULT),
    ]
    for name, url in tests:
        try:
            response, soup = fetch(session, url)
            text = response.text
            matches = re.findall(
                r"""objParam\s*\[\s*["'](\d{6})["']\s*\]\s*=\s*["']([^"']+)["']""",
                text,
            )
            links = []
            for a in soup.select("a[href]"):
                href = requests.compat.urljoin(response.url, a.get("href", ""))
                if "JRADB/accessS.html?CNAME=pw01sde" in href:
                    links.append({"label": a.get_text(" ", strip=True), "url": href})
            report["steps"].append({
                "step": name,
                "status": response.status_code,
                "final_url": response.url,
                "title": soup.title.get_text(" ", strip=True) if soup.title else "",
                "bytes": len(response.content),
                "month_codes_found": len(matches),
                "race_result_links_found": len(links),
                "sample_links": links[:8],
                "text_sample": soup.get_text(" ", strip=True)[:1200],
            })
        except Exception as exc:
            report["steps"].append({"step": name, "error": f"{type(exc).__name__}: {exc}"})
    Path("jra_probe.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
