"""Oi/NAR adapter for the independent Stage-2 qualitative opponent method.

This is deliberately isolated from JRA files. It mirrors the ordinal evidence
rules of scripts/jra_qualitative_opponent_levels.py while translating NAR
HorseMarkInfo history rows into the common evidence concepts.
"""
from __future__ import annotations
import re
import unicodedata
from datetime import date

LEVELS = ("最上位", "かなり高い", "高い", "標準", "低い", "とても低い", "評価材料不足")

def norm(value):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()

def finish(value):
    m = re.search(r"(\d+)", str(value or ""))
    return int(m.group(1)) if m else None

def as_date(value):
    s = str(value or "")
    m = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", s)
    if not m:
        return None
    try: return date(*(int(x) for x in m.groups()))
    except ValueError: return None

def row_text(row):
    return norm(" ".join(str(x) for x in (row.get("raw_cells") or [])) + " " + str(row.get("raw") or ""))

def tier(row):
    s = row_text(row)
    if re.search(r"Jpn\s*(?:I(?!I)|1)|S1|G[123]|重賞", s, re.I): return "elite"
    if re.search(r"Jpn\s*(?:II|III|2|3)|S[23]|G[23]|オープン|ＯＰ|\bOP\b|A1|A2|A3|B1|B2|B3", s, re.I): return "strong"
    if re.search(r"C1|C2|C3", s, re.I): return "ordinary"
    return "unknown"

def achievement_counts(rows):
    elite = strong = ordinary = 0
    for row in rows:
        p = finish(row.get("finish"))
        if p is None: continue
        t = tier(row)
        if t == "elite" and p <= 3: elite += 1
        elif t == "strong" and p <= 3: strong += 1
        elif p == 1 or (p <= 3 and t == "ordinary"): ordinary += 1
    return elite, strong, ordinary

def verified_history(profile, ref_date, cutoff):
    out = []
    for row in (profile or {}).get("history", []):
        d = as_date(row.get("date"))
        raw = row_text(row)
        # Withdrawals/exclusions are not starts; DNF/disqualification are real results.
        if re.search(r"取消|除外", raw) and not re.search(r"中止|失格|落馬", raw):
            continue
        if not d or d >= cutoff or d == ref_date: continue
        if ref_date and d < ref_date:
            out.append(row)
        elif ref_date and d > ref_date:
            out.append(row)
    return sorted(out, key=lambda x: str(x.get("date") or ""))

def own_adjustment(target):
    p = finish(target.get("finish"))
    detail = row_text(target)
    mm = re.search(r"\((\d+(?:\.\d+)?)\)", detail)
    margin = float(mm.group(1)) if mm else None
    extreme = bool(re.search(r"大差|１０馬身|二桁馬身", detail))
    if p is None: return 0
    if p == 1: return 1
    if p <= 3: return 1 if margin is not None and margin <= .2 and not extreme else 0
    if p <= 5: return 1 if margin is not None and margin <= .2 else 0
    if p >= 10 or extreme: return -2
    if margin is not None and margin <= .2: return 0
    return -1

def assess(reference, target_name, target_result, profiles, cutoff_date):
    field = (reference or {}).get("field") or []
    ref_date = as_date((reference or {}).get("run", {}).get("date"))
    cutoff = as_date(cutoff_date)
    if not field or not ref_date or not cutoff:
        return {"grade":"評価材料不足","reason":"公式結果・基準日・対象日を確認できない。","top5_followup":[],"evidence_status":"missing"}
    target = norm(target_name)
    matches = [h for h in field if norm(h.get("horse_name")) == target]
    subject = matches[0] if len(matches) == 1 else None
    top5 = []
    histories = {}
    for h in sorted(field, key=lambda x: finish(x.get("finish")) or 99):
        url = h.get("profile_url")
        profile = profiles.get(url) if url else None
        hist = verified_history(profile, ref_date, cutoff)
        histories[norm(h.get("horse_name"))] = hist
        if finish(h.get("finish")) in (1,2,3,4,5):
            nexts = [x for x in hist if (as_date(x.get("date")) or ref_date) > ref_date]
            immediate = nexts[0] if nexts else None
            top5.append({
                "finish":finish(h.get("finish")), "horse_name":h.get("horse_name"),
                "next_start_date": immediate.get("date") if immediate else None,
                "next_start_race_name": " ".join((immediate.get("raw_cells") or [])[1:5]) if immediate else None,
                "next_start_finish":finish(immediate.get("finish")) if immediate else None,
                "followup_status":"verified" if immediate else ("no_later_start_by_cutoff" if profile else "profile_unverified"),
                "verified_next_starts":[{"date":x.get("date"),"finish":finish(x.get("finish")),
                    "race_name":" ".join((x.get("raw_cells") or [])[1:5])} for x in nexts[:8]]
            })
    if subject is None:
        return {"grade":"評価材料不足","reason":"対象馬を参考レースの公式結果と一意に照合できない。",
                "top5_followup":top5,"evidence_status":"identity_unverified"}
    rivals = [h for h in field if norm(h.get("horse_name")) != target]
    counts = [achievement_counts(histories.get(norm(h.get("horse_name")), [])) for h in rivals]
    elite = sum(x[0] for x in counts); strong = sum(x[1] for x in counts); ordinary = sum(x[2] for x in counts)
    verified = sum(bool(histories.get(norm(h.get("horse_name")))) for h in rivals)
    if verified == 0:
        return {"grade":"評価材料不足","reason":"相手馬の対象日までの公式競走履歴を確認できない。","top5_followup":top5,"evidence_status":"insufficient"}
    if elite >= 2 or (elite >= 1 and strong >= 2):
        base=0; basis="相手に重賞級・上級条件の上位実績が複数確認できる。"
    elif elite >= 1 or strong >= 3:
        base=1; basis="相手に重賞級または上級条件の上位実績が確認できる。"
    elif strong >= 1 or ordinary >= 3:
        base=2; basis="相手に上級条件の上位実績、または複数の勝ち上がり実績がある。"
    elif ordinary >= 1 or verified >= max(3, len(rivals)//3):
        base=3; basis="相手に勝ち上がり実績はあるが、上級条件実績は限定的。"
    else:
        base=4; basis="確認できた相手の上位実績が少ない。"
    adjustment=own_adjustment(target_result)
    idx=max(0,min(5,base-adjustment))
    broad_weak=(base==4 and verified>=max(5,len(rivals)//2) and elite==0 and strong==0 and ordinary==0)
    idx=5 if broad_weak else min(idx,4)
    return {
        "grade":LEVELS[idx], "reason":basis+f" 対象馬自身は{finish(subject.get('finish')) or '着順未確認'}着。"+("本人の結果を反映した。" if finish(subject.get("finish")) else "本人の結果補正は行っていない。"),
        "evidence_status":"assessed","opponents_checked":len(rivals),
        "opponents_with_verified_history":verified,"elite_achievements":elite,
        "strong_achievements":strong,"ordinary_achievements":ordinary,
        "subject_finish":finish(subject.get("finish")),"subject_adjustment":adjustment,
        "top5_followup":top5,"numeric_score":None,
        "limitations":"NAR公式HorseMarkInfoの確認済み履歴のみ使用。対象レース日より後かつ対象レース日以前の情報に限定。"
    }
