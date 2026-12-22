#!/usr/bin/env python3
"""Probe the exact official JRA entry-list menu POST and its race-card links."""
import json
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jra_client import JRAClient
from jra_week_collector import cname_from_tag, meeting_from_cname, race_number_from_cname

client = JRAClient(delay_seconds=0.5, cache_dir=".cache/jra-menu-probe")
menu_cname = "sw01dli00/80"
page = client.post_cname(menu_cname)
meeting_cnames = sorted({
    value for value in (cname_from_tag(tag) for tag in page.find_all(True))
    if value and value.startswith(("sw01drl", "pw01drl"))
})
meetings = []
for cname in meeting_cnames:
    meeting = meeting_from_cname(cname)
    if not meeting:
        continue
    selector = client.post_cname(cname)
    race_cnames = sorted({
        value for value in (cname_from_tag(tag) for tag in selector.find_all(True))
        if value and race_number_from_cname(value) is not None
    })
    meetings.append({
        "cname": cname,
        "date": meeting["date"],
        "venue": meeting["label"],
        "race_count": len(race_cnames),
        "race_numbers": sorted({race_number_from_cname(x) for x in race_cnames}),
    })

result = {
    "source": "JRA official smartphone menu",
    "menu_cname": menu_cname,
    "meeting_count": len(meetings),
    "meetings": meetings,
    "network_requests": client.network_requests,
    "cache_hits": client.cache_hits,
}
print(json.dumps(result, ensure_ascii=False, indent=2))
if not meetings:
    raise SystemExit("JRA menu POST returned no meeting CNAMEs")
if not any(x["race_count"] > 0 for x in meetings):
    raise SystemExit("JRA meeting selectors returned no race-card CNAMEs")
