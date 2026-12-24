#!/usr/bin/env python3
"""Build Stage 2 target-runner input directly from JRA official race-card history.

This adapter does not call, read, or reuse Stage 1 ability scores or rankings.
It only reshapes the JRA collector's verified target runners and their latest
four official starts for the categorical opponent-level evaluator.
"""
from __future__ import annotations
import argparse, json, re
from pathlib import Path
from urllib.parse import urlparse, parse_qs

def is_jra_result_url(value):
    url = str(value or "").strip()
    parsed = urlparse(url)
    return (parsed.scheme == "https"
            and parsed.hostname in {"app.jra.jp", "www.jra.go.jp", "sp.jra.jp"}
            and parsed.path.endswith("/JRADB/accessS.html")
            and bool(parse_qs(parsed.query).get("CNAME")))

def build(source):
    race = source.get("race") or {}
    runners = race.get("runners") or []
    if not runners:
        raise SystemExit("JRA公式出馬表から対象レースの出走馬を取得できません")
    horses = []
    for runner in runners:
        number, name = runner.get("horse_number"), str(runner.get("horse_name") or "").strip()
        if number is None or not name:
            raise SystemExit(f"出走馬の馬番・馬名が不足: {runner}")
        histories = []
        seen = set()
        for row in runner.get("recent_history") or []:
            url = row.get("race_result_url") or row.get("url")
            if not is_jra_result_url(url):
                continue
            summary = str(row.get("race_summary") or "")
            date_match = re.search(r"(20\\d{2})年\\s*(\\d{1,2})月\\s*(\\d{1,2})日", summary)
            if not date_match:
                continue
            key = parse_qs(urlparse(url).query).get("CNAME", [""])[0]
            if key in seen:
                continue
            seen.add(key)
            histories.append({
                "race_summary": summary,
                "race_url": url,
                "result_summary": row.get("result_summary", ""),
            })
            if len(histories) == 4:
                break
        horses.append({"horse_number": int(number), "horse_name": name, "past_runs": histories})
    horses.sort(key=lambda x: x["horse_number"])
    return {"races": [{
        "date": source.get("requested_date"),
        "venue": race.get("venue"),
        "race_number": race.get("race_number"),
        "race_title": race.get("race_title"),
        "runner_count": len(horses),
        "ranking": horses,
    }]}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--source", required=True)
    p.add_argument("--output", required=True)
    a=p.parse_args()
    source=json.loads(Path(a.source).read_text(encoding="utf-8"))
    result=build(source)
    Path(a.output).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"target_runners":len(result["races"][0]["ranking"]),
      "past_runs":sum(len(h["past_runs"]) for h in result["races"][0]["ranking"]),
      "stage1_ranking_used":False,"output":a.output},ensure_ascii=False))
if __name__=="__main__": main()
