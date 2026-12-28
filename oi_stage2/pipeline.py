from __future__ import annotations
import argparse, csv, hashlib, json, re, time, unicodedata
from collections import defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
import requests
from bs4 import BeautifulSoup

BASE="https://www.keiba.go.jp"
HEADERS={"User-Agent":"Mozilla/5.0 (compatible; OiStage2Research/1.0)"}
GRADES=("最上位","かなり高い","高い","標準","低い","とても低い","評価材料不足")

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

def finish_label(run):
    if run.get("finish") is not None:
        return f"{run['finish']}着"
    raw=norm(run.get("raw") or " ".join(run.get("raw_cells",[])))
    for label in ("取消","除外","中止","失格","落馬"):
        if label in raw:
            return label
    return "着順不明"

def _parse_rakuten_run(cell):
    dm=re.search(r"(?:20\d{2}[年/.-]\d{1,2}[月/.-]\d{1,2}|\d{2}\.\d{1,2}\.\d{1,2})",cell)
    if not dm: return None
    d=parse_date(dm.group())
    if not d: return None
    prefix=cell[:dm.start()]
    fm=re.search(r"^\s*(\d{1,2})\s+(?:稍重|不良|良|稍|重|不)(?:\s|$)",prefix)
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
        if not name: continue
        runs=[]
        for part in parts:
            run=_parse_rakuten_run(part)
            if run: runs.append(run)
        runners.append({"horse_number":int(m.group(1)),"horse_name":name,"past_runs":runs[:4]})
    if not runners:
        sample=raw[:1200].replace("\\n"," ") 
        first_bio=(raw[starts[0].start():].split("|")[3][:300] if starts else "no row start")
        raise ValueError(f"楽天競馬出馬表行を解析できません: starts={len(starts)} bio={first_bio!r} sample={sample!r}")
    nums=[x["horse_number"] for x in runners]
    if len(nums)!=len(set(nums)): raise ValueError("楽天競馬出馬表の馬番が重複しています")
    return {"race":{"track":"大井","race_date":target.isoformat() if target else None,
                    "race_no":int(rm.group(1)) if rm else None,"runners":runners},
            "source_format":"rakuten_pasted_text"}

def rakuten_card_url(race):
    d=parse_date(race.get("race_date")); rn=race.get("race_no")
    if not d or not rn or norm(race.get("track")) not in ("大井","大井競馬"): return None
    race_id=f"{d:%Y%m%d}20{int(rn):08d}"
    return f"https://keiba.rakuten.co.jp/race_card/list/RACEID/{race_id}"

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
    if not tables: raise ValueError("楽天競馬HTMLから前5走テーブルを特定できません")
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
            item["appearances"].append({"horse_number":h["horse_number"],"horse_name":h["horse_name"],"finish":run.get("finish"),"raw":run.get("raw")})
    return refs

def race_result_url(run):
    url=run.get("result_url") or run.get("url")
    if url and "keiba.go.jp" in url: return url
    d=parse_date(run.get("date") or run.get("race_date")); rn=run.get("race_no")
    track=norm(run.get("track"))
    # NAR k_babaCode lookup. Unsupported/unknown venue labels fail closed
    # instead of constructing a possibly incorrect result URL.
    codes={"帯広":3,"門別":6,"盛岡":10,"水沢":11,"浦和":18,"船橋":19,
           "大井":20,"川崎":21,"金沢":22,"笠松":23,"名古屋":24,
           "園田":27,"姫路":28,"高知":31,"佐賀":32}
    code=codes.get(track)
    if not d or not rn or not code: return None
    return f"{BASE}/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_babaCode={code}&k_raceDate={d:%Y%%2F%m%%2F%d}&k_raceNo={int(rn)}"

class NARClient:
    def __init__(self,cache_dir=".cache/oi_stage2",delay=.7,timeout=20):
        self.cache=Path(cache_dir); self.cache.mkdir(parents=True,exist_ok=True)
        self.delay,self.timeout=delay,timeout; self.session=requests.Session(); self.session.headers.update(HEADERS)
        self._resolution_cache={}
    def soup(self,url):
        host=urlparse(url).netloc
        if host not in ("www.keiba.go.jp","keiba.go.jp","sp.keiba.go.jp"):
            raise ValueError("NAR公式以外のURLは取得しません")
        p=self.cache/(hashlib.sha256(url.encode()).hexdigest()+".html")
        if p.exists():
            html=p.read_text(encoding="utf-8")
        else:
            # NAR's desktop host can return HTTP 404 to automated clients while
            # the official mobile host serves the same RaceMarkTable / horse
            # history page. Retry only on the official sp.keiba.go.jp host.
            candidates=[url]
            if host!="sp.keiba.go.jp":
                candidates.append(url.replace("://"+host,"://sp.keiba.go.jp",1))
            last_error=None
            for candidate in candidates:
                try:
                    r=self.session.get(candidate,timeout=self.timeout)
                    if r.status_code==404 and candidate!=candidates[-1]:
                        continue
                    r.raise_for_status()
                    r.encoding=r.apparent_encoding or "utf-8"
                    html=r.text
                    break
                except requests.RequestException as exc:
                    last_error=exc
                    if candidate==candidates[-1]:
                        raise
            else:
                if last_error: raise last_error
                raise RuntimeError("NAR公式ページを取得できません")
            p.write_text(html,encoding="utf-8")
            time.sleep(self.delay)
        return BeautifulSoup(html,"html.parser")
    def profile_link(self,tr):
        a=tr.find("a",href=re.compile(r"HorseMarkInfo.*k_lineageLoginCode"))
        return urljoin(BASE,a["href"]) if a else None

    def horse_profile_url(self,horse_name,race_date=None,sex_age=None,affiliation=None):
        # NAR race-result pages expose a HorseMarkInfo link for the winner only
        # on some layouts. Resolve the remaining top-five horses by exact-name
        # search, then disambiguate with birth year / sex-age / affiliation.
        name=norm(horse_name)
        if not name: return None
        d=parse_date(race_date)
        age_match=re.search(r"([牡牝セ])\s*(\d+)",norm(sex_age))
        birth_year=(d.year-int(age_match.group(2))) if d and age_match else ""
        params={"k_activeCode":"1","k_birthYear":str(birth_year),"k_dataKind":"1",
                "k_fatherHorse":"","k_fatherHorseCondition":"start","k_flag":"-1",
                "k_horseName":name,"k_horseNameCondition":"start","k_horsebelong":"*",
                "k_motherHorse":"","k_motherHorseCondition":"start","k_pageNum":"1"}
        url=BASE+"/KeibaWeb/DataRoom/RaceHorseList?"+urlencode(params)
        soup=self.soup(url)
        candidates=[]
        for tr in soup.find_all("tr"):
            a=tr.find("a",href=re.compile(r"HorseMarkInfo.*k_lineageLoginCode"))
            if not a or norm(a.get_text(" ",strip=True))!=name: continue
            cells=[norm(x.get_text(" ",strip=True)) for x in tr.find_all(["th","td"])]
            candidates.append({"url":urljoin(BASE,a["href"]),"cells":cells})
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
        codes={"帯広":3,"門別":6,"盛岡":10,"水沢":11,"浦和":18,"船橋":19,
               "大井":20,"川崎":21,"金沢":22,"笠松":23,"名古屋":24,
               "園田":27,"姫路":28,"高知":31,"佐賀":32}
        code=codes.get(track)
        if not d or not code: return []
        url=f"{BASE}/KeibaWeb/TodayRaceInfo/RaceList?k_babaCode={code}&k_raceDate={d:%Y%%2F%m%%2F%d}"
        soup=self.soup(url); out=[]
        for tr in soup.find_all("tr"):
            row_text=norm(tr.get_text(" ",strip=True))
            for a in tr.find_all("a",href=re.compile(r"RaceMarkTable")):
                href=urljoin(BASE,a["href"])
                q=parse_qs(urlparse(href).query)
                rn=(q.get("k_raceNo") or [None])[0]
                if not rn: continue
                dist=re.search(r"(\d{3,4})\s*m",row_text,re.I)
                nums=re.findall(r"(?<!\d)(\d{1,2})(?!\d)",row_text)
                out.append({"url":href,"race_no":int(rn),"text":row_text,
                            "distance":int(dist.group(1)) if dist else None,
                            "field_size":int(nums[-1]) if nums else None})
        return out

    def resolve_result_url(self,run):
        direct=race_result_url(run)
        if direct: return direct
        key="|".join(norm(run.get(k)) for k in ("date","track","distance","race_name","field_size"))
        if key in self._resolution_cache: return self._resolution_cache[key]
        name=norm(run.get("race_name")); distance=run.get("distance")
        if not name:
            self._resolution_cache[key]=None
            return None
        candidates=self.race_list(run)
        compact_name=re.sub(r"\s+","",name)
        matched=[x for x in candidates
                 if compact_name in re.sub(r"\s+","",x["text"])
                 and (not distance or x["distance"]==int(distance))]
        resolved=matched[0]["url"] if len(matched)==1 else None
        field_size=run.get("field_size")
        if len(matched)>1 and field_size:
            close=[x for x in matched if x.get("field_size") is not None
                   and abs(x["field_size"]-int(field_size))<=1]
            if len(close)==1: resolved=close[0]["url"]
        self._resolution_cache[key]=resolved
        return resolved

    def race_result(self,url):
        soup=self.soup(url); field=[]
        for table in soup.find_all("table"):
            header_cells=[]
            for tr in table.find_all("tr"):
                ths=tr.find_all("th")
                if ths:
                    header_cells=[norm(x.get_text(" ",strip=True)) for x in ths]
                    if any("馬名" in x for x in header_cells) and any("着順" in x for x in header_cells):
                        break
            pos_idx=next((i for i,x in enumerate(header_cells) if "着順" in x),0)
            name_idx=next((i for i,x in enumerate(header_cells) if "馬名" in x),None)
            for tr in table.find_all("tr"):
                cells=[norm(x.get_text(" ",strip=True)) for x in tr.find_all(["th","td"])]
                if len(cells)<5: continue
                pos=finish_no(cells[pos_idx] if pos_idx<len(cells) else cells[0])
                if pos is None or not 1<=pos<=5: continue
                name=(cells[name_idx] if name_idx is not None and name_idx<len(cells) else
                      next((x for x in cells[1:] if len(x)>1 and not re.fullmatch(r"[\d.:-]+",x)),None))
                if name and name not in header_cells:
                    field.append({"finish":pos,"horse_name":name,"profile_url":self.profile_link(tr),
                                  "sex_age":cells[5] if len(cells)>5 else None,
                                  "affiliation":cells[4] if len(cells)>4 else None,
                                  "horse_number":cells[2] if len(cells)>2 else None,
                                  "raw_cells":cells})
        unique={x["finish"]:x for x in field}
        return {"url":url,"field":[unique[k] for k in sorted(unique)],"top5_complete":len(unique)==5}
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
                # NAR horse-history table: when its responsive header is absent,
                # observed official row layout places 着順 at zero-based column 13.
                # The official HorseMarkInfo history table has a stable data-row
                # layout: date, venue, R, race title, class, distance, ...,
                # field size, frame, horse number, popularity, finish, time.
                # Header cells may be merged/reordered in responsive HTML, so
                # use the verified data column (index 13) before header fallback.
                finish=(finish_no(cells[13]) if len(cells)>13 else
                        finish_no(cells[finish_idx]) if finish_idx is not None and finish_idx<len(cells)
                        else finish_no(joined))
                hist.append({"date":d.isoformat(),"finish":finish,"raw_cells":cells})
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
    # Class base is calibrated so an ordinary same-class C3 placing is not
    # automatically treated as a failed race; class progression and placing
    # are both reflected. Keep unknown classes conservative.
    class_base=None
    tiers=((r"Jpn\s*[I１]",100),(r"Jpn\s*[II２]",98),(r"Jpn\s*[III３]",96),
           (r"S1|Ｓ１",94),(r"S2|Ｓ２",92),(r"S3|Ｓ３",90),(r"重賞",88),
           (r"オープン|ＯＰ|\bOP\b",85),(r"A1",82),(r"A2",78),
           (r"B1",75),(r"B2",70),(r"B3",65),(r"C1",60),(r"C2",55),(r"C3",50))
    for pattern,base in tiers:
        if re.search(pattern,raw,re.I): class_base=base; break
    placing={1:15,2:10,3:6,4:2,5:0}.get(p,-8)
    if class_base is None:
        return {1:70,2:60,3:52,4:45,5:40}.get(p,30)
    return max(0,min(100,class_base+placing))

def grade_reference(ref,race,profiles,target_date=None):
    if not race or not race.get("field"): return {"grade":"評価材料不足","score":None,"coverage":"参考レース結果未取得","coverage_complete":False,"evidence":[]}
    if len(race.get("field",[]))<5:
        return {"grade":"評価材料不足","score":None,"coverage":f"上位5頭の結果が揃わない: {len(race.get('field',[]))}/5頭","coverage_complete":False,"evidence":[]}
    evidence=[]; values=[]; cutoff=parse_date(target_date)
    for h in race["field"]:
        profile=profiles.get(h.get("profile_url")); refdate=parse_date(ref["run"].get("date"))
        later=[x for x in (profile or {}).get("history",[])
               if (parse_date(x.get("date")) or date.min)>(refdate or date.min)
               and (cutoff is None or (parse_date(x.get("date")) or date.min)<cutoff)
               and not _is_non_start(x)]
        later.sort(key=lambda x:x["date"])
        # The primary grade uses each top-five horse's first subsequent start,
        # not its best later result (which would cherry-pick a peak).
        next_result=later[0] if later else None
        next_points=_result_points(next_result) if next_result else None
        if next_points is not None: values.append(next_points)
        evidence.append({"horse_name":h["horse_name"],"finish":h["finish"],"profile_found":bool(profile),
                         "later_starts_found":len(later),"next_result":next_result,
                         "next_result_points":next_points,"best_later_result_points":next_points,
                         "later_results":later[:8]})
    no_followup=sum(1 for x in evidence if x["profile_found"] and x["later_starts_found"]==0)
    unresolved=sum(1 for x in evidence if not x["profile_found"])
    invalid=sum(1 for x in evidence if x["profile_found"] and x["later_starts_found"]>0 and x["best_later_result_points"] is None)
    coverage=f"{len(values)}/5頭の後続成績を採点、後続出走なし{no_followup}頭、プロフィール等未確認{unresolved+invalid}頭"
    coverage_complete=(unresolved+invalid)==0
    if len(values)<3:
        return {"grade":"評価材料不足","score":None,"coverage":coverage+"。判定に必要な採点対象3頭未満",
                "coverage_complete":coverage_complete,"evidence":evidence}
    breadth=sum(x>=56 for x in values)/len(values); avg=sum(values)/len(values); score=round(.65*avg+35*breadth,1)
    grade=("最上位" if score>=88 and breadth>=.8 else "かなり高い" if score>=78 and breadth>=.6 else "高い" if score>=67 and breadth>=.4 else "標準" if score>=52 else "低い" if score>=38 else "とても低い")
    return {"grade":grade,"score":score,"coverage":coverage,"coverage_complete":coverage_complete,"evidence":evidence}

def run_pipeline(card,client,target_date=None):
    race=card["race"]
    track=norm(race.get("track") or "大井")
    if track not in ("大井","大井競馬"):
        raise ValueError("大井専用の工程②です。他競馬場の出馬表は処理しません")
    race["track"]="大井"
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
    refs=build_reference_index(runners,target_date)
    results={}; profiles={}; failures=[]
    for k,ref in refs.items():
        url=client.resolve_result_url(ref["run"])
        if not url: failures.append({"reference":k,"reason":"日付・競馬場・競走番号または公式結果URL不足"}); continue
        try:
            result=client.race_result(url); results[k]=result
            for h in result["field"]:
                purl=h.get("profile_url")
                if not purl:
                    try:
                        purl=client.horse_profile_url(h["horse_name"],ref["run"].get("date"),
                                                     h.get("sex_age"),h.get("affiliation"))
                        h["profile_url"]=purl
                    except Exception as e:
                        failures.append({"horse":h["horse_name"],"reason":"NAR公式馬検索失敗: "+str(e)})
                if purl and purl not in profiles:
                    try: profiles[purl]=client.horse_profile(purl)
                    except Exception as e: failures.append({"horse":h["horse_name"],"url":purl,"reason":str(e)})
        except Exception as e: failures.append({"reference":k,"url":url,"reason":str(e)})
    grades={k:grade_reference(v,results.get(k),profiles,target_date) for k,v in refs.items()}
    table=[]
    for h in runners:
        cells=[]
        for i,run in enumerate(h.get("past_runs",[])[:4]):
            g=grades.get(race_key(run,h["horse_number"]),{"grade":"評価材料不足"})
            cells.append({"past":i+1,"race":run,"opponent_level":g["grade"],"score":g.get("score"),"coverage":g.get("coverage")})
        while len(cells)<4: cells.append({"past":len(cells)+1,"race":None,"opponent_level":"評価材料不足","score":None,"coverage":"過去走データなし"})
        table.append({"horse_number":h["horse_number"],"horse_name":h["horse_name"],"past_runs":cells})
    reference_races=[{"key":k,"run":v["run"],"appearances":v["appearances"],"result":results.get(k),"grade":grades[k]} for k,v in refs.items()]
    return {"race":race,"source":"NAR公式地方競馬情報サイト","reference_race_count":len(refs),"reference_races_researched":len(results),"profile_count":len(profiles),"failures":failures,"reference_grades":grades,"reference_races":reference_races,"all_runner_table":table,"status":"complete" if not failures and len(results)==len(refs) else "incomplete","assessment_status":"partial" if any(x["grade"]=="評価材料不足" or not x.get("coverage_complete",False) for x in grades.values()) else "complete","warning":"評価材料不足は未取得・不明。低評価に置換せず推測で補完しない。","input_enrichment_warning":card.get("enrichment_warning")}

def render_markdown(r):
    race=r["race"]
    lines=["# 大井 工程② 過去対戦レベル表",
           f"- 開催日: {race.get('race_date') or '不明'} / {race.get('race_no') or 'R不明'}",
           f"- 出走頭数: {len(race['runners'])} / 参考レース: {r['reference_race_count']} / 取得済: {r['reference_races_researched']}",
           f"- 馬プロフィール取得数: {r['profile_count']} / 未解決・取得失敗: {len(r['failures'])}",
           f"- データ取得状態: {r['status']} / 対戦レベル判定材料: {r.get('assessment_status','不明')}", "",
           "| 馬番・馬名 | 前走 | 2走前 | 3走前 | 4走前 |", "|---|---|---|---|---|"]
    for h in r["all_runner_table"]:
        vals=[]
        for x in h["past_runs"]:
            run=x["race"]
            if not run:
                vals.append("評価材料不足")
                continue
            date_text=run.get("date") or "日付不明"
            race_text=run.get("race_name") or run.get("distance") or "競走名不明"
            pos=finish_label(run)
            vals.append(f"{x['opponent_level']}（{date_text} {race_text} / {pos}）")
        lines.append(f"| {h['horse_number']} {h['horse_name']} | "+" | ".join(vals)+" |")
    lines += ["", "## 参考レース上位1〜5着馬の次走以降成績"]
    for ref in r.get("reference_races",[]):
        run=ref["run"]; grade=ref["grade"]
        label=" ".join(str(run.get(k) or "") for k in ("date","track","race_no","race_name","distance"))
        lines += ["", f"### {label}", f"- 対戦レベル: {grade['grade']} / 点数: {grade.get('score') if grade.get('score') is not None else '算定不可'} / 根拠範囲: {grade.get('coverage','不明')}"]
        if ref.get("appearances"):
            lines.append("- 対象出走馬: "+", ".join(f"{x['horse_number']} {x['horse_name']}（{finish_label(x)}）" for x in ref["appearances"]))
        for ev in grade.get("evidence",[]):
            later=ev.get("later_results",[])
            nxt=ev.get("next_result")
            if nxt:
                cells=nxt.get("raw_cells",[])
                race_name=(cells[3] if len(cells)>3 else "レース名不明")
                class_name=(cells[4] if len(cells)>4 else "")
                follow=f"次走 {nxt.get('date','日付不明')} {nxt.get('finish') if nxt.get('finish') is not None else '?'}着 {race_name} {class_name}".strip()
                rest=later[1:5]
                if rest:
                    follow += " / その後: " + "; ".join(f"{x.get('date','日付不明')} {x.get('finish') if x.get('finish') is not None else '?'}着 {' '.join(x.get('raw_cells',[])[1:5])}" for x in rest)
            else:
                follow="次走以降の成績を取得できず"
            lines.append(f"- {ev['finish']}着 {ev['horse_name']}: {follow}")
    lines += ["", "## 取得失敗・未解決"]
    if r["failures"]:
        lines += [f"- {x}" for x in r["failures"][:50]]
    else:
        lines.append("- なし")
    lines.append("- 評価材料不足は未取得・不明を示し、低評価へ置換していません。")
    return "\n".join(lines)

def main():
    p=argparse.ArgumentParser(description="大井専用 工程② 過去対戦レベル")
    source=p.add_mutually_exclusive_group(required=True)
    source.add_argument("--input",help="出馬表の貼り付けテキストまたはJSON")
    source.add_argument("--rakuten-url",help="楽天競馬の大井出馬表URL")
    p.add_argument("--json-out",default="oi_stage2_result.json"); p.add_argument("--md-out",default="oi_stage2_result.md"); p.add_argument("--cache-dir",default=".cache/oi_stage2"); p.add_argument("--delay",type=float,default=.7)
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
