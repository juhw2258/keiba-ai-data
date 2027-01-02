from __future__ import annotations
import argparse, csv, hashlib, json, re, time, unicodedata, threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher
from collections import defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
import requests
from bs4 import BeautifulSoup
from .qualitative import assess as assess_qualitative

BASE="https://www.keiba.go.jp"
HEADERS={"User-Agent":"Mozilla/5.0 (compatible; OiStage2Research/1.0)"}
GRADES=("最上位","かなり高い","高い","標準","低い","とても低い","評価材料不足")
NAR_TRACKS=frozenset(("帯広","門別","盛岡","水沢","浦和","船橋","大井","川崎","金沢","笠松","名古屋","園田","姫路","高知","佐賀"))

def norm(v):
    return re.sub(r"\s+"," ",unicodedata.normalize("NFKC",str(v or ""))).strip()

def parse_date(v):
    s=norm(v); m=re.search(r"(20\d{2})[年/.-](\d{1,2})[月/.-](\d{1,2})",s)
    if not m:
        short=re.search(r"(?<!\d)(\d{2})\.(\d{1,2})\.(\d{1,2})(?!\d)",s)
        if short:
            y,mo,day=(int(x) for x in short.groups())
            try: return date(2000+y,mo,day)
            except ValueError: return None
        m=re.search(r"(20\d{2})(\d{2})(\d{2})",s)
    if not m: return None
    try: return date(*(int(x) for x in m.groups()))
    except ValueError: return None

def finish_no(v):
    s=norm(v); m=re.search(r"(?<!\d)(\d{1,2})\s*着",s)
    if not m: m=re.fullmatch(r"\s*(\d{1,2})\s*",s)
    return int(m.group(1)) if m else None

def _runs(r):
    return r.get("past_runs") or r.get("recent_history") or r.get("history") or []

def _parse_rakuten_run(cell):
    dm=re.search(r"(?:20\d{2}[年/.-]\d{1,2}[月/.-]\d{1,2}|\d{2}\.\d{1,2}\.\d{1,2})",cell)
    if not dm: return None
    d=parse_date(dm.group())
    if not d: return None
    prefix=cell[:dm.start()]
    fm=re.search(r"^\s*(\d{1,2})\s+(?:良|稍|稍重|重|不(?:良)?)",prefix)
    finish=int(fm.group(1)) if fm else None
    if re.search(r"^\s*取消",prefix): finish=None
    venues=("大井","浦和","船橋","川崎","門別","帯広","盛岡","水沢","金沢","笠松","名古屋","園田","姫路","高知","佐賀")
    track=next((v for v in venues if v in prefix),"")
    dist=re.search(r"(?:内|外)?\s*(\d{3,4})\s*(?:右|左)?\s*ダ",cell)
    if not dist: dist=re.search(r"(\d{3,4})\s*m",cell,re.I)
    field=re.search(r"(\d{1,2})\s*頭",prefix)
    if not track or not field: return None
    after=cell[dm.end():]
    race_name=""
    for line in after.splitlines():
        line=norm(line)
        if line and not re.search(r"\d{3,4}\s*(?:右|左)?\s*ダ",line):
            race_name=line
            break
    return {"date":d.isoformat(),"track":track,"race_no":None,
            "distance":int(dist.group(1)) if dist else None,"field_size":int(field.group(1)) if field else None,
            "race_name":race_name,"finish":finish,"raw":norm(cell),"result_url":None}

def parse_rakuten_pasted_card(raw):
    target=parse_date(raw[:1500])
    rm=re.search(r"大井\s*(\d{1,2})\s*R",raw[:2000])
    starts=list(re.finditer(r"(?m)^\s*(?:\d{1,2}|\^)\s*\|\s*(\d{1,2})\s*\|[^|]*\|",raw))
    runners=[]
    for i,m in enumerate(starts):
        block=raw[m.start():starts[i+1].start() if i+1<len(starts) else len(raw)]
        parts=block.split("|")
        bio=parts[3] if len(parts)>3 else ""
        bio_lines=[norm(x) for x in bio.splitlines() if norm(x)]
        name=bio_lines[1] if len(bio_lines)>1 else (bio_lines[0] if bio_lines else "")
        if not name or name in {"-","－","—","―"}: continue
        runs=[]
        for part in parts:
            run=_parse_rakuten_run(part)
            if run: runs.append(run)
        runners.append({"horse_number":int(m.group(1)),"horse_name":name,"past_runs":runs[:4]})
    if not runners:
        sample=raw[:1200].replace("\n"," ") 
        first_bio=(raw[starts[0].start():].split("|")[3][:300] if starts else "no row start")
        raise ValueError(f"楽天競馬出馬表行を解析できません: starts={len(starts)} bio={first_bio!r} sample={sample!r}")
    nums=[x["horse_number"] for x in runners]
    if len(nums)!=len(set(nums)):
        duplicates=sorted({n for n in nums if nums.count(n)>1})
        details=[(x["horse_number"],x["horse_name"]) for x in runners if x["horse_number"] in duplicates]
        raise ValueError(f"楽天競馬出馬表の馬番が重複しています: {details}")
    return {"race":{"track":"大井","race_date":target.isoformat() if target else None,
                    "race_no":int(rm.group(1)) if rm else None,"runners":runners},
            "source_format":"rakuten_pasted_text"}

def rakuten_card_url(race):
    race_id=str(race.get("race_id") or "").strip()
    if re.fullmatch(r"\d{18}",race_id):
        return f"https://keiba.rakuten.co.jp/race_card/list/RACEID/{race_id}"
    d=parse_date(race.get("race_date")); rn=race.get("race_no")
    prefix=str(race.get("race_id_prefix") or "").strip()
    if not d or not rn or not re.fullmatch(r"\d{8}",prefix) or norm(race.get("track")) not in ("大井","大井競馬"):
        return None
    return f"https://keiba.rakuten.co.jp/race_card/list/RACEID/{d:%Y%m%d}{prefix}{int(rn):02d}"

def fetch_rakuten_day_race_urls(race_date, track="大井"):
    d=parse_date(race_date)
    if not d or norm(track) not in ("大井","大井競馬"):
        raise ValueError("開催日と大井の指定が必要です")
    index_url=f"https://keiba.rakuten.co.jp/race_card/list/RACEID/{d:%Y%m%d}2000000000"
    response=requests.get(index_url,headers=HEADERS,timeout=25)
    response.raise_for_status()
    soup=BeautifulSoup(response.text,"html.parser")
    urls={}
    for a in soup.find_all("a",href=True):
        m=re.search(r"/race_card/list/RACEID/(\d{18})",a["href"])
        if not m: continue
        race_id=m.group(1)
        if race_id[:8] != f"{d:%Y%m%d}": continue
        race_no=int(race_id[-2:])
        if 1 <= race_no <= 12:
            urls[race_no]=urljoin(index_url,a["href"])
    return urls

def parse_rakuten_html(html):
    soup=BeautifulSoup(html,"html.parser")
    page_text=soup.get_text(" ",strip=True)
    title=norm(soup.title.get_text(" ",strip=True) if soup.title else "")
    # Restrict track/date detection to the card header; later history rows may
    # mention Oi even when the selected card is for another venue.
    header_text=(title+" "+page_text.split("前5走",1)[0])[:1500]
    rm=re.search(r"大井\s*(\d{1,2})\s*R",header_text)
    track="大井" if rm else ""
    target=parse_date(header_text)
    tables=[t for t in soup.find_all("table") if "前5走" in t.get_text(" ",strip=True)]
    if not tables: raise ValueError(f"楽天競馬HTMLから前5走テーブルを特定できません: title={title!r} body={page_text[:500]!r}")
    table=tables[0]; rows=[]; run_meta={}
    for tr in table.find_all("tr"):
        tds=tr.find_all(["th","td"],recursive=False)
        if not tds: continue
        vals=[x.get_text(chr(10),strip=True) for x in tds]
        if len(vals)>1 and vals[0].strip().isdigit() and not vals[1].strip().isdigit():
            vals=["^",vals[0]]+vals[1:]
        rows.append(" | ".join(vals))
        if len(vals)>1 and vals[0].strip().isdigit() and vals[1].strip().isdigit():
            horse_no=int(vals[1])
        elif vals[0].strip().isdigit() and len(vals)>1:
            horse_no=int(vals[0])
        else:
            continue
        runs=[]
        for td in tds:
            cell=td.get_text(chr(10),strip=True)
            if not re.search(r"(?:20\d{2}[年/.-]\d{1,2}[月/.-]\d{1,2}|\d{2}\.\d{1,2}\.\d{1,2})",cell):
                continue
            run=_parse_rakuten_run(cell)
            if run: runs.append(run)
        # Rakuten may place the race-title anchor in a neighboring cell rather
        # than the same cell that contains the date. Bind the ordered row links
        # to the ordered past-run cells.
        race_anchors=[a for a in tr.find_all("a",href=True)
                      if "/race_performance/list/RACEID/" in a["href"]]
        for run,anchor in zip(runs,race_anchors):
            rid=re.search(r"RACEID/(\d{18})",anchor["href"])
            if rid:
                digits=rid.group(1); d=parse_date(digits[:8]); rn_ref=int(digits[10:])
                run["date"]=d.isoformat() if d else run["date"]
                run["race_no"]=rn_ref
                run["result_url"]=race_result_url(run)
        if runs: run_meta[horse_no]=runs
    if not track or not target or not rm: raise ValueError("楽天競馬ページの開催日・競馬場・競走番号を読み取れません")
    raw=track+" "+rm.group(1)+" R"+chr(10)+target.isoformat()+chr(10)+"前5走"+chr(10)+chr(10).join(rows)
    card=parse_rakuten_pasted_card(raw)
    for runner in card["race"]["runners"]:
        metadata=run_meta.get(runner["horse_number"],[])
        for run,extra in zip(runner["past_runs"],metadata):
            run.update(extra)
    # Some Rakuten page layouts place a past-race title link outside the
    # date/result cell. Build a page-wide index and bind by date, venue,
    # distance and race-title text; never select an ambiguous candidate.
    code_tracks={"03":"帯広","06":"門別","10":"盛岡","11":"水沢","18":"浦和","19":"船橋",
                 "20":"大井","21":"川崎","22":"金沢","23":"笠松","24":"名古屋",
                 "27":"園田","28":"姫路","31":"高知","32":"佐賀"}
    page_links=[]
    for a in table.find_all("a",href=True):
        if "/race_performance/list/RACEID/" not in a["href"]: continue
        rid=re.search(r"RACEID/(\d{18})",a["href"])
        if not rid: continue
        digits=rid.group(1); d=parse_date(digits[:8]); code=digits[8:10]
        ctx=a.find_parent("td")
        ctx_text=norm(ctx.get_text(" ",strip=True) if ctx else a.get_text(" ",strip=True))
        dist=re.search(r"(\d{3,4})\s*(?:右|左)?\s*ダ",ctx_text)
        page_links.append({"date":d.isoformat() if d else None,"track":code_tracks.get(code),
                           "race_no":int(digits[10:]),"link_text":norm(a.get_text(" ",strip=True)),
                           "distance":int(dist.group(1)) if dist else None})
    for runner in card["race"]["runners"]:
        for run in runner["past_runs"]:
            candidates=[x for x in page_links if x["date"]==run.get("date") and x["track"]==run.get("track")]
            if run.get("distance"):
                by_distance=[x for x in candidates if x.get("distance") in (None,int(run["distance"]))]
                if by_distance: candidates=by_distance
            name=re.sub(r"\s+","",norm(run.get("race_name")))
            raw_text=re.sub(r"\s+","",norm(run.get("raw")))
            named=[x for x in candidates if x["link_text"] and
                   (re.sub(r"\s+","",x["link_text"]) in raw_text or
                    re.sub(r"\s+","",x["link_text"]) in name or
                    name in re.sub(r"\s+","",x["link_text"]))]
            if len(named)==1: chosen=named[0]
            elif len(candidates)==1: chosen=candidates[0]
            else: chosen=None
            if chosen:
                run["race_no"]=chosen["race_no"]
                run["result_url"]=race_result_url(run)
    card["source_format"]="rakuten_html"
    card["source_url"]=rakuten_card_url(card["race"])
    return card

def fetch_rakuten_card(url):
    parsed=urlparse(url)
    if parsed.netloc not in ("keiba.rakuten.co.jp","www.keiba.rakuten.co.jp"):
        raise ValueError("楽天競馬の出馬表URLのみ取得できます")
    response=requests.get(url,headers=HEADERS,timeout=25)
    response.raise_for_status()
    response.encoding=response.apparent_encoding or "utf-8"
    return parse_rakuten_html(response.text)

def parse_pasted_card(raw):
    if "前5走" in raw and "過去映像" in raw and "枠番" in raw:
        return parse_rakuten_pasted_card(raw)
    if raw.lstrip().startswith("{"):
        obj=json.loads(raw); race=obj.get("race",obj); source="json"
        runners=race.get("runners") or race.get("horses") or []
        normalized=[]
        for r in runners:
            n=r.get("horse_number",r.get("number",r.get("馬番")))
            name=r.get("horse_name",r.get("name",r.get("馬名")))
            if not n or not name: raise ValueError("馬番または馬名が不足")
            history=sorted([dict(x) for x in _runs(r)],key=lambda x:parse_date(x.get("date") or x.get("race_date")) or date.min,reverse=True)
            normalized.append({"horse_number":int(n),"horse_name":norm(name),"past_runs":history[:4]})
    else:
        lines=[x.strip() for x in raw.replace("\r","").split("\n") if x.strip()]
        header=next((x for x in lines if "馬番" in x and "馬名" in x),None)
        normalized=[]
        if header and ("\t" in header or "," in header):
            delim="\t" if "\t" in header else ","
            cols=[norm(x) for x in next(csv.reader([header],delimiter=delim))]
            ni=next((i for i,x in enumerate(cols) if "馬番" in x),None)
            hi=next((i for i,x in enumerate(cols) if "馬名" in x),None)
            for line in lines[lines.index(header)+1:]:
                vals=[norm(x) for x in next(csv.reader([line],delimiter=delim))]
                if ni is None or hi is None or max(ni,hi)>=len(vals) or not vals[ni].isdigit() or not vals[hi]: continue
                runs=_extract_runs(" ".join(vals))
                normalized.append({"horse_number":int(vals[ni]),"horse_name":vals[hi],"past_runs":runs[:4]})
        if not normalized:
            for line in lines:
                m=re.match(r"^\s*(\d{1,2})\s+([^\s|｜]+)(?:\s+|[|｜])(.*)$",line)
                if m and re.search(r"20\d{2}[年/.-]\d{1,2}",m.group(3)):
                    normalized.append({"horse_number":int(m.group(1)),"horse_name":norm(m.group(2)),"past_runs":_extract_runs(m.group(3))[:4]})
        if not normalized: raise ValueError("出馬表を解析できません。馬番・馬名・過去走欄を含むテキストを確認してください")
        race={"track":"大井","race_date":(parse_date(raw[:1000]).isoformat() if parse_date(raw[:1000]) else None),"runners":normalized}
        rm=re.search(r"(?:大井)?第?\s*(\d{1,2})\s*競走",raw[:1500])
        race["race_no"]=int(rm.group(1)) if rm else None
        return {"race":race,"source_format":"pasted_text"}
    if not normalized: raise ValueError("出走馬データがありません")
    nums=[x["horse_number"] for x in normalized]
    if len(nums)!=len(set(nums)): raise ValueError("馬番が重複しています")
    return {"race":{**race,"runners":normalized},"source_format":source}

def _extract_runs(text):
    ms=list(re.finditer(r"20\d{2}[年/.-]\d{1,2}[月/.-]\d{1,2}日?",text)); out=[]
    venues=("大井","浦和","船橋","川崎","門別","帯広","盛岡","水沢","金沢","笠松","名古屋","園田","姫路","高知","佐賀")
    for i,m in enumerate(ms):
        chunk=text[m.start():ms[i+1].start() if i+1<len(ms) else len(text)]
        d=parse_date(m.group())
        track=next((v for v in venues if v in chunk),"")
        rn=re.search(r"(?:第)?\s*(\d{1,2})\s*R(?:\s|$|[・,])",chunk,re.I)
        if not rn: rn=re.search(r"(\d{1,2})\s*競走",chunk)
        dm=re.search(r"(\d{3,4})\s*m",chunk,re.I)
        if d:
            out.append({"date":d.isoformat(),"raw":chunk[:500],"finish":finish_no(chunk),"track":track,
                        "race_no":int(rn.group(1)) if rn else None,"distance":int(dm.group(1)) if dm else None,
                        "race_name":"","result_url":None})
    return out

def race_key(run, horse_number=None):
    url=norm(run.get("result_url") or run.get("url"))
    if url:
        query=parse_qs(urlparse(url).query)
        if all(query.get(k) for k in ("k_babaCode","k_raceDate","k_raceNo")):
            return "|".join((query["k_babaCode"][0],query["k_raceDate"][0],query["k_raceNo"][0]))
        return url
    d=norm(run.get("date") or run.get("race_date"))
    track=norm(run.get("track")); rn=norm(run.get("race_no"))
    distance=norm(run.get("distance")); title=norm(run.get("race_name"))
    if d and track and rn: return "|".join((d,track,rn))
    if d and track and distance and title:
        return "|".join((d,track,distance,title,norm(run.get("field_size"))))
    # Incomplete identity must not merge different races just because dates match.
    raw=norm(run.get("raw") or json.dumps(run,ensure_ascii=False,sort_keys=True))
    return "unresolved|" + "|".join((d, str(horse_number or ""), hashlib.sha256(raw.encode()).hexdigest()))

def build_reference_index(runners,target_date=None):
    refs={}
    for h in runners:
        for run in h.get("past_runs",[])[:4]:
            d=parse_date(run.get("date") or run.get("race_date"))
            if not d or (target_date and d>=target_date): continue
            k=race_key(run,h["horse_number"])
            item=refs.setdefault(k,{"key":k,"run":run,"appearances":[]})
            item["appearances"].append({"horse_number":h["horse_number"],"horse_name":h["horse_name"],"finish":run.get("finish")})
    return refs

def race_result_url(run):
    url=run.get("result_url") or run.get("url")
    if url and "keiba.go.jp" in url: return url
    d=parse_date(run.get("date") or run.get("race_date")); rn=run.get("race_no")
    track=norm(run.get("track"))
    # NAR k_babaCode lookup (Mombetsu is 36, not 6). Unsupported/unknown venue labels fail closed
    # instead of constructing a possibly incorrect result URL.
    codes={"帯広":3,"門別":36,"盛岡":10,"水沢":11,"浦和":18,"船橋":19,
           "大井":20,"川崎":21,"金沢":22,"笠松":23,"名古屋":24,
           "園田":27,"姫路":28,"高知":31,"佐賀":32}
    code=codes.get(track)
    if not d or not rn or not code: return None
    return f"{BASE}/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_babaCode={code:02d}&k_raceDate={d:%Y%%2F%m%%2F%d}&k_raceNo={int(rn)}"

class NARClient:
    def __init__(self,cache_dir=".cache/oi_stage2",delay=.3,timeout=20):
        self.cache=Path(cache_dir); self.cache.mkdir(parents=True,exist_ok=True)
        self.delay,self.timeout=delay,timeout; self._local=threading.local(); self._cache_lock=threading.Lock()
        self._resolution_cache={}; self._day_race_cache={}
    def soup(self,url):
        if urlparse(url).netloc not in ("www.keiba.go.jp","keiba.go.jp"): raise ValueError("NAR公式以外のURLは取得しません")
        p=self.cache/(hashlib.sha256(url.encode()).hexdigest()+".html")
        url_sidecar=p.with_suffix(".url")
        if p.exists() and (url_sidecar.exists() or "/DataRoom/RaceHorseList?" not in url):
            html=p.read_text(encoding="utf-8")
            self._local.last_url=url_sidecar.read_text(encoding="utf-8").strip() if url_sidecar.exists() else url
        else:
            session=getattr(self._local,"session",None)
            if session is None:
                session=requests.Session(); session.headers.update(HEADERS); self._local.session=session
            r=session.get(url,timeout=self.timeout); r.raise_for_status(); r.encoding=r.apparent_encoding or "utf-8"
            self._local.last_url=r.url
            html=r.text
            tmp=p.with_suffix(".tmp"); tmp.write_text(html,encoding="utf-8"); tmp.replace(p)
            url_tmp=url_sidecar.with_suffix(".url.tmp")
            url_tmp.write_text(r.url,encoding="utf-8"); url_tmp.replace(url_sidecar)
            time.sleep(self.delay)
        return BeautifulSoup(html,"html.parser")
    def profile_link(self,tr):
        a=tr.find("a",href=re.compile(r"HorseMarkInfo.*k_lineageLoginCode"))
        return urljoin(BASE,a["href"]) if a else None

    def horse_profile_url(self,horse_name,race_date=None,sex_age=None,affiliation=None):
        # NAR race-result pages expose a HorseMarkInfo link for the winner only
        # on some layouts. Search the all-venues NAR horse register (not only
        # Oi horses): this is essential for Hokkaido/Mombetsu and other-track
        # horses that subsequently transfer into Oi. Include retired records
        # too, then disambiguate by birth year / sex-age / affiliation.
        name=norm(horse_name)
        if not name: return None
        d=parse_date(race_date)
        age_match=re.search(r"([牡牝セ])\s*(\d+)",norm(sex_age))
        birth_year=(d.year-int(age_match.group(2))) if d and age_match else ""
        # NAR's active-status and birth-year filters are inconsistently applied
        # to transferred horses. Retry the all-venue register with relaxed
        # filters before declaring a transfer horse missing.
        candidates_by_url={}
        # An omitted affiliation filter is the official NAR site's nationwide
        # search. Some site versions reject the literal "*" even though the UI
        # labels that option as 全国, so try both forms before giving up.
        # Empty affiliation means nationwide. Avoid repeating the same
        # nationwide lookup with the literal "*" filter: several NAR site
        # versions reject it, and it doubles requests without adding coverage.
        search_variants=[("-1",str(birth_year),None),("-1","",None),
                          ("1",str(birth_year),None),("1","",None)]
        for active_code,year_filter,belong in search_variants:
            params={"k_activeCode":active_code,"k_birthYear":year_filter,"k_dataKind":"1",
                    "k_fatherHorse":"","k_fatherHorseCondition":"start","k_flag":"-1",
                    "k_horseName":name,"k_horseNameCondition":"start",
                    "k_motherHorse":"","k_motherHorseCondition":"start","k_pageNum":"1"}
            if belong:
                params["k_horsebelong"]=belong
            url=BASE+"/KeibaWeb/DataRoom/RaceHorseList?"+urlencode(params)
            soup=self.soup(url)
            resolved_url=getattr(self._local,"last_url",url)
            if "HorseMarkInfo" in resolved_url:
                return resolved_url
            for tr in soup.find_all("tr"):
                a=tr.find("a",href=re.compile(r"HorseMarkInfo.*k_lineageLoginCode"))
                if not a or norm(a.get_text(" ",strip=True))!=name: continue
                cells=[norm(x.get_text(" ",strip=True)) for x in tr.find_all(["th","td"])]
                profile_url=urljoin(BASE,a["href"])
                candidates_by_url[profile_url]={"url":profile_url,"cells":cells}
            if candidates_by_url and len(candidates_by_url)==1:
                break
        candidates=list(candidates_by_url.values())
        if len(candidates)>1 and birth_year:
            by_year=[x for x in candidates if str(birth_year) in x["cells"]]
            if len(by_year)==1: candidates=by_year
        if len(candidates)>1 and sex_age:
            by_age=[x for x in candidates if norm(sex_age) in " ".join(x["cells"])]
            if len(by_age)==1: candidates=by_age
        if len(candidates)>1 and affiliation:
            by_aff=[x for x in candidates if norm(affiliation) in " ".join(x["cells"])]
            if len(by_aff)==1: candidates=by_aff
        return candidates[0]["url"] if len(candidates)==1 else None
    def race_list(self,run):
        d=parse_date(run.get("date")); track=norm(run.get("track"))
        codes={"帯広":3,"門別":36,"盛岡":10,"水沢":11,"浦和":18,"船橋":19,
               "大井":20,"川崎":21,"金沢":22,"笠松":23,"名古屋":24,
               "園田":27,"姫路":28,"高知":31,"佐賀":32}
        code=codes.get(track)
        if not d or not code: return []
        day_key=(d.isoformat(),track)
        with self._cache_lock:
            cached=self._day_race_cache.get(day_key)
        if cached is not None: return cached
        url=f"{BASE}/KeibaWeb/TodayRaceInfo/RaceList?k_babaCode={code:02d}&k_raceDate={d:%Y%%2F%m%%2F%d}"
        soup=self.soup(url); out=[]
        for tr in soup.find_all("tr"):
            row_text=norm(tr.get_text(" ",strip=True))
            for a in tr.find_all("a",href=re.compile(r"RaceMarkTable")):
                href=urljoin(BASE,a["href"])
                q=parse_qs(urlparse(href).query)
                rn=(q.get("k_raceNo") or [None])[0]
                if not rn: continue
                normalized_row=row_text.replace(",","").replace("，","")
                dist=re.search(r"(\d{3,4})\s*(?:m|メートル)",normalized_row,re.I)
                field=re.search(r"(\d{1,2})\s*頭",row_text)
                if not field:
                    nums=re.findall(r"(?<!\d)(\d{1,2})(?!\d)",normalized_row)
                    field_value=int(nums[-1]) if nums else None
                else:
                    field_value=int(field.group(1))
                out.append({"url":href,"race_no":int(rn),"text":row_text,
                            "distance":int(dist.group(1)) if dist else None,
                            "field_size":field_value})
        with self._cache_lock: self._day_race_cache[day_key]=out
        return out

    def resolve_result_url(self,run):
        direct=race_result_url(run)
        if direct: return direct
        key="|".join(norm(run.get(k)) for k in ("date","track","distance","race_name","field_size"))
        if key in self._resolution_cache: return self._resolution_cache[key]
        name=norm(run.get("race_name")); distance=run.get("distance")
        candidates=self.race_list(run)
        # Match in descending order of certainty. Race names in third-party
        # cards can omit suffixes such as "中央区賞" or differ in spacing,
        # while the official NAR day list still identifies the same race.
        compact=lambda value: re.sub(r"[\s　・･,，.。:：()（）「」『』【】\[\]_-]+","",norm(value)).lower()
        def compatible(items):
            narrowed=list(items)
            if distance:
                same=[x for x in narrowed if x.get("distance")==int(distance)]
                if same: narrowed=same
                else: return []
            field_size=run.get("field_size")
            if field_size and len(narrowed)>1:
                close=[x for x in narrowed if x.get("field_size") is not None
                       and abs(int(x["field_size"])-int(field_size))<=1]
                if close: narrowed=close
            return narrowed
        resolved=None
        if name:
            needle=compact(name)
            named=[x for x in candidates if needle and needle in compact(x.get("text",""))]
            named=compatible(named)
            if len(named)==1:
                resolved=named[0]["url"]
            elif len(named)>1:
                # Do not guess when the same title is run more than once.
                resolved=None
            else:
                pool=compatible(candidates)
                scored=[]
                for item in pool:
                    raw_title=norm(item.get("text",""))
                    # Strip the row's race number and trailing distance /
                    # field-size columns before comparing titles. Otherwise
                    # those metadata tokens depress similarity for abbreviated
                    # titles such as "夢と誇りあるふるさと2歳四五".
                    raw_title=re.sub(r"^\s*\d{1,2}\\s*R\\s*","",raw_title,flags=re.I)
                    raw_title=re.split(r"\d{3,4}\s*(?:m|メートル)",raw_title,flags=re.I)[0]
                    raw_title=re.sub(r"\d{1,2}\s*頭.*$","",raw_title)
                    text_value=compact(raw_title or item.get("text",""))
                    score=SequenceMatcher(None,needle,text_value).ratio() if needle and text_value else 0
                    # Allow inserted official suffixes while requiring a
                    # clear best match; never choose an ambiguous same-day race.
                    if needle and needle in text_value: score=1.0
                    scored.append((score,item))
                scored.sort(key=lambda pair:pair[0],reverse=True)
                if scored and scored[0][0]>=0.72:
                    second=scored[1][0] if len(scored)>1 else 0
                    if scored[0][0]-second>=0.08:
                        resolved=scored[0][1]["url"]
        else:
            pool=compatible(candidates)
            if len(pool)==1: resolved=pool[0]["url"]
        # Last safe fallback: date + venue + distance + field size may identify
        # one unique race even if the supplied title is abbreviated. Never
        # choose among multiple same-distance races without distinguishing data.
        if not resolved and not name:
            pool=compatible(candidates)
            if len(pool)==1: resolved=pool[0]["url"]
        self._resolution_cache[key]=resolved
        return resolved

    def race_result(self,url):
        soup=self.soup(url); field=[]
        for table in soup.find_all("table"):
            rows=table.find_all("tr")
            header_cells=[]
            # NAR result tables differ by venue: some use <th>, others <td>
            # for their heading row. Detect both instead of requiring <th>.
            for tr in rows:
                candidate=[norm(x.get_text(" ",strip=True))
                           for x in tr.find_all(["th","td"],recursive=False)]
                if (any("馬名" in x for x in candidate)
                        and any("着順" in x or "順位" in x for x in candidate)):
                    header_cells=candidate
                    break
            has_profile_rows=any(
                tr.find("a",href=re.compile(r"HorseMarkInfo.*k_lineageLoginCode"))
                for tr in rows
            )
            # Ignore unrelated summary/statistics tables. Without this guard,
            # cells such as "着別回数 / 1着 / 2着" can be misread as runners.
            if not header_cells and not has_profile_rows:
                continue
            pos_idx=next((i for i,x in enumerate(header_cells)
                          if "着順" in x or "順位" in x),0)
            name_idx=next((i for i,x in enumerate(header_cells) if "馬名" in x),None)
            number_idx=next((i for i,x in enumerate(header_cells) if "馬番" in x),None)
            age_idx=next((i for i,x in enumerate(header_cells) if "性齢" in x or "性別" in x),None)
            affiliation_idx=next((i for i,x in enumerate(header_cells) if "所属" in x),None)
            for tr in rows:
                cells=[norm(x.get_text(" ",strip=True))
                       for x in tr.find_all(["th","td"],recursive=False)]
                if len(cells)<2: continue
                profile_anchor=tr.find("a",href=re.compile(r"HorseMarkInfo.*k_lineageLoginCode"))
                linked_name=norm(profile_anchor.get_text(" ",strip=True)) if profile_anchor else ""
                name=(cells[name_idx] if name_idx is not None and name_idx<len(cells)
                      else linked_name or next(
                          (x for x in cells[1:] if len(x)>1 and
                           not re.fullmatch(r"[\d.:-]+",x)),None))
                if linked_name: name=linked_name
                if not name or name in header_cells: continue
                pos=finish_no(cells[pos_idx] if pos_idx<len(cells) else "")
                if pos is None or not 1<=pos<=30:
                    pos=next((finish_no(x) for x in cells[:4]
                              if finish_no(x) is not None and 1<=finish_no(x)<=30),None)
                if pos is None: continue
                number=(cells[number_idx] if number_idx is not None and number_idx<len(cells)
                        else cells[2] if len(cells)>2 else None)
                sex_age=(cells[age_idx] if age_idx is not None and age_idx<len(cells)
                         else cells[5] if len(cells)>5 else None)
                affiliation=(cells[affiliation_idx] if affiliation_idx is not None and affiliation_idx<len(cells)
                             else cells[4] if len(cells)>4 else None)
                field.append({"finish":pos,"horse_name":name,
                              "profile_url":self.profile_link(tr),
                              "sex_age":sex_age,"affiliation":affiliation,
                              "horse_number":number,"raw_cells":cells})
        unique={(x["finish"],norm(x["horse_name"])):x for x in field}
        ordered=sorted(unique.values(),key=lambda x:(x["finish"],norm(x["horse_name"])))
        top_five=[x for x in ordered if 1 <= x["finish"] <= 5]
        return {"url":url,"field":ordered,"top5_complete":len(top_five)>=5}

    def horse_profile(self,url):
        soup=self.soup(url); hist=[]
        for table in soup.find_all("table"):
            header_cells=[]
            for tr in table.find_all("tr"):
                ths=tr.find_all("th")
                if ths:
                    header_cells=[norm(x.get_text(" ",strip=True)) for x in ths]
                    if any("着順" in x or "順位" in x for x in header_cells): break
            finish_idx=next((i for i,x in enumerate(header_cells) if "着順" in x or "順位" in x),None)
            for tr in table.find_all("tr"):
                cells=[norm(x.get_text(" ",strip=True)) for x in tr.find_all(["th","td"])]
                joined=" ".join(cells); d=parse_date(joined)
                if not d: continue
                # Official HorseMarkInfo history uses finish at data column 13.
                # Prefer the actual header index. In the nationwide profile
                # table, finish is column 12 (zero-based); column 13 is the time.
                finish=(finish_no(cells[13]) if len(cells)>13
                        else finish_no(cells[finish_idx]) if finish_idx is not None and finish_idx<len(cells)
                        else finish_no(joined))
                track=cells[1] if len(cells)>1 else None
                race_no=finish_no(cells[2]) if len(cells)>2 else None
                race_name=cells[3] if len(cells)>3 else None
                distance=(int(re.search(r"(\d{3,4})",cells[5]).group(1)) if len(cells)>5 and re.search(r"(\d{3,4})",cells[5]) else None)
                result_anchor=tr.find("a",href=re.compile(r"RaceMarkTable|S_RaceMarkTable"))
                result_url=urljoin(BASE,result_anchor["href"]) if result_anchor else None
                hist.append({"date":d.isoformat(),"finish":finish,"raw_cells":cells,
                             "track":track,"race_no":race_no,"race_name":race_name,
                             "distance":distance,"result_url":result_url})
        dedup={(x["date"],tuple(x["raw_cells"])):x for x in hist}
        return {"url":url,"history":list(dedup.values())}

def _is_non_start(run):
    raw=norm(" ".join(run.get("raw_cells",[]))+" "+str(run.get("finish") or ""))
    return bool(re.search(r"取消|除外",raw)) and not bool(re.search(r"中止|失格",raw))

def _result_points(run):
    p=finish_no(run.get("finish"))
    raw=norm(" ".join(run.get("raw_cells",[]))+" "+str(run.get("finish") or ""))
    # A horse that started but was pulled up / disqualified has a real,
    # poor subsequent result. Withdrawals and exclusions are not starts.
    if p is None:
        return 0 if re.search(r"中止|失格|落馬",raw) else None
    class_base=None
    tiers=((r"Jpn\s*[I１]",100),(r"Jpn\s*[II２]",92),(r"Jpn\s*[III３]",84),
           (r"S1|Ｓ１",82),(r"S2|Ｓ２",75),(r"S3|Ｓ３",68),(r"重賞",78),
           (r"オープン|ＯＰ|\bOP\b",70),(r"A1",64),(r"A2",60),
           (r"B1",56),(r"B2",51),(r"B3",46),(r"C1",42),(r"C2",37),(r"C3",32))
    for pattern,base in tiers:
        if re.search(pattern,raw,re.I): class_base=base; break
    placing={1:15,2:10,3:6,4:2,5:0}.get(p,-8)
    if class_base is None:
        return {1:100,2:82,3:68,4:52,5:42}.get(p,20)
    return max(0,min(100,class_base+placing))

def grade_reference(ref,race,profiles):
    if not race or not race.get("field"): return {"grade":"評価材料不足","score":None,"coverage":"参考レース結果未取得","coverage_complete":False,"evidence":[]}
    if len(race.get("field",[]))<5:
        return {"grade":"評価材料不足","score":None,"coverage":f"上位5頭の結果が揃わない: {len(race.get('field',[]))}/5頭","coverage_complete":False,"evidence":[]}
    evidence=[]; values=[]
    for h in race["field"]:
        profile=profiles.get(h.get("profile_url")); refdate=parse_date(ref["run"].get("date"))
        later=[x for x in (profile or {}).get("history",[])
               if (parse_date(x.get("date")) or date.min)>(refdate or date.min) and not _is_non_start(x)]
        later.sort(key=lambda x:x["date"]); pts=[_result_points(x) for x in later]; pts=[x for x in pts if x is not None]
        best=max(pts) if pts else None
        if best is not None: values.append(best)
        evidence.append({"horse_name":h["horse_name"],"finish":h["finish"],"profile_found":bool(profile),"later_starts_found":len(later),"best_later_result_points":best,"later_results":later[:8]})
    no_followup=sum(1 for x in evidence if x["profile_found"] and x["later_starts_found"]==0)
    unresolved=sum(1 for x in evidence if not x["profile_found"])
    invalid=sum(1 for x in evidence if x["profile_found"] and x["later_starts_found"]>0 and x["best_later_result_points"] is None)
    coverage=f"{len(values)}/5頭の後続成績を採点、後続出走なし{no_followup}頭、プロフィール等未確認{unresolved+invalid}頭"
    coverage_complete=(unresolved+invalid)==0
    if len(values)<3:
        return {"grade":"評価材料不足","score":None,"coverage":coverage+"。判定に必要な採点対象3頭未満",
                "coverage_complete":coverage_complete,"evidence":evidence}
    breadth=sum(x>=68 for x in values)/5; avg=sum(values)/len(values); score=round(.65*avg+35*breadth,1)
    grade=("最上位" if score>=88 and breadth>=.8 else "かなり高い" if score>=78 and breadth>=.6 else "高い" if score>=67 and breadth>=.4 else "標準" if score>=52 else "低い" if score>=38 else "とても低い")
    return {"grade":grade,"score":score,"coverage":coverage,"coverage_complete":coverage_complete,"evidence":evidence}

def reference_integrity(reference_races, profiles):
    """Require five or more official top-five finishers and every matching profile."""
    missing_results=[]; missing_profiles=[]; missing_followups=[]
    for ref in reference_races:
        key=ref.get("key")
        result=ref.get("result") or {}
        field=result.get("field") or []
        top5=[h for h in field if finish_no(h.get("finish")) in (1,2,3,4,5)]
        names={norm(h.get("horse_name")) for h in top5 if norm(h.get("horse_name"))}
        if not result.get("top5_complete") or len(top5)<5 or len(names)!=len(top5):
            missing_results.append(key)
        for horse in top5:
            url=horse.get("profile_url")
            if not url or url not in profiles:
                missing_profiles.append({"reference":key,"horse":horse.get("horse_name")})
        follow=ref.get("top5_followup") or []
        follow_names={norm(x.get("horse_name")) for x in follow if norm(x.get("horse_name"))}
        if len(follow)!=len(top5) or follow_names!=names or any(
            x.get("followup_status")=="profile_unverified" for x in follow
        ):
            missing_followups.append(key)
    return {"complete":not (missing_results or missing_profiles or missing_followups),
            "reference_results_missing_top5":missing_results,
            "top5_profiles_missing":missing_profiles,
            "followup_records_incomplete":missing_followups}



def run_pipeline(card,client,target_date=None):
    race=card["race"]
    track=norm(race.get("track") or "大井")
    if track not in NAR_TRACKS:
        raise ValueError(f"地方競馬アダプターの対象外競馬場です: {track}")
    race["track"]=track
    runners=race["runners"]
    # Resolve missing race IDs before deduplication so linked and unlinked
    # copies of the same reference race collapse into one research task.
    for horse in runners:
        for run in horse.get("past_runs",[])[:4]:
            if run.get("result_url"): continue
            resolved=client.resolve_result_url(run)
            if resolved:
                run["result_url"]=resolved
                q=parse_qs(urlparse(resolved).query)
                if q.get("k_raceNo"): run["race_no"]=int(q["k_raceNo"][0])
    all_refs=build_reference_index(runners,target_date)
    # This adapter is strictly NAR/local racing. Keep non-NAR history visible
    # as unassessed on the horse row, but never request or count it as a failed
    # local reference race (e.g. a JRA start in a transferred horse's record).
    refs={k:v for k,v in all_refs.items()
          if norm(v["run"].get("track")) in NAR_TRACKS}
    excluded_refs={k:v for k,v in all_refs.items()
                   if norm(v["run"].get("track")) not in NAR_TRACKS}
    results={}; profiles={}; failures=[]
    resolved_urls={}
    for k,ref in refs.items():
        url=client.resolve_result_url(ref["run"])
        if url: resolved_urls[k]=url
        else: failures.append({"reference":k,"reason":"日付・競馬場・競走番号または公式結果URL不足"})

    def fetch_result(item):
        key,url=item
        return key,client.race_result(url)
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures=[pool.submit(fetch_result,item) for item in resolved_urls.items()]
        for future in as_completed(futures):
            try:
                key,result=future.result(); results[key]=result
            except Exception as e:
                failures.append({"reference_result_error":str(e)})

    # Reuse an official HorseMarkInfo link found for the same exact horse
    # elsewhere in this race's reference set. NAR result pages do not expose
    # profile links consistently across every row; searching again for a horse
    # already identified on another result page wastes several network calls.
    known_profile_links=defaultdict(set)
    for result in results.values():
        for h in result["field"]:
            if h.get("profile_url"):
                identity=(norm(h.get("horse_name")),norm(h.get("sex_age")))
                if all(identity):
                    known_profile_links[identity].add(h["profile_url"])
    for result in results.values():
        for h in result["field"]:
            if h.get("profile_url"):
                continue
            identity=(norm(h.get("horse_name")),norm(h.get("sex_age")))
            links=known_profile_links.get(identity,set()) if all(identity) else set()
            if len(links)==1:
                h["profile_url"]=next(iter(links))

    profile_jobs={}
    for key,result in results.items():
        ref=refs[key]
        for h in result["field"]:
            if h.get("profile_url"): continue
            identity=(norm(h.get("horse_name")),norm(h.get("sex_age")),
                      norm(h.get("affiliation")))
            profile_jobs.setdefault(identity,[]).append((h,ref))
    def find_profile(item):
        identity,entries=item
        horse,ref=entries[0]
        url=client.horse_profile_url(horse["horse_name"],ref["run"].get("date"),
                                    horse.get("sex_age"),horse.get("affiliation"))
        return identity,url
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures=[pool.submit(find_profile,item) for item in profile_jobs.items()]
        for future in as_completed(futures):
            try:
                identity,url=future.result()
                for horse,ref in profile_jobs[identity]:
                    horse["profile_url"]=url
            except Exception as e:
                failures.append({"profile_lookup_error":str(e)})
    profile_urls={h.get("profile_url") for result in results.values()
                  for h in result["field"] if h.get("profile_url")}
    def fetch_profile(url): return url,client.horse_profile(url)
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures=[pool.submit(fetch_profile,url) for url in profile_urls]
        for future in as_completed(futures):
            try:
                url,profile=future.result(); profiles[url]=profile
            except Exception as e:
                failures.append({"profile_download_error":str(e)})
    table=[]
    for h in runners:
        cells=[]
        for i,run in enumerate(h.get("past_runs",[])[:4]):
            key=race_key(run,h["horse_number"])
            ref=refs.get(key); result=results.get(key)
            if ref and result:
                official_subject=next((x for x in (result.get("field") or [])
                                       if norm(x.get("horse_name"))==norm(h["horse_name"])),None)
                own_result=({"finish":official_subject.get("finish"),
                             "raw_cells":official_subject.get("raw_cells") or []}
                            if official_subject else {"finish":None,"raw_cells":[]})
                assessment=assess_qualitative({"run":ref["run"],"field":result.get("field") or []},
                    h["horse_name"],own_result,profiles,race.get("race_date"))
            else:
                excluded=bool(run and norm(run.get("track")) not in NAR_TRACKS)
                assessment={"grade":"評価材料不足",
                            "reason":("地方競馬専用アダプターの対象外競馬場のため未取得。" if excluded
                                      else "参考レース結果または公式プロフィールを取得できない。"),
                            "top5_followup":[],"evidence_status":"out_of_scope" if excluded else "missing",
                            "numeric_score":None}
            cells.append({"past":i+1,"race":run,"opponent_level":assessment["grade"],
                          "assessment":assessment,"coverage":assessment.get("evidence_status")})
        while len(cells)<4:
            cells.append({"past":len(cells)+1,"race":None,"opponent_level":"評価材料不足",
                          "assessment":{"grade":"評価材料不足","reason":"過去走データなし。",
                                        "top5_followup":[],"evidence_status":"missing"},
                          "coverage":"過去走データなし"})
        table.append({"horse_number":h["horse_number"],"horse_name":h["horse_name"],"past_runs":cells})
    reference_top5={}
    for h in table:
        for cell in h["past_runs"]:
            run=cell.get("race")
            if not run: continue
            key=race_key(run,h["horse_number"])
            follow=(cell.get("assessment") or {}).get("top5_followup") or []
            if key in refs and follow and key not in reference_top5:
                reference_top5[key]=follow
    reference_races=[{"key":k,"run":v["run"],"appearances":v["appearances"],
                      "result":results.get(k),"top5_complete":bool(results.get(k) and results[k].get("top5_complete")),
                      "top5_followup":reference_top5.get(k,[])}
                     for k,v in refs.items()]
    integrity=reference_integrity(reference_races,profiles)
    for key in integrity["reference_results_missing_top5"]:
        failures.append({"reference":key,"reason":"公式結果の1〜5着が揃っていない。"})
    for item in integrity["top5_profiles_missing"]:
        failures.append({"reference":item["reference"],"horse":item["horse"],
                         "reason":"上位5頭の公式プロフィールを取得できていない。"})
    for key in integrity["followup_records_incomplete"]:
        failures.append({"reference":key,"reason":"上位5頭の次走確認レコードが5頭分揃っていない。"})
    missing=sum(1 for h in table for x in h["past_runs"] if x.get("race") and x["opponent_level"]=="評価材料不足")
    return {"race":race,"source":"NAR公式地方競馬情報サイト",
            "reference_race_count":len(refs),"reference_races_researched":len(results),
            "excluded_reference_count":len(excluded_refs),
            "excluded_references":[{"key":k,"run":v["run"],
                                    "reason":"地方競馬専用対象外の競馬場。取得・照合は実行していない。"}
                                   for k,v in excluded_refs.items()],
            "profile_count":len(profiles),"failures":failures,
            "reference_races":reference_races,"all_runner_table":table,
            "reference_integrity":integrity,
            "status":"complete" if not failures and len(results)==len(refs) and integrity["complete"] else "incomplete",
            "assessment_status":"partial" if missing or excluded_refs or not integrity["complete"] else "complete","numeric_scores":False,
            "warning":"地方競馬専用の定性7段階方式。未確認情報は評価材料不足とし数値採点しない。",
            "input_enrichment_warning":card.get("enrichment_warning")}

def render_markdown(r):
    race=r["race"]
    lines=[f"# {race.get('track') or '地方' } 工程② 過去対戦レベル表",
           f"- 開催日: {race.get('race_date') or '不明'} / {race.get('race_no') or 'R不明'}",
           f"- 出走頭数: {len(race['runners'])} / 地方参考レース: {r['reference_race_count']} / 取得済: {r['reference_races_researched']}",
           f"- 地方対象外参考レース: {r.get('excluded_reference_count',0)}（照合・取得なし）",
           f"- 馬プロフィール取得数: {r['profile_count']} / 取得失敗: {len(r['failures'])}",
           f"- データ取得状態: {r['status']} / 判定材料: {r.get('assessment_status','不明')}",
           f"- 上位5頭・次走データ整合性: {'完全' if r.get('reference_integrity',{}).get('complete') else '未完了'}",
           "- 評価方式: 地方競馬専用の定性7段階方式。数値採点なし。","",
           "| 馬番・馬名 | 前走 | 2走前 | 3走前 | 4走前 |","|---|---|---|---|---|"]
    for h in r["all_runner_table"]:
        vals=[]
        for x in h["past_runs"]:
            run=x["race"]
            vals.append(f"{x['opponent_level']}（{run.get('date') or '日付不明'} {run.get('race_name') or run.get('distance') or '競走名不明'} / {str(run.get('finish'))+'着' if run and run.get('finish') else '着順不明'}）" if run else "評価材料不足")
        lines.append(f"| {h['horse_number']} {h['horse_name']} | "+" | ".join(vals)+" |")
    lines += ["","## 全頭・各過去走の個別根拠"]
    for h in r["all_runner_table"]:
        lines += ["",f"### {h['horse_number']} {h['horse_name']}"]
        for idx,x in enumerate(h["past_runs"]):
            run=x.get("race"); a=x.get("assessment") or {}
            if not run: continue
            past_index=x.get("past",idx+1)
            lines.append(f"- {('前走','2走前','3走前','4走前')[past_index-1]} {run.get('date') or '日付不明'} {run.get('track') or '競馬場不明'} {run.get('race_name') or run.get('distance') or '競走名不明'}：**{x['opponent_level']}**。{a.get('reason','根拠未確認')}")
            for ev in a.get("top5_followup",[]):
                next_text=(f"{ev.get('next_start_date')} {ev.get('next_start_race_name')} {ev.get('next_start_finish') or '着順未確認'}着"
                           if ev.get("followup_status")=="verified" else ev.get("followup_status","次走未確認"))
                lines.append(f"  - 上位{ev.get('finish')}着 {ev.get('horse_name')}：{next_text}")
    lines += ["","## 参考レース上位1〜5着馬の次走以降成績"]
    for ref in r.get("reference_races",[]):
        run=ref.get("run") or {}
        label=" ".join(str(run.get(k) or "") for k in ("date","track","race_no","race_name","distance"))
        lines.append(f"### {label or ref.get('key','参考レース')}")
        follow=ref.get("top5_followup") or []
        if not follow:
            # Backward-compatible rendering for older in-memory test fixtures only.
            follow=(ref.get("grade") or {}).get("evidence") or []
        for ev in follow:
            if "followup_status" in ev:
                detail=(f"{ev.get('next_start_date') or '次走日未確認'} "
                        f"{ev.get('next_start_race_name') or 'レース名未確認'} "
                        f"{str(ev.get('next_start_finish'))+'着' if ev.get('next_start_finish') is not None else '着順未確認'}"
                        if ev.get("followup_status")=="verified" else ev.get("followup_status"))
            else:
                later=ev.get("later_results") or []
                detail=("; ".join(str(x.get("date") or "")+" "+str(x.get("finish") or "着順未確認")+"着" for x in later)
                        if later else "次走以降の成績未確認")
            lines.append(f"- {ev.get('finish')}着 {ev.get('horse_name')}: {detail}")
    lines += ["","## 地方競馬専用対象外の参考走"]
    excluded=r.get("excluded_references",[])
    if excluded:
        lines += [f"- {x['run'].get('date')} {x['run'].get('track')} {x['run'].get('race_name') or ''}：取得・照合を実行せず、評価材料不足として保持。"
                  for x in excluded]
    else: lines.append("- なし")
    lines += ["","## 取得失敗・未解決"]
    if r["failures"]: lines += [f"- {x}" for x in r["failures"][:50]]
    else: lines.append("- なし")
    lines.append("- 対象レース日より後の成績は対象日までに限定。未確認情報を低評価へ置換していません。")
    return "\n".join(lines)

def main():
    p=argparse.ArgumentParser(description="地方競馬 工程② 過去対戦レベル")
    source=p.add_mutually_exclusive_group(required=True)
    source.add_argument("--input",help="出馬表の貼り付けテキストまたはJSON")
    source.add_argument("--rakuten-url",help="楽天競馬の大井出馬表URL")
    p.add_argument("--json-out",default="oi_stage2_result.json"); p.add_argument("--md-out",default="oi_stage2_result.md"); p.add_argument("--cache-dir",default=".cache/oi_stage2"); p.add_argument("--delay",type=float,default=.3)
    a=p.parse_args()
    if a.rakuten_url:
        card=fetch_rakuten_card(a.rakuten_url)
    else:
        card=parse_pasted_card(Path(a.input).read_text(encoding="utf-8"))
        # Enrich pasted Rakuten cards with official linked result IDs only after
        # exact horse-number/name validation against the corresponding card.
        if card.get("source_format")=="rakuten_pasted_text":
            card_url=rakuten_card_url(card["race"])
            if card_url:
                official=fetch_rakuten_card(card_url)
                pasted={(x["horse_number"],norm(x["horse_name"])) for x in card["race"]["runners"]}
                fetched={(x["horse_number"],norm(x["horse_name"])) for x in official["race"]["runners"]}
                if pasted==fetched:
                    card=official
                else:
                    card["enrichment_warning"]="楽天競馬公式出馬表と馬番・馬名が一致しないため、公式リンク補完を適用していません。"

    result=run_pipeline(card,NARClient(a.cache_dir,a.delay),parse_date(card["race"].get("race_date")))
    Path(a.json_out).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    Path(a.md_out).write_text(render_markdown(result),encoding="utf-8")
    print(json.dumps({"status":result["status"],"runners":len(result["all_runner_table"]),"references":result["reference_race_count"],"researched":result["reference_races_researched"],"profiles":result["profile_count"],"failures":len(result["failures"])},ensure_ascii=False))
if __name__=="__main__": main()
