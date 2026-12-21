#!/usr/bin/env python3
"""Inspect publicly reachable JRA official pages without bulk crawling.

This is a discovery/diagnostic step, not a race-data importer. It records
official-page links and form metadata so the next importer can use verified
JRA navigation rather than guessed endpoints.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE_URLS = [
    "https://www.jra.go.jp/",
    "https://www.jra.go.jp/keiba/",
    "https://www.jra.go.jp/datafile/seiseki/",
    "https://www.jra.go.jp/faq/pop02/1_6.html",
]
ALLOWED_HOSTS = {"www.jra.go.jp", "jra.jp", "own.jra.jp"}
KEYWORDS = ("race", "result", "shutuba", "horse", "JRADB", "seiseki", "access")

def inspect(url: str, session: requests.Session) -> dict:
    response = session.get(url, timeout=25)
    response.raise_for_status()
    soup = BeautifulSoup(response.content, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    links = []
    for anchor in soup.select("a[href]"):
        href = urljoin(response.url, anchor.get("href", ""))
        parsed = urlparse(href)
        label = anchor.get_text(" ", strip=True)
        if parsed.scheme not in ("http", "https") or parsed.hostname not in ALLOWED_HOSTS:
            continue
        if any(word.lower() in (href + " " + label).lower() for word in KEYWORDS):
            links.append({"label": label[:160], "url": href})
    forms = []
    for form in soup.find_all("form"):
        forms.append({
            "action": urljoin(response.url, form.get("action", "")),
            "method": (form.get("method") or "get").lower(),
            "inputs": [
                {"name": item.get("name"), "type": item.get("type", "text")}
                for item in form.find_all(["input", "select"])
                if item.get("name")
            ],
        })
    # Preserve unique URLs while keeping source order.
    unique = {item["url"]: item for item in links}
    return {
        "requested_url": url,
        "final_url": response.url,
        "status": response.status_code,
        "title": title,
        "content_type": response.headers.get("content-type", ""),
        "bytes": len(response.content),
        "links": list(unique.values())[:250],
        "forms": forms,
        "jr ad b_tokens_found": bool(re.search(r"JRADB|pw01", response.text, re.I)),
    }

def main() -> None:
    session = requests.Session()
    session.headers.update({
        "User-Agent": "keiba-ai-data/0.1 (public JRA page inspection; low request rate)",
        "Accept": "text/html,application/xhtml+xml",
    })
    results = []
    for index, url in enumerate(BASE_URLS):
        try:
            results.append(inspect(url, session))
        except Exception as exc:  # record failures for diagnosis, do not hide them
            results.append({"requested_url": url, "error": f"{type(exc).__name__}: {exc}"})
        if index + 1 < len(BASE_URLS):
            time.sleep(2)
    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "purpose": "JRA official source discovery only; no third-party racing sites",
        "pages": results,
    }
    Path("jra_probe.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(output, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
