#!/usr/bin/env python3
"""Probe official JRA menu and current race-card hosts for CNAME discovery (connectivity check)."""
import re
import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
      "Mobile/15E148 Safari/604.1")
s = requests.Session()
s.headers.update({
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "ja,en-US;q=0.8,en;q=0.6",
})
home = s.get("https://sp.jra.jp/", timeout=20)
print({"probe":"sp_home","status":home.status_code,"final_url":home.url,"cookies":len(s.cookies)})
s.headers["Referer"] = home.url
tests = [
    ("sp_menu","https://sp.jra.jp/JRADB/accessD.html?CNAME=sw01dli00%2F80"),
    ("sp_public_menu","https://sp.jra.jp/JRADB/accessD.html?CNAME=pw01dli00%2FF3"),
    ("app_public_menu","https://app.jra.jp/JRADB/accessD.html?CNAME=pw01dli00%2FF3"),
    ("www_public_menu","https://www.jra.go.jp/JRADB/accessD.html?CNAME=pw01dli00%2FF3"),
    ("www_legacy_menu","https://www.jra.go.jp/JRADB/accessD.html?CNAME=sw01dli00%2F80"),
    ("app_menu","https://app.jra.jp/JRADB/accessD.html?CNAME=sw01dli00%2F80"),
    ("sp_nakayama","https://sp.jra.jp/JRADB/accessD.html?CNAME=sw01dde1006202605060120261220%2FDC"),
    ("app_nakayama","https://app.jra.jp/JRADB/accessD.html?CNAME=sw01dde1006202605060120261220%2FDC"),
    ("app_hanshin","https://app.jra.jp/JRADB/accessD.html?CNAME=sw01dde0109202605060120261220%2FBA"),
    ("app_chukyo","https://app.jra.jp/JRADB/accessD.html?CNAME=sw01dde1007202604060120261220%2FF5"),
    ("sp_hanshin","https://sp.jra.jp/JRADB/accessD.html?CNAME=sw01dde0109202605060120261220%2FDB"),
    ("sp_chukyo","https://sp.jra.jp/JRADB/accessD.html?CNAME=sw01dde0107202604060120261220%2F16"),
]

calendar_url = "https://jra.jp/keiba/calendar2026/2026/12/20.html"
try:
    cal = s.get(calendar_url, timeout=20)
    soup = BeautifulSoup(cal.text, "html.parser")
    links = []
    for tag in soup.find_all(["a", "area"]):
        href = tag.get("href", "")
        onclick = tag.get("onclick", "")
        if "accessD" in href or "accessD" in onclick or "CNAME=" in href:
            links.append({"text": tag.get_text(" ", strip=True), "href": href, "onclick": onclick})
    print({"probe":"calendar_links","status":cal.status_code,"url":cal.url,"links":links[:30]})
except Exception as e:
    print({"probe":"calendar_links","error":str(e)})


post_tests = [
    ("sp_post_cname","https://sp.jra.jp/JRADB/accessD.html",{"cname":"pw01dli00/F3"}),
    ("sp_post_CNAME","https://sp.jra.jp/JRADB/accessD.html",{"CNAME":"pw01dli00/F3"}),
    ("app_post_cname","https://app.jra.jp/JRADB/accessD.html",{"cname":"pw01dli00/F3"}),
    ("app_post_CNAME","https://app.jra.jp/JRADB/accessD.html",{"CNAME":"pw01dli00/F3"}),
]
for name,url,data in post_tests:
    try:
        r=s.post(url,data=data,timeout=20)
        soup=BeautifulSoup(r.text,"html.parser")
        cnames=sorted(set(re.findall(r"(?:sw|pw)01dd[de][A-Za-z0-9/]+",r.text)))
        print({"probe":name,"status":r.status_code,"final_url":r.url,
               "title":soup.title.get_text(" ",strip=True) if soup.title else "",
               "has_entries":"accessU.html" in r.text,"cnames":cnames[:20],
               "page_hint":soup.get_text(" ",strip=True)[:220]})
    except Exception as e:
        print({"probe":name,"error":str(e)})

for name,url in tests:
    try:
        r=s.get(url,timeout=20)
        soup=BeautifulSoup(r.text,"html.parser")
        page_text=soup.get_text(" ",strip=True)
        cnames=sorted(set(re.findall(r"sw01dd[de][A-Za-z0-9/]+",r.text)))
        print({"probe":name,"status":r.status_code,"final_url":r.url,"content_type":r.headers.get("Content-Type"),"encoding":r.encoding,"apparent_encoding":r.apparent_encoding,"meta_charset":(soup.find("meta",attrs={"charset":True}) or {}).get("charset"),
               "title":soup.title.get_text(" ",strip=True) if soup.title else "",
               "has_entries":"accessU.html" in r.text,
               "cname_count":len(cnames),"cnames":cnames[:20],
               "page_hint":page_text[:180]})
    except Exception as e:
        print({"probe":name,"error":str(e)})
