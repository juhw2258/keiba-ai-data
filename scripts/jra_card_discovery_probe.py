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
    report={"generated_at":datetime.now(timezone.utc).isoformat(),"source":"JRA official pages","pages":[],"post_tests":[],"script_samples":[],"errors":[]}
    for url in urls:
      try:
        report["pages"].append(inspect(s,url))
      except Exception as e:
        report["errors"].append({"url":url,"error":str(e)})
    # Inspect the official JavaScript that implements JRA's form navigation.
    for js_url in [
      "https://sp.jra.jp/JRADB/js/common2.js?version=2022",
      "https://www.jra.go.jp/keiba/common/js/calendar_day.js?version=2025",
    ]:
      try:
        jr=s.get(js_url,timeout=(10,25)); jr.raise_for_status()
        body=jr.text
        snippets=[]
        for pat in ("function doAction","doAction =","CNAME","EXPIRE"):
          m=re.search(re.escape(pat),body)
          if m: snippets.append({"pattern":pat,"excerpt":body[max(0,m.start()-500):min(len(body),m.end()+1200)]})
        report["script_samples"].append({"url":js_url,"status":jr.status_code,"length":len(body),"snippets":snippets})
      except Exception as e:
        report["errors"].append({"url":js_url,"error":str(e)})

    # Test the public form action used by JRA's official race-card menu.
    for cname in ("sw01dli00/80","pw01dli00/F3"):
      try:
        ps=requests.Session(); ps.headers.update(HEADERS)
        start="https://sp.jra.jp/" if cname.startswith("sw") else "https://www.jra.go.jp/keiba/calendar2026/2026/12/1226.html"
        ps.get(start,timeout=(10,25))
        target=("https://sp.jra.jp/JRADB/accessD.html" if cname.startswith("sw") else "https://www.jra.go.jp/JRADB/accessD.html")
        resp=ps.post(target,data={"cname":cname},timeout=(10,25))
        resp.raise_for_status()
        resp.encoding=resp.apparent_encoding or "utf-8"
        psoup=BeautifulSoup(resp.text,"html.parser")
        matches=[]
        for tag in psoup.find_all(True):
          blob=" ".join([tag.get("href",""),tag.get("onclick",""),tag.get_text(" ",strip=True)[:80]])
          if "accessD" in blob or re.search(r"\b(?:[1-9]|1[0-2])R\b",blob):
            matches.append({"tag":tag.name,"text":tag.get_text(" ",strip=True)[:120],"href":tag.get("href",""),"onclick":tag.get("onclick","")})
        report["post_tests"].append({"cname":cname,"status":resp.status_code,"url":resp.url,"title":psoup.title.get_text(" ",strip=True) if psoup.title else "","text_sample":psoup.get_text(" ",strip=True)[:1600],"matches":matches[:100]})
      except Exception as e:
        report["post_tests"].append({"cname":cname,"error":str(e)})

    # Follow JRA's own navigation: top menu -> meeting -> race.
    try:
      nav=requests.Session(); nav.headers.update(HEADERS)
      nav.get("https://sp.jra.jp/",timeout=(10,25))
      base="https://sp.jra.jp/JRADB/accessD.html"
      first=nav.post(base,data={"cname":"sw01dli00/80"},timeout=(10,25))
      first.raise_for_status(); first.encoding=first.apparent_encoding or "utf-8"
      first_soup=BeautifulSoup(first.text,"html.parser")
      meeting_links=[]
      for tag in first_soup.find_all(["a","area"]):
        onclick=tag.get("onclick","")
        m=re.search(r"doAction\(\s*'(/JRADB/accessD\.html)'\s*,\s*'([^']+)'",onclick)
        if m and "drl" in m.group(2):
          meeting_links.append({"label":tag.get_text(" ",strip=True),"cname":m.group(2)})
      report["navigation_test"]={"menu_title":first_soup.title.get_text(" ",strip=True) if first_soup.title else "","meeting_links":meeting_links,"meeting_pages":[]}
      if meeting_links:
        ml=meeting_links[0]
        mr=nav.post(base,data={"cname":ml["cname"]},timeout=(10,25))
        mr.raise_for_status(); mr.encoding=mr.apparent_encoding or "utf-8"
        ms=BeautifulSoup(mr.text,"html.parser")
        race_links=[]
        for tag in ms.find_all(["a","area"]):
          onclick=tag.get("onclick","")
          href=tag.get("href","")
          m=re.search(r"doAction\(\s*'(/JRADB/accessD\.html)'\s*,\s*'([^']+)'",onclick)
          cname=m.group(2) if m else None
          if not cname:
            hm=re.search(r"CNAME=([^&]+)",href)
            if hm: cname=hm.group(1)
          if cname and "dde" in cname:
            race_links.append({"label":tag.get_text(" ",strip=True),"cname":cname})
        report["navigation_test"]["meeting_pages"].append({"label":ml["label"],"cname":ml["cname"],"title":ms.title.get_text(" ",strip=True) if ms.title else "","race_link_count":len(race_links),"race_links":race_links[:30]})
        if race_links:
          rr=nav.post(base,data={"cname":race_links[0]["cname"]},timeout=(10,25))
          rr.raise_for_status(); rr.encoding=rr.apparent_encoding or "utf-8"
          rs=BeautifulSoup(rr.text,"html.parser")
          profile_links=[{"name":a.get_text(" ",strip=True),"href":a.get("href","")} for a in rs.find_all("a") if "accessU.html" in a.get("href","")]; table_rows=[]
          for ti,table in enumerate(rs.find_all("table")):
            rows=[]
            for tr in table.find_all("tr")[:30]:
              cells=[x.get_text(" ",strip=True)[:120] for x in tr.find_all(["th","td"])]
              links=[{"name":a.get_text(" ",strip=True),"href":a.get("href","")} for a in tr.find_all("a") if "accessU.html" in a.get("href","")]
              if cells or links: rows.append({"cells":cells,"profile_links":links})
            table_rows.append({"table_index":ti,"rows":rows})
          report["navigation_test"]["sample_race_page"]={"label":race_links[0]["label"],"cname":race_links[0]["cname"],"title":rs.title.get_text(" ",strip=True) if rs.title else "","text_sample":rs.get_text(" ",strip=True)[:1000],"tables":len(rs.find_all("table")),"horse_profile_link_count":len(profile_links),"horse_profile_links":profile_links[:25],"table_rows":table_rows}
    except Exception as e:
      report["navigation_test_error"]=str(e)

    Path("jra_card_discovery.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"pages":[{"url":p["url"],"status":p["status"],"title":p["title"],"found_count":len(p["found"]),"accessD_mentions":p["html_mentions_accessD"],"cname_mentions":p["html_mentions_CNAME"],"forms":p["forms"],"found":p["found"][:35],"scripts":p["scripts"][:25]} for p in report["pages"]],"post_tests":report["post_tests"],"script_samples":report["script_samples"],"navigation_test":report.get("navigation_test"),"navigation_test_error":report.get("navigation_test_error"),"errors":report["errors"]},ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
