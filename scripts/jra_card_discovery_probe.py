#!/usr/bin/env python3
"""Probe JRA official pages for discoverable race-card links and date navigation."""
from __future__ import annotations
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
}

def inspect(session, url):
    r=session.get(url,timeout=(10,25))
    r.raise_for_status()
    r.encoding=r.apparent_encoding or "utf-8"
    soup=BeautifulSoup(r.text,"html.parser")
    found=[]
    for tag in soup.find_all(True):
        href=tag.get("href","")
        onclick=tag.get("onclick","")
        action=tag.get("action","")
        blob=" ".join([href,onclick,action])
        if any(x in blob.lower() for x in ("accessd.html","cname=","出馬表","racecard","race_card")):
            found.append({
                "tag":tag.name,
                "text":tag.get_text(" ",strip=True)[:160],
                "href":href,
                "onclick":onclick,
                "action":action,
            })
    return {
        "url":url,
        "status":r.status_code,
        "title":soup.title.get_text(" ",strip=True) if soup.title else "",
        "found":found[:300],
        "forms":[{"action":f.get("action",""),"method":f.get("method",""),"inputs":[{"name":i.get("name"),"value":i.get("value")} for i in f.find_all("input")]} for f in soup.find_all("form")],
        "scripts":[urljoin(url,s.get("src")) for s in soup.find_all("script",src=True)],
        "html_mentions_accessD":len(re.findall("accessD",r.text,re.I)),
        "html_mentions_CNAME":len(re.findall("CNAME",r.text,re.I)),
    }

def main():
    s=requests.Session()
    s.headers.update(HEADERS)
    urls=[
      "https://sp.jra.jp/",
      "https://sp.jra.jp/JRADB/accessD.html",
      "https://www.jra.go.jp/keiba/calendar2026/2026/12/1226.html",
      "https://www.jra.go.jp/keiba/calendar2026/2026/12/1227.html",
    ]
    report={"generated_at":datetime.now(timezone.utc).isoformat(),"source":"JRA official pages","pages":[],"errors":[]}
    for url in urls:
      try:
        report["pages"].append(inspect(s,url))
      except Exception as e:
        report["errors"].append({"url":url,"error":str(e)})
    Path("jra_card_discovery.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"pages":[{"url":p["url"],"status":p["status"],"title":p["title"],"found_count":len(p["found"]),"accessD_mentions":p["html_mentions_accessD"],"cname_mentions":p["html_mentions_CNAME"],"forms":p["forms"],"found":p["found"][:35],"scripts":p["scripts"][:25]} for p in report["pages"]],"errors":report["errors"]},ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
