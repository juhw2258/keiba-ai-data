#!/usr/bin/env python3
"""Inspect real JRA race-result and horse-profile navigation."""
from __future__ import annotations
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

RACE_URL = "https://sp.jra.jp/JRADB/accessS.html?CNAME=sw01sde1003202503050120251122%2FDD"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
}

def main() -> None:
    s=requests.Session()
    s.headers.update(HEADERS)
    report={"generated_at":datetime.now(timezone.utc).isoformat(),"source":"JRA official smartphone site","race_url":RACE_URL}
    race=s.get(RACE_URL,timeout=(10,25))
    race.raise_for_status()
    race.encoding=race.apparent_encoding or "utf-8"
    soup=BeautifulSoup(race.text,"html.parser")
    report["race"]={
        "status":race.status_code,
        "title":soup.title.get_text(" ",strip=True) if soup.title else "",
        "tables":[
            [[cell.get_text(" ",strip=True) for cell in row.find_all(["th","td"])]
             for row in table.find_all("tr")[:8]]
            for table in soup.find_all("table")[:6]
        ],
        "horse_profile_actions":[],
    }
    candidates=[]
    for tag in soup.find_all(["a","area","button"]):
        href=tag.get("href","")
        onclick=tag.get("onclick","")
        blob=href+" "+onclick
        if "accessU" in blob or "sj01ude" in blob:
            candidates.append({"label":tag.get_text(" ",strip=True),"href":href,"onclick":onclick})
    # Include elements whose JS handlers contain a horse profile identifier.
    for tag in soup.find_all(True):
        onclick=tag.get("onclick","")
        if "sj01ude" in onclick:
            candidates.append({"label":tag.get_text(" ",strip=True)[:100],"href":tag.get("href",""),"onclick":onclick})
    seen=set()
    candidates=[x for x in candidates if not ((x["href"],x["onclick"]) in seen or seen.add((x["href"],x["onclick"])))]
    report["race"]["horse_profile_actions"]=candidates[:30]

    profile_url=None
    for x in candidates:
        m=re.search(r"(?:CNAME=|accessU\.html['\", ]+)(sj01ude[^&'\" )]+)",x["href"]+" "+x["onclick"])
        if m:
            profile_url="https://sp.jra.jp/JRADB/accessU.html?CNAME="+requests.utils.quote(m.group(1),safe="/")
            break
    if profile_url:
        time.sleep(1)
        pr=s.get(profile_url,timeout=(10,25))
        pr.raise_for_status()
        pr.encoding=pr.apparent_encoding or "utf-8"
        ps=BeautifulSoup(pr.text,"html.parser")
        report["horse_profile"]={
            "url":profile_url,
            "status":pr.status_code,
            "title":ps.title.get_text(" ",strip=True) if ps.title else "",
            "tables":[
                [[cell.get_text(" ",strip=True) for cell in row.find_all(["th","td"])]
                 for row in table.find_all("tr")[:15]]
                for table in ps.find_all("table")[:12]
            ],
            "race_history_actions":[
                {"label":tag.get_text(" ",strip=True)[:100],"href":tag.get("href",""),"onclick":tag.get("onclick","")}
                for tag in ps.find_all(True)
                if "accessS" in (tag.get("href","")+" "+tag.get("onclick",""))
            ][:60],
            "text_sample":ps.get_text(" ",strip=True)[-2500:],
        }
    else:
        report["horse_profile"]={"status":"not_found","reason":"No horse profile CNAME was found in race-result page elements"}
    Path("jra_probe.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
