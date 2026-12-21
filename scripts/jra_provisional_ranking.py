#!/usr/bin/env python3
"""Build a transparent provisional ability ranking from JRA-only race data.

The engine never fabricates missing lap, sectional, trip, condition or workout
evidence. It emits component scores, coverage and explicit unavailable flags.
"""
from __future__ import annotations
import argparse, json, re
from collections import defaultdict
from datetime import date
from pathlib import Path
import jra_opponent_scoring as opponent

def as_float(value):
    try: return float(value)
    except (TypeError, ValueError): return None

def finish_num(value):
    m=re.search(r"\d+",str(value or ""))
    return int(m.group()) if m else None

def parse_gap(detail):
    s=str(detail or "")
    # Common JRA display: time (margin) / final-3F
    m=re.search(r"\(([^)]+)\)",s)
    if not m: return None
    token=m.group(1).strip()
    if token in ("ハナ","アタマ","クビ"): return {"ハナ":0.05,"アタマ":0.1,"クビ":0.15}[token]
    frac=re.search(r"(\d+)\s*/\s*(\d+)",token)
    if frac: return int(frac.group(1))/int(frac.group(2))*0.2
    m=re.search(r"(\d+(?:\.\d+)?)",token)
    return float(m.group(1))*0.2 if m else None

def result_time(detail):
    m=re.search(r"(?<!\d)(\d{1,2}):(\d{2}\.\d)",str(detail or ""))
    return int(m.group(1))*60+float(m.group(2)) if m else None

def race_tier(summary):
    return opponent.class_tier(summary)

def score_run(runner, race, ref_score):
    finish=finish_num(runner.get("finish"))
    field=race.get("field",[])
    n=max(1,len(field))
    # Rank percentile gives credit for field size without pretending finish is ability.
    rank_score=100*(1-(finish-1)/max(1,n-1)) if finish else 50
    gap=parse_gap(runner.get("result_detail"))
    gap_score=max(0,min(100,90-gap*18)) if gap is not None else 50
    # Race level is a measured reference-race input, scaled as an adjustment,
    # not a direct rank override.
    tier=race_tier(race.get("race_summary",""))
    tier_base=opponent.CLASS_POINTS[tier]
    performance=0.55*rank_score+0.25*gap_score+0.20*tier_base
    # Six required dimensions. Missing structured evidence is neutral and flagged.
    components={
      "走破内容": round(25*performance/100,2),
      "着差": round(15*gap_score/100,2),
      "位置取り": 7.5, # Neutral until individual corner positions are parsed.
      "ペース・展開": 7.5, # Neutral until lap/pace data are available.
      "走りの質・余力": 7.5, # Neutral; requires video/sectional or verified comment.
      "不利条件": 7.5, # Neutral; no verified trouble annotation.
    }
    # Integrate opponent race level without letting it dictate ability rank.
    level_adjust=(ref_score-50)*0.10
    total=max(0,min(100,sum(components.values())+level_adjust))
    evidence={
      "finish":finish,"field_size":n,"gap_lengths":gap,
      "race_tier":tier,"race_level_score":ref_score,
      "available":["着順","レース格","過去対戦レベル"] + (["着差"] if gap is not None else []),
      "missing":["個別通過順位","区間ラップ/ペース","余力/不利の検証情報"],
    }
    return round(total,1),evidence

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--source",default="jra_week_data.json")
    p.add_argument("--opponents",default="jra_opponent_scored.json")
    p.add_argument("--workouts",default="")
    p.add_argument("--output",default="jra_provisional_ranking.json")
    a=p.parse_args()
    src=json.loads(Path(a.source).read_text(encoding="utf-8"))
    opp=json.loads(Path(a.opponents).read_text(encoding="utf-8"))
    # Reference race scores keyed by official result URL.
    ref_scores={x.get("race_url"):x for x in opp.get("scored_reference_races",[])}
    # The existing v1.3 output stores race scores under reference_races.
    if not ref_scores:
      ref_scores={x.get("race_url"):x for x in opp.get("reference_races",[]) if "strength_score" in x}
    ref_by_url={x.get("race_url"):x for x in opp.get("horse_race_strengths",[])}
    workouts={}
    if a.workouts:
      w=json.loads(Path(a.workouts).read_text(encoding="utf-8"))
      workouts={str(k):v for k,v in w.get("horses",{}).items()}
    races=src.get("races",[])
    if not races and src.get("race"): races=[src["race"]]
    output_races=[]
    for race in races:
      runners=race.get("runners",[])
      scored=[]
      for h in runners:
        history=h.get("recent_history",[])[:4]
        run_rows=[]
        for past in history:
          url=past.get("race_result_url")
          ref=ref_by_url.get(url,{})
          score=ref.get("race_strength_score",50.0)
          race_obj=next((r for r in opp.get("reference_races",[]) if r.get("race_url")==url),{})
          # Find the actual runner row in the unique reference race field.
          row=next((x for x in race_obj.get("field",[]) if x.get("horse_name")==h.get("horse_name")),{})
          if not row:
            row={"finish":None,"result_detail":""}
          value,evidence=score_run(row,race_obj,score)
          run_rows.append({"race_summary":past.get("race_summary",""),"date":past.get("date"),"score":value,"evidence":evidence})
        vals=[x["score"] for x in run_rows]
        avg=sum(vals)/len(vals) if vals else 50.0
        peak=max(vals) if vals else 50.0
        trend=(vals[0]-vals[-1]) if len(vals)>=2 else None
        workout=workouts.get(str(h.get("horse_number"))) or workouts.get(h.get("horse_name"))
        workout_score=as_float(workout.get("score")) if isinstance(workout,dict) else None
        # If no workout data is supplied, do not invent a training score.
        # Provisional score uses observed ability and marks workout as missing.
        condition=50.0 # neutral placeholder; target race metadata/condition evidence is not yet parsed.
        base=0.65*avg+0.20*peak+0.15*condition
        final=base if workout_score is None else 0.90*base+0.10*workout_score
        scored.append({
          "horse_number":h.get("horse_number"),"horse_name":h.get("horse_name"),
          "past_run_peak":round(peak,1) if vals else None,
          "past_run_average":round(avg,1) if vals else None,
          "recent_score":vals[0] if vals else None,
          "trend":round(trend,1) if trend is not None else None,
          "opponent_level_average":ref_by_url.get(history[0].get("race_result_url"),{}).get("race_strength_score") if history else None,
          "workout_score":workout_score,"condition_fit_score":None,
          "provisional_score":round(final,1),"past_runs":run_rows,
          "coverage":{"past_runs":len(run_rows),"workout":"available" if workout_score is not None else "not_provided",
            "condition_fit":"not_scored_target_conditions_missing",
            "lap_pace":"not_structured","trip_trouble":"not_verified"}
        })
      scored.sort(key=lambda x:(x["provisional_score"],x["past_run_average"] or 0,x["past_run_peak"] or 0),reverse=True)
      for i,x in enumerate(scored,1): x["rank"]=i
      output_races.append({"race_date":race.get("date") or src.get("requested_date"),"venue":race.get("venue"),"race_number":race.get("race_number"),"race_title":race.get("race_title") or race.get("race_label"),"runner_count":len(scored),"ranking":scored})
    out={"schema_version":"0.1.0","source":"JRA official data","generated_at":src.get("generated_at"),
      "status":"PARTIAL_EVIDENCE" if any(x["coverage"]["workout"]!="available" or x["coverage"]["condition_fit"]!="scored" for r in output_races for x in r["ranking"]) else "COMPLETE",
      "method":"Past-run scoring prototype; missing dimensions remain neutral and are explicitly flagged. Not a full 12-stage production model yet.",
      "races":output_races}
    Path(a.output).write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"status":out["status"],"races":len(output_races),"runners":sum(x["runner_count"] for x in output_races),"output":a.output},ensure_ascii=False))

if __name__=="__main__": main()
