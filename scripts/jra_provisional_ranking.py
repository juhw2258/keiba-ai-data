#!/usr/bin/env python3
"""Create per-race provisional ability rankings from JRA official data.

This first production pipeline version scores every available past run and
integrates the separately calculated opponent-level scores. Missing evidence is
never invented: neutral placeholders and coverage flags are emitted.
"""
from __future__ import annotations
import argparse, json, re, unicodedata
from pathlib import Path
import jra_opponent_scoring as opponent

def number(value):
    m=re.search(r"\d+",str(value or ""))
    return int(m.group()) if m else None

def gap_lengths(detail):
    m=re.search(r"\(([^)]+)\)",str(detail or ""))
    if not m:return None
    s=unicodedata.normalize("NFKC",m.group(1)).strip()
    if s in {"ハナ","アタマ","クビ"}: return {"ハナ":0.05,"アタマ":0.1,"クビ":0.15}[s]
    # JRA prints mixed margins such as "１ 1/2" (one and a half lengths).
    mixed=re.search(r"(\d+)\s+(\d+)\s*/\s*(\d+)",s)
    if mixed:return (int(mixed.group(1))+int(mixed.group(2))/int(mixed.group(3)))*0.2
    f=re.search(r"(\d+)\s*/\s*(\d+)",s)
    if f:return int(f.group(1))/int(f.group(2))*0.2
    f=re.search(r"(\d+(?:\.\d+)?)",s)
    return float(f.group(1))*0.2 if f else None

def score_past_run(row, race, race_level):
    pos=number(row.get("finish"))
    field=race.get("runners") or race.get("field",[])
    n=len(field)
    placing=100*(1-(pos-1)/max(1,n-1)) if pos and n else 50.0
    gap=gap_lengths(row.get("result_detail"))
    gap_score=max(0,min(100,90-gap*18)) if gap is not None else 50.0
    tier=opponent.class_tier(race.get("race_summary",""))
    class_score=opponent.CLASS_POINTS[tier]
    # Required six dimensions; verified inputs only. Unavailable dimensions stay neutral.
    dimensions={
      "走破内容":(25,0.60*placing+0.20*gap_score+0.20*class_score,"着順・着差・レース格"),
      "着差":(15,gap_score,"着差"),
      "位置取り":(15,50.0,"未取得：個別通過順位"),
      "ペース・展開":(15,50.0,"未取得：区間ラップ・ペース"),
      "走りの質・余力":(15,50.0,"未取得：余力・仕掛け・映像評価"),
      "不利条件":(15,50.0,"未取得：不利・ロスの検証"),
    }
    raw=sum(weight*value/100 for weight,value,_ in dimensions.values())
    # Race level is an additional bounded adjustment, not a substitute for performance.
    adj=max(-5,min(5,(race_level-50)*0.10))
    score=max(0,min(100,raw+adj))
    missing=[name for name,(_,_,status) in dimensions.items() if status.startswith("未取得")]
    return round(score,1),{
      "finish":pos,"field_size":n,"gap_lengths":gap,"race_level":race_level,
      "class_tier":tier,"dimension_points":{k:round(w*v/100,2) for k,(w,v,_) in dimensions.items()},
      "missing_evidence":missing,"race_level_adjustment":round(adj,2)
    }

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--source",default="jra_week_data.json")
    p.add_argument("--opponent-data",default="jra_opponent_data.json")
    p.add_argument("--opponents",default="jra_opponent_scored.json")
    p.add_argument("--workouts",default="")
    p.add_argument("--output",default="jra_provisional_ranking.json")
    a=p.parse_args()
    src=json.loads(Path(a.source).read_text(encoding="utf-8"))
    raw=json.loads(Path(a.opponent_data).read_text(encoding="utf-8"))
    opp=json.loads(Path(a.opponents).read_text(encoding="utf-8"))
    raw_refs={(r.get("race_url") or r.get("url")):r for r in raw.get("reference_races",[]) if (r.get("race_url") or r.get("url"))}
    scored_refs={r.get("race_url"):r for r in opp.get("reference_races",[])}
    horse_strengths={}
    for h in opp.get("horses",[]):
      horse_strengths[(str(h.get("horse_number")),h.get("horse_name"))]=h
    workouts={}
    if a.workouts:
      w=json.loads(Path(a.workouts).read_text(encoding="utf-8"))
      workouts={str(k):v for k,v in w.get("horses",{}).items()}
    races=src.get("races",[]) or ([src["race"]] if src.get("race") else [])
    out_races=[]
    for race in races:
      rows=[]
      for h in race.get("runners",[]):
        hs=horse_strengths.get((str(h.get("horse_number")),h.get("horse_name")),{})
        levels={x.get("race_url"):x for x in hs.get("reference_races",[])}
        runs=[]
        for past in h.get("recent_history",[])[:4]:
          url=past.get("race_result_url")
          rawrace=raw_refs.get(url,{})
          row=next((x for x in (rawrace.get("runners") or rawrace.get("field",[])) if x.get("horse_name")==h.get("horse_name")),None)
          if row is None:
            # No matching official result row: do not fabricate a performance score.
            runs.append({"race_summary":past.get("race_summary"),"score":None,"status":"missing_runner_result"})
            continue
          race_score=levels.get(url,{}).get("race_strength_score",50.0)
          val,evidence=score_past_run(row,rawrace,race_score)
          runs.append({"race_summary":past.get("race_summary"),"race_url":url,"score":val,"evidence":evidence})
        vals=[x["score"] for x in runs if x.get("score") is not None]
        avg=sum(vals)/len(vals) if vals else None
        peak=max(vals) if vals else None
        recent=next((x["score"] for x in runs if x.get("score") is not None),None)
        trend=(runs[0]["score"]-runs[-1]["score"]) if len(runs)>=2 and runs[0].get("score") is not None and runs[-1].get("score") is not None else None
        workout=workouts.get(str(h.get("horse_number"))) or workouts.get(h.get("horse_name"))
        workout_score=workout.get("score") if isinstance(workout,dict) else None
        try: workout_score=float(workout_score) if workout_score is not None else None
        except (TypeError,ValueError): workout_score=None
        # Explicitly keep non-JRA workout/condition evidence unavailable unless supplied.
        # Provisional ability is based on past runs; workouts/conditions are not silently imputed.
        provisional=(0.60*avg+0.25*peak+0.15*recent) if vals else None
        if provisional is not None and workout_score is not None:
          provisional=0.90*provisional+0.10*workout_score
        rows.append({
          "horse_number":h.get("horse_number"),"horse_name":h.get("horse_name"),
          "past_run_peak":round(peak,1) if peak is not None else None,
          "past_run_average":round(avg,1) if avg is not None else None,
          "recent_score":round(recent,1) if recent is not None else None,
          "trend":round(trend,1) if trend is not None else None,
          "opponent_level_average":hs.get("opponent_level_average"),
          "opponent_level_peak":hs.get("opponent_level_peak"),
          "workout_score":workout_score,"condition_fit_score":None,
          "provisional_score":round(provisional,1) if provisional is not None else None,
          "past_runs":runs,
          "coverage":{"past_runs":len(vals),"required_past_runs":min(4,len(h.get("recent_history",[]))),
            "workout":"provided" if workout_score is not None else "not_available",
            "condition_fit":"not_scored","lap_pace":"not_structured",
            "positioning":"not_structured","trip_trouble":"not_verified"}
        })
      ranked=[x for x in rows if x["provisional_score"] is not None]
      ranked.sort(key=lambda x:(x["provisional_score"],x["past_run_average"] or 0,x["past_run_peak"] or 0),reverse=True)
      for i,x in enumerate(ranked,1):x["rank"]=i
      for x in rows:
        if x["provisional_score"] is None:x["rank"]=None
      out_races.append({"date":race.get("date") or src.get("requested_date"),"venue":race.get("venue"),
        "race_number":race.get("race_number"),"race_title":race.get("race_title") or race.get("race_label"),
        "runner_count":len(rows),"ranked_count":len(ranked),"ranking":ranked+
        [x for x in rows if x["rank"] is None]})
    out={"schema_version":"0.2.0","source":"JRA official race cards/results/horse profiles",
      "generated_at":src.get("generated_at"),"status":"PARTIAL_EVIDENCE",
      "purpose":"All-race provisional ability ranking pipeline. Scores are emitted only for matched official past-run records.",
      "ranking_formula":"0.60*past-run average + 0.25*past-run peak + 0.15*most recent past-run score; optional verified workout score applies a 10% blend.",
      "limitations":["Individual corner positions and sectional/lap pace are not yet parsed into horse-level evidence.",
        "Condition-fit needs structured target race surface/distance/course/going/track-bias fields.",
        "JRA public source currently supplies no verified workout score in this pipeline; workout_score remains null unless a documented input file is provided.",
        "Trip/effort/trouble needs verified structured data and is not guessed."],
      "races":out_races}
    Path(a.output).write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"status":out["status"],"races":len(out_races),
      "runners":sum(x["runner_count"] for x in out_races),
      "ranked":sum(x["ranked_count"] for x in out_races),"output":a.output},ensure_ascii=False))
if __name__=="__main__":main()
