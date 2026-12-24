#!/usr/bin/env python3
"""Create per-race provisional ability rankings from JRA official data.

This first production pipeline version scores every available past run and
integrates the separately calculated opponent-level scores. Missing evidence is
never invented: unknown dimensions are omitted and evidence coverage is emitted.
"""
from __future__ import annotations
import argparse, json, re, unicodedata, math, copy
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
import jra_opponent_scoring as opponent

def condition_stage_requires_partial(going_condition_coverage):
    """Going must be known; unavailable historical draw comparisons are optional."""
    try:
        return float(going_condition_coverage) < 1.0
    except (TypeError, ValueError):
        return True


def track_surface_key(surface):
    if surface == "芝":
        return "turf"
    if surface in {"ダート", "ダ"}:
        return "dirt"
    return None


def number(value):
    m=re.search(r"\d+",str(value or ""))
    return int(m.group()) if m else None


def match_runner_result(field, horse):
    """Match a horse across different races by normalized identity, not race-local number.

    A horse's saddlecloth number changes from race to race. Prefer its unique
    normalized name; use the number only when the caller has no horse name.
    If a supplied name cannot be matched, fail closed rather than selecting a
    different horse that happened to carry the same number in that past race.
    """
    rows = list(field or [])
    target_name = re.sub(
        r"\s+", " ",
        unicodedata.normalize("NFKC", str(horse.get("horse_name") or ""))
    ).strip()
    if target_name:
        matches = [
            row for row in rows
            if re.sub(
                r"\s+", " ",
                unicodedata.normalize("NFKC", str(row.get("horse_name") or ""))
            ).strip() == target_name
        ]
        return matches[0] if len(matches) == 1 else None

    target_number = number(horse.get("horse_number"))
    if target_number is None:
        return None
    matches = [row for row in rows if number(row.get("horse_number")) == target_number]
    return matches[0] if len(matches) == 1 else None

@lru_cache(maxsize=32768)
def parse_final_3f(value):
    """Parse only plausible JRA final-3F values, never trailing unrelated fields."""
    text=str(value or "").replace("\xa0"," ")
    m=re.search(r"/\s*(\d{2}\.\d)\s*/\s*\d{2,3}\s*$",text)
    if not m:
        m=re.search(r"/\s*(\d{2}\.\d)\s*$",text)
    if not m:
        return None
    result=float(m.group(1))
    return result if 30.0 <= result <= 45.0 else None

@lru_cache(maxsize=32768)
def gap_lengths(detail):
    # JRA opponent rows may contain earlier parentheses such as "(初出走)".
    # Only accept the parenthesis immediately following the official race time.
    text=unicodedata.normalize("NFKC",str(detail or "")).replace("\xa0"," ")
    m=re.search(r"\d+:\d{2}\.\d+\s*\(([^)]+)\)\s*/",text)
    if not m:
        m=re.search(r"\d+:\d{2}\.\d+\s*\(([^)]+)\)",text)
    if not m:return None
    s=unicodedata.normalize("NFKC",m.group(1)).strip()
    if s in {"ハナ","アタマ","クビ"}: return {"ハナ":0.05,"アタマ":0.1,"クビ":0.15}[s]
    # JRA prints mixed margins such as "１ 1/2" (one and a half lengths).
    mixed=re.search(r"(\d+)\s+(\d+)\s*/\s*(\d+)",s)
    if mixed:return int(mixed.group(1))+int(mixed.group(2))/int(mixed.group(3))
    f=re.search(r"(\d+)\s*/\s*(\d+)",s)
    if f:return int(f.group(1))/int(f.group(2))
    f=re.search(r"(\d+(?:\.\d+)?)",s)
    return float(f.group(1)) if f else None

def beaten_lengths_from_winner(row, race):
    """Calculate cumulative distance behind the winner, counting dead heats once."""
    field = race.get("runners") or race.get("field", [])
    target_pos = number(row.get("finish"))
    if target_pos is None or not field:
        return None
    matched_runner = match_runner_result(field, row)
    target_index = field.index(matched_runner) if matched_runner is not None else None
    if target_index is None:
        return None

    groups = {}
    for runner in field:
        position = number(runner.get("finish"))
        if position is not None:
            groups.setdefault(position, []).append(runner)
    if 1 not in groups or target_pos not in groups:
        return None

    # JRA skips rank numbers after a dead heat (e.g. 1, 2, 2, 4).
    # Validate that every skipped placing is explained by a tie, not missing rows.
    expected_position = 1
    for position in sorted(groups):
        if position != expected_position:
            return None
        expected_position = position + len(groups[position])

    if target_pos == 1:
        if len(groups[1]) > 1:
            return 0.0
        later_positions = [p for p in sorted(groups) if p > 1]
        if not later_positions:
            return None
        positions_to_sum = [later_positions[0]]
    else:
        positions_to_sum = [p for p in sorted(groups) if 1 < p <= target_pos]

    total = 0.0
    for position in positions_to_sum:
        tied_runners = groups[position]
        # A dead-heat companion may print "(同着)" instead of a second margin.
        # Use the single valid segment for that placing, never add it twice.
        segments = [gap_lengths(runner.get("result_detail")) for runner in tied_runners]
        valid_segments = [value for value in segments if value is not None]
        if valid_segments:
            total += valid_segments[0]
        elif all("同着" in str(runner.get("result_detail") or "") for runner in tied_runners):
            continue
        else:
            return None
    return round(total, 3)


@lru_cache(maxsize=32768)
def parse_elapsed_seconds(value):
    """Parse an individual JRA finish time from a result-detail string."""
    m = re.search(r"(\d+):(\d{2}\.\d)", unicodedata.normalize("NFKC", str(value or "")))
    return int(m.group(1)) * 60 + float(m.group(2)) if m else None


def opponent_weight_for_race(summary):
    """Return the agreed opponent-level share for the class of a past race."""
    text = unicodedata.normalize("NFKC", str(summary or ""))
    if "2歳" in text:
        return 0.40
    tier = opponent.class_tier(text)
    if tier in {"MAIDEN", "1WIN"} and "3歳" in text:
        return 0.30
    if tier == "1WIN":
        return 0.30
    return 0.25


def class_experience_score(history, target_race_summary):
    """Score proven class readiness; higher-class participation alone is insufficient."""
    target_tier = opponent.class_tier(target_race_summary)
    order = {"DEBUT": 0, "MAIDEN": 1, "1WIN": 2, "2WIN": 3,
             "3WIN": 4, "OPEN": 5, "LISTED": 6, "G3": 7, "G2": 8, "G1": 9}
    target_level = order.get(target_tier)
    if target_level is None:
        return None, {"status": "target_class_unknown"}
    scores, evidence = [], []
    for item in (history or [])[:4]:
        summary = str(item.get("race_summary") or "")
        tier = opponent.class_tier(summary)
        level = order.get(tier)
        if level is None:
            continue
        result = unicodedata.normalize("NFKC", str(item.get("result_summary") or ""))
        match = re.search(r"(\d+)\s*着", result)
        finish = int(match.group(1)) if match else None
        if finish is None:
            continue
        class_delta = level - target_level
        base = 50.0 + class_delta * 5.0
        placing_bonus = {1: 24.0, 2: 19.0, 3: 14.0, 4: 7.0, 5: 3.0}.get(finish, -min(20.0, finish * 1.5))
        scores.append(max(0.0, min(100.0, base + placing_bonus)))
        evidence.append({"race": summary, "class_tier": tier, "finish": finish,
                         "score": round(scores[-1], 1)})
    if not scores:
        return None, {"status": "no_verified_class_result", "evidence": []}
    best, average = max(scores), sum(scores) / len(scores)
    return round(0.70 * best + 0.30 * average, 1), {
        "status": "scored", "evidence": evidence,
        "best": round(best, 1), "average": round(average, 1)
    }


def score_past_run(row, race, race_level=None, past_summary="", race_level_coverage=1.0, horse_history=None, target_race_summary="", separate_opponent_level=False):
    """Score a past run only from verified evidence; non-starters are not performances."""
    finish_text = str(row.get("finish") or "")
    normalized_finish = unicodedata.normalize("NFKC", finish_text).strip()
    if (
        re.search(r"除外|取消|発走除外", finish_text)
        or re.match(r"^(?:除|取)", normalized_finish)
    ):
        return None, {
            "finish": None,
            "scoring_status": "not_started",
            "not_scored_reason": "除外・取消のため実際の走行なし",
            "missing_evidence": ["走破内容", "着差", "位置取り", "ペース・展開", "走りの質・余力", "不利・条件面"],
            "verified_weight": 0,
            "verified_coverage_pct": 0.0,
            "minimum_verified_weight": 40,
            "dimension_points": {name: None for name in ("走破内容", "走破タイム", "着差", "位置取り", "ペース・展開", "走りの質・余力", "不利・条件面", "クラス実績")},
            "dimension_raw_scores": {name: None for name in ("走破内容", "走破タイム", "着差", "位置取り", "ペース・展開", "走りの質・余力", "不利・条件面", "クラス実績")},
        }
    if re.search(r"中止|失格", finish_text):
        # A DNF/DSQ is not a normal performance score, but it remains an
        # actual start and must still be included in stage-four race-shape
        # coverage whenever official lap and corner evidence exists.
        corners = row.get("corner_positions") or {}
        third = number(corners.get("3"))
        fourth = number(corners.get("4"))
        metrics = race.get("race_metrics") or {}
        position_evidence = {}
        if third is not None and fourth is not None:
            position_evidence = {
                "3コーナー": third,
                "4コーナー": fourth,
                "位置上昇": third - fourth,
                "finish_status": finish_text,
            }
        pace_evidence = {}
        if (
            metrics.get("lap_data_verified")
            and metrics.get("pace_shape")
            and third is not None
            and fourth is not None
        ):
            pace_evidence = {
                "pace_shape": metrics["pace_shape"],
                "early_position": third,
                "late_position": fourth,
                "position_change": third - fourth,
                "finish_status": finish_text,
                "finish_position_unavailable": True,
            }
        missing = ["完走着順", "走破内容", "着差", "走りの質・余力", "不利・条件面"]
        if not position_evidence:
            missing.append("位置取り")
        if not pace_evidence:
            missing.append("ペース・展開")
        dimensions = ("走破内容", "走破タイム", "着差", "位置取り", "ペース・展開", "走りの質・余力", "不利・条件面", "クラス実績")
        return None, {
            "finish": None,
            "scoring_status": "incomplete_run",
            "not_scored_reason": "中止・失格のため通常の完走成績として採点しない。ただし実際の出走として工程④の確認対象に含める",
            "missing_evidence": missing,
            "verified_weight": 0,
            "verified_coverage_pct": 0.0,
            "minimum_verified_weight": 40,
            "dimension_points": {name: None for name in dimensions},
            "dimension_raw_scores": {name: None for name in dimensions},
            "position_evidence": position_evidence,
            "pace_evidence": pace_evidence,
            "trouble_evidence": {"status": "not_scored_incomplete_run"},
        }
    pos=number(row.get("finish"))
    field=race.get("runners") or race.get("field",[])
    n=len(field)
    placing=100*(1-(pos-1)/max(1,n-1)) if pos and n else None
    gap=beaten_lengths_from_winner(row,race)
    gap_score=max(0,min(100,90-gap*18)) if gap is not None else None
    performance_score=placing
    horse_time=parse_elapsed_seconds(row.get("result_detail"))
    field_times=[parse_elapsed_seconds(x.get("result_detail")) for x in field]
    valid_times=[x for x in field_times if x is not None]
    time_score=None
    time_evidence={}
    if horse_time is not None and len(valid_times)>=3:
        faster=sum(1 for value in valid_times if value>horse_time)
        ties=sum(1 for value in valid_times if abs(value-horse_time)<0.05)
        time_score=100.0*((faster+0.5*ties)/len(valid_times))
        time_evidence={"elapsed_seconds":round(horse_time,2),"field_time_count":len(valid_times),
                       "faster_horses":faster,"tied_horses":ties,
                       "method":"同一レース内の走破時計順位"}
    class_score,class_evidence=class_experience_score(horse_history,target_race_summary)

    corners=row.get("corner_positions") or {}
    # Never substitute one corner for the other: doing so invents a zero
    # movement and can falsely certify the race-shape review.
    early=number(corners.get("3"))
    late=number(corners.get("4"))
    position_score=None
    position_status="未取得：3・4コーナーの両方の個別通過順位"
    position_evidence={}
    if early is not None and late is not None and n:
        advance=early-late
        frontness=(n-late)/max(1,n-1)
        # Reward both a useful position entering the straight and the ability
        # to advance; a front-runner holding position must not score as neutral.
        position_score=max(0,min(100,60+advance*3+frontness*20))
        position_status="検証済み：3・4コーナー位置と位置変化"
        position_evidence={"3コーナー":early,"4コーナー":late,"位置上昇":advance,
                           "直線入口位置":round(frontness,3)}

    metrics=race.get("race_metrics") or {}
    pace_shape=metrics.get("pace_shape")
    pace_score=None
    pace_status="未取得：公式区間ラップ・ペース"
    pace_evidence={}
    if metrics.get("lap_data_verified") and pace_shape and early is not None and pos is not None and n:
        early_ratio=(early-1)/max(1,n-1)
        if pace_shape=="前傾":
            pace_score=78.0 if early_ratio<=0.25 and pos<=3 else 35.0 if early_ratio<=0.25 and pos>n/2 else 62.0 if early_ratio>=0.6 and pos<=3 else 50.0
        elif pace_shape=="後傾":
            pace_score=78.0 if early_ratio>=0.6 and pos<=3 else 35.0 if early_ratio>=0.6 and pos>n/2 else 62.0 if early_ratio<=0.25 and pos<=3 else 50.0
        else:
            pace_score=50.0
        pace_status="検証済み：公式ラップと通過順"
        pace_evidence={"pace_shape":pace_shape,"early_position_ratio":round(early_ratio,3)}

    final_3f=row.get("final_3f")
    if final_3f is not None:
        try:
            final_3f=float(final_3f)
        except (TypeError,ValueError):
            final_3f=None
        if final_3f is not None and not 30.0 <= final_3f <= 45.0:
            final_3f=None
    if final_3f is None:
        final_3f=parse_final_3f(row.get("result_detail",""))
    field_3fs=[]
    for runner in field:
        value=runner.get("final_3f")
        if value is not None:
            try:
                value=float(value)
            except (TypeError,ValueError):
                value=None
            if value is not None and not 30.0 <= value <= 45.0:
                value=None
        if value is None:
            value=parse_final_3f(runner.get("result_detail",""))
        if value is not None:
            field_3fs.append(float(value))
    effort_score=None
    effort_status="未取得：個別上り3F比較"
    effort_evidence={}
    if final_3f is not None and len(field_3fs)>=3:
        slower=sum(1 for x in field_3fs if x>float(final_3f))
        ties=sum(1 for x in field_3fs if abs(x-float(final_3f))<0.05)
        effort_score=100*((slower+0.5*ties)/max(1,len(field_3fs)))
        effort_status="検証済み：出走馬内の上り3F順位"
        effort_evidence={"final_3f":float(final_3f),"field_final_3f_count":len(field_3fs),"slower_horses":slower,"tied_horses":ties}

    # Match JRA's official race-event notes to the affected horse. A checked
    # section with no horse-specific note is recorded as checked-but-unreported,
    # not scored as proof of a clean trip.
    horse_name = str(row.get("horse_name") or "")
    horse_number = number(row.get("horse_number"))
    matched_events = []
    adverse_terms = re.compile(r"出遅れ|躓|接触|挟まれ|進路が狭|不利|寄られ|故障|落馬|異常歩様|競走中止|前が壁")
    for raw_event in race.get("race_events", []) or []:
        event = str(raw_event)
        normalized_event = unicodedata.normalize("NFKC", event)
        victim_match = bool(
            horse_number is not None
            and re.search(rf"被害馬\s*[：:]\s*0*{horse_number}番", normalized_event)
        )
        named_adversity = bool(
            horse_name and horse_name in normalized_event and adverse_terms.search(normalized_event)
        )
        if victim_match or named_adversity:
            matched_events.append({
                "text": event,
                "relation": "named_victim" if victim_match else "named_horse_adverse_event",
            })
    legacy_incident = adverse_terms.search(f"{past_summary} {row.get('result_detail','')}")
    race_events_checked = bool(race.get("race_events_checked"))
    if matched_events:
        trouble_score = 65.0
        trouble_status = "JRA公式の競走中の出来事等で馬別の不利関連記録を確認"
        trouble_evidence = {"status": "official_adverse_event_found", "events": matched_events}
    elif legacy_incident:
        trouble_score = 65.0
        trouble_status = "JRA公式過去走欄に不利関連記録あり"
        trouble_evidence = {
            "status": "official_adverse_note_found",
            "official_incident_text": legacy_incident.group(0),
        }
    elif race_events_checked:
        trouble_score = None
        if race.get("race_events_status") == "not_published":
            trouble_status = "JRA公式結果ページを確認。競走中の出来事等の欄は掲載なし"
            trouble_evidence = {
                "status": "official_section_not_published",
                "events_checked": 0,
            }
        else:
            # No horse-specific event is not evidence that the trip was clean.
            # Keep adversity unknown and re-normalize the other verified dimensions.
            trouble_score = None
            trouble_status = "JRA公式の競走中の出来事等を確認。馬別の不利記録なし（不利の有無は不明）"
            trouble_evidence = {
                "status": "official_section_checked_no_specific_adverse_record",
                "evidence_basis": "no_horse_specific_adverse_record_published",
                "score_interpretation": "不利の有無は不明。採点せず他の確認済み項目で再正規化",
                "events_checked": len(race.get("race_events", []) or []),
            }
    else:
        trouble_score = None
        trouble_status = "未取得：JRA公式の競走中の出来事等を未確認"
        trouble_evidence = {"status": "official_section_not_available"}

    try:
        race_level=float(race_level) if race_level is not None else None
    except (TypeError,ValueError):
        race_level=None
    try:
        race_level_coverage=float(race_level_coverage) if race_level_coverage is not None else 0.0
    except (TypeError,ValueError):
        race_level_coverage=0.0
    # Evidence confidence shrinks uncertain race-level scores toward neutral.
    confidence_scale=min(1.0,max(0.0,race_level_coverage)/0.5)
    trusted_race_level=(
        50.0+(race_level-50.0)*confidence_scale
        if race_level is not None else None
    )
    dimensions={
      "走破内容":(20,performance_score,"着順・レース内での走破内容"),
      "走破タイム":(15,time_score,"同一レース内の個別走破時計順位"),
      "着差":(10,gap_score,"勝ち馬からの着差"),
      "位置取り":(10,position_score,position_status),
      "ペース・展開":(10,pace_score,pace_status),
      "走りの質・余力":(10,effort_score,effort_status),
      "不利・条件面":(10,trouble_score,trouble_status),
      "クラス実績":(15,class_score,"今回の目標クラスに対する過去の好走実績"),
    }
    available_weight=sum(weight for weight,value,_ in dimensions.values() if value is not None)
    own_score=(
        sum(weight*value for weight,value,_ in dimensions.values() if value is not None)/available_weight
        if available_weight else None
    )
    # For a 2yo target race, opponent quality is a separate horse-level 40% component.
    # Do not blend it into each individual past run: doing so double-counts and
    # makes the agreed 60/40 target-race allocation impossible to audit.
    opponent_weight=0.0 if separate_opponent_level else opponent_weight_for_race(race.get("race_summary",""))
    integrated_score=own_score
    if not separate_opponent_level and own_score is not None and trusted_race_level is not None:
        integrated_score=own_score*(1.0-opponent_weight)+trusted_race_level*opponent_weight
    score=max(0,min(100,integrated_score)) if integrated_score is not None and available_weight>=40 else None
    missing=[name for name,(_,value,_) in dimensions.items() if value is None]
    return (round(score,1) if score is not None else None),{
      "finish":pos,"field_size":n,"gap_lengths":gap,"race_level":race_level,
      "own_performance_score":round(own_score,1) if own_score is not None else None,
      "opponent_level_weight":opponent_weight,
      "opponent_level_separate_component":bool(separate_opponent_level),
      "integrated_score":round(integrated_score,1) if integrated_score is not None else None,
      "dimension_points":{
          k:(round(w*v/available_weight,2) if v is not None and available_weight else None)
          for k,(w,v,_) in dimensions.items()
      },
      "dimension_raw_scores":{k:(round(v,1) if v is not None else None) for k,(_,v,_) in dimensions.items()},
      "missing_evidence":missing,"verified_weight":available_weight,
      "verified_coverage_pct":round(available_weight,1),
      "minimum_verified_weight":40,
      "scoring_status":"scored" if score is not None else "insufficient_verified_evidence",
      "race_level_coverage":round(race_level_coverage,3),
      "race_level_confidence_scale":round(confidence_scale,3),
      "confidence_adjusted_race_level":round(trusted_race_level,1) if trusted_race_level is not None else None,
      "time_evidence":time_evidence,"class_experience_evidence":class_evidence,
      "position_evidence":position_evidence,"pace_evidence":pace_evidence,
      "effort_evidence":effort_evidence,"trouble_evidence":trouble_evidence
    }


def history_retrieval_is_complete(horse: dict, race_title: str = "",
                                    race_conditions: dict | None = None) -> bool:
    """Require official confirmation of how many starts exist and all required result links."""
    runs = horse.get("past_runs", []) or []
    coverage = horse.get("coverage") or {}
    required = int(coverage.get("required_past_runs", 0) or 0)
    total_starts = horse.get("history_total_starts")
    if horse.get("history_checked") is not True or total_starts is None:
        return False
    try:
        expected = min(4, max(0, int(total_starts)))
    except (TypeError, ValueError):
        return False
    if required != expected or len(runs) < expected:
        return False
    # A listed start without a resolvable official result is not a retrieved run.
    if any(
        run.get("status") == "missing_runner_result"
        or not run.get("race_url")
        for run in runs[:expected]
    ):
        return False
    if expected > 0:
        return True
    conditions = race_conditions or {}
    race_context = f"{race_title} {conditions.get('class', '')}"
    # Zero prior JRA starts is a verified not-applicable case when the
    # official horse profile was checked and the collector explicitly applied
    # the JRA-only scope. This includes transferred horses whose recent starts
    # were all outside JRA; those local results are never scored as JRA form.
    if (
        horse.get("history_source") == "official_horse_profile"
        and horse.get("history_scope") == "JRA_official_only"
    ):
        return True
    # Legacy/new-maiden inputs remain accepted only with an official profile.
    return horse.get("history_source") == "official_horse_profile" and (
        "新馬" in race_context or "未勝利" in race_context
    )


def target_materials_complete(source: dict, race: dict) -> bool:
    """Validate target identity, conditions and the complete official runner field."""
    # The target race card itself is the authority for stage one.
    # Profile lookup failures belong to stage two and must not invalidate a
    # correctly retrieved target field.
    if source.get("source") != "JRA official website":
        return False
    if source.get("manual_input") and source["manual_input"].get("verified") is not True:
        return False
    if source.get("manual_input") and race.get("manual_input_verified") is not True:
        return False
    race_cname = race.get("cname")
    card_errors = [
        error for error in (source.get("errors") or [])
        if error.get("kind") == "race_card"
        and (not race_cname or error.get("cname") == race_cname)
    ]
    if card_errors:
        return False
    date_text = str(race.get("date") or source.get("requested_date") or "")
    digits = "".join(ch for ch in date_text if ch.isdigit())
    if len(digits) != 8 or race.get("venue") not in {
        "札幌", "函館", "福島", "新潟", "東京", "中山",
        "中京", "京都", "阪神", "小倉",
    }:
        return False
    try:
        datetime.strptime(digits[:8], "%Y%m%d")
    except ValueError:
        return False
    race_number = number(race.get("race_number"))
    if race_number is None or not 1 <= race_number <= 12:
        return False
    conditions = race.get("conditions") or {}
    if conditions.get("surface") not in {"芝", "ダート", "ダ"}:
        return False
    distance = number(conditions.get("distance_m"))
    if distance is None or distance <= 0:
        return False
    going = conditions.get("going")
    if going not in (None, "") and going not in {"良", "稍重", "重", "不良"}:
        return False
    # The stage audit is built from ranked output rows, while the source
    # collector uses runners. Accept either verified representation.
    runners = race.get("runners") or race.get("ranking") or []
    if not runners:
        return False
    numbers = [number(item.get("horse_number")) for item in runners]
    names = [str(item.get("horse_name") or "").strip() for item in runners]
    normalized_names = [
        re.sub(r"\s+", " ", unicodedata.normalize("NFKC", name)).strip()
        for name in names
    ]
    if any(value is None or value < 1 for value in numbers) or any(not value for value in normalized_names):
        return False
    if len(set(numbers)) != len(numbers) or len(set(normalized_names)) != len(normalized_names):
        return False
    declared_count = race.get("runner_count")
    if declared_count is not None and int(declared_count) != len(runners):
        return False
    manual = source.get("manual_input") or {}
    if manual:
        target = manual.get("target") or {}
        if (
            str(target.get("date", "")) != digits[:8]
            or target.get("venue") != race.get("venue")
            or int(target.get("race_number") or 0) != int(race.get("race_number") or 0)
            or int(manual.get("runner_count") or 0) != len(runners)
        ):
            return False
    return True


def followup_is_not_applicable(item: dict) -> bool:
    """Only a successfully checked absence of later starts is not applicable."""
    return (
        item.get("followup_basis") == "no_next_start"
        and item.get("evidence_status") == "no_later_start_in_profile_history"
    )


def past_run_pace_analysis_complete(run: dict) -> bool:
    """A flat completed run needs both verified pace and positional evidence."""
    evidence = run.get("evidence") or {}
    position = evidence.get("position_evidence") or {}
    return bool(
        evidence.get("pace_evidence")
        and position.get("3コーナー") is not None
        and position.get("4コーナー") is not None
        and "ペース・展開" not in (evidence.get("missing_evidence") or [])
    )


def past_run_self_analysis_complete(run: dict) -> bool:
    """Stage 5 requires own-performance evidence and an explicit trip review.

    Obstacle races do not publish the same lap/closing-split evidence as flat
    races. Pace and final-3F evidence are therefore non-applicable there, not
    missing data that should block completion.
    """
    evidence = run.get("evidence") or {}
    raw = evidence.get("dimension_raw_scores") or {}
    is_obstacle = "障害" in str(run.get("race_summary") or "")
    required = (
        ("走破内容", "位置取り")
        if is_obstacle else
        ("走破内容", "位置取り", "ペース・展開")
    )
    # A margin parser may legitimately return unknown when the official result
    # page does not publish a parseable gap. It is still reviewed if the
    # scorer explicitly records 着差 in missing_evidence; never fill it in.
    missing = evidence.get("missing_evidence") or []
    margin_reviewed = raw.get("着差") is not None or "着差" in missing
    trouble_status = (evidence.get("trouble_evidence") or {}).get("status")
    trouble_checked = trouble_status in {
        "official_adverse_event_found",
        "official_adverse_note_found",
        "official_section_checked_no_specific_adverse_record",
        "official_section_not_published",
    }
    effort_checked = bool(evidence.get("effort_evidence")) or is_obstacle
    return bool(
        run.get("score") is not None
        and all(raw.get(name) is not None for name in required)
        and margin_reviewed
        and effort_checked
        and trouble_checked
    )


def past_run_eight_dimension_complete(run: dict) -> bool:
    """Stage 8 accepts evidence-weighted scoring; unknown dimensions stay unscored.

    A past run is countable when the scorer emitted a valid score from at least
    the configured minimum verified weight. Missing dimensions (notably
    adversity when no horse-specific official incident exists) are not filled
    with neutral points; the remaining verified dimensions are re-normalized.
    """
    evidence = run.get("evidence") or {}
    if run.get("score") is None or evidence.get("scoring_status") in {
        "not_started", "incomplete_run",
    }:
        return False
    try:
        verified = float(evidence.get("verified_weight") or 0)
        minimum = float(evidence.get("minimum_verified_weight") or 40)
    except (TypeError, ValueError):
        return False
    return verified >= minimum


# Backward-compatible alias for existing callers/tests; scoring now has eight dimensions.
past_run_six_dimension_complete = past_run_eight_dimension_complete


def aggregate_past_run_scores(runs, use_peak_in_composite=True):
    """Aggregate the latest four starts while discounting weakly evidenced scores.

    The peak is always retained as a separate field for role/contender review.
    For two-year-old target races, callers disable peak weighting so the
    ability input is the recent-four average only; other races retain the
    historical evidence-adjusted 75/25 average/peak composite.
    """
    scored_rows = []
    for row in (runs or [])[:4]:
        if row.get("score") is None:
            continue
        evidence = row.get("evidence")
        if evidence is None:
            confidence = 1.0
        else:
            try:
                verified = float(evidence.get("verified_weight") or 0)
                minimum = float(evidence.get("minimum_verified_weight") or 40)
            except (AttributeError, TypeError, ValueError):
                continue
            if (
                evidence.get("scoring_status") not in (None, "scored")
                or verified < minimum
            ):
                continue
            confidence = max(0.0, min(1.0, verified / 100.0))
        if confidence > 0:
            scored_rows.append((row, float(row["score"]), confidence))
    if not scored_rows:
        return {
            "average": None, "peak": None, "composite": None, "latest": None,
            "trend": None, "consistency": None, "used": 0,
            "evidence_coverage": 0.0,
        }
    total_confidence = sum(confidence for _, _, confidence in scored_rows)
    average = sum(score * confidence for _, score, confidence in scored_rows) / total_confidence
    peak_row, peak, peak_confidence = max(scored_rows, key=lambda item: item[1])
    # A weakly evidenced outlier cannot contribute its full 25% peak bonus.
    supported_peak = average + (peak - average) * peak_confidence
    latest = scored_rows[0][1]
    trend = scored_rows[0][1] - scored_rows[-1][1] if len(scored_rows) >= 2 else None
    variance = sum(confidence * (score - average) ** 2
                   for _, score, confidence in scored_rows) / total_confidence
    consistency = max(0.0, min(100.0, 100.0 - variance ** 0.5 * 2.0))
    return {
        "average": round(average, 1),
        "peak": round(peak, 1),
        "composite": round(0.75 * average + 0.25 * supported_peak, 1) if use_peak_in_composite else round(average, 1),
        "composite_method": "average_75_peak_25" if use_peak_in_composite else "average_only_peak_retained_separately",
        "latest": round(latest, 1),
        "trend": round(trend, 1) if trend is not None else None,
        "consistency": round(consistency, 1),
        "used": len(scored_rows),
        "evidence_coverage": round(100.0 * total_confidence / len(scored_rows), 1),
        "peak_evidence_confidence": round(peak_confidence, 3),
    }


def history_before_target_date(history, target_date):
    """Keep only date-verified starts strictly earlier than the target race, newest first."""
    target_digits = re.sub(r"\D", "", str(target_date or ""))[:8]
    if len(target_digits) != 8:
        # Without a verified target date, no historical row can be proven to
        # predate the prediction. Fail closed to prevent future-data leakage.
        return []
    eligible = []
    for item in history or []:
        summary = str(item.get("race_summary", "")).replace("\xa0", " ")
        result = str(item.get("result_summary", ""))
        normalized_result = unicodedata.normalize("NFKC", result).strip()
        if (
            re.search(r"除外|取消|発走除外", summary + " " + result)
            or re.match(r"^(?:除|取)", normalized_result)
        ):
            continue
        match = re.search(
            r"(20\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日",
            summary,
        )
        if not match:
            continue
        item_digits = match.group(1) + f"{int(match.group(2)):02d}" + f"{int(match.group(3)):02d}"
        if item_digits < target_digits:
            eligible.append((item_digits, item))
    eligible.sort(key=lambda pair: pair[0], reverse=True)
    unique = []
    seen = set()
    for item_date, item in eligible:
        result_url = str(item.get("race_result_url") or "").strip()
        identity = (
            ("url", result_url) if result_url
            else ("summary", item_date, re.sub(r"\s+", " ", str(item.get("race_summary") or "")).strip())
        )
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(item)
    return unique


def is_two_year_old_race(race):
    """Detect every 2yo target category, not only debut/maiden."""
    text = unicodedata.normalize("NFKC", " ".join(str(x or "") for x in (
        race.get("race_title"), race.get("race_label"),
        (race.get("conditions") or {}).get("age_class"),
        (race.get("conditions") or {}).get("race_class"),
        (race.get("conditions") or {}).get("class"),
    )))
    text = re.sub(r"\\s+", "", text)
    return "2歳" in text


def is_two_year_old_new_or_maiden(race):
    """Workout-context detector; separate from the all-2yo ability formula."""
    if not is_two_year_old_race(race):
        return False
    text = unicodedata.normalize("NFKC", " ".join(str(x or "") for x in (
        race.get("race_title"), race.get("race_label"),
        (race.get("conditions") or {}).get("race_class"),
        (race.get("conditions") or {}).get("class"),
    )))
    return bool(re.search(r"新馬|未勝利", text))


def opponent_evidence_confidence(horse_strength, career_starts=None):
    """Convert opponent-evidence completeness into the agreed 0.25/0.50/0.75/1.00 reliability.

    A low opponent score is not treated as missing evidence: only coverage and
    the confidence/verified coverage of the scored reference races affect r.
    """
    horse_strength = horse_strength or {}
    try:
        starts = int(career_starts) if career_starts is not None else int(
            horse_strength.get("reference_race_count") or 0
        )
    except (TypeError, ValueError):
        starts = int(horse_strength.get("reference_race_count") or 0)
    try:
        total = int(horse_strength.get("reference_race_count") or 0)
        scored = int(horse_strength.get("scored_reference_race_count") or 0)
    except (TypeError, ValueError):
        total, scored = 0, 0
    try:
        coverage = float(horse_strength.get("opponent_level_coverage") or 0.0)
    except (TypeError, ValueError):
        coverage = 0.0
    refs = horse_strength.get("reference_races") or []
    confidence_values = {"高": 1.0, "中": 0.7, "低": 0.4}
    confidences = [
        confidence_values.get(item.get("race_strength_confidence"), 0.0)
        for item in refs if item.get("race_strength_score") is not None
    ]
    component_coverages = []
    for item in refs:
        if item.get("race_strength_score") is None:
            continue
        try:
            component_coverages.append(float(item.get("race_strength_coverage") or 0.0))
        except (TypeError, ValueError):
            component_coverages.append(0.0)
    mean_confidence = sum(confidences) / len(confidences) if confidences else 0.0
    mean_component_coverage = (
        sum(component_coverages) / len(component_coverages)
        if component_coverages else 0.0
    )
    if scored == 0 or coverage < 0.5:
        reliability = 0.25
    elif starts <= 1:
        reliability = (
            0.75 if coverage >= 1.0 and mean_confidence >= 0.7
            and mean_component_coverage >= 0.5 else 0.50
        )
    elif coverage >= 1.0 and mean_confidence >= 0.7 and mean_component_coverage >= 0.5:
        reliability = 1.0
    elif (
        coverage >= 0.75
        and mean_confidence >= 0.7
        and mean_component_coverage >= 0.5
    ):
        reliability = 0.75
    else:
        reliability = 0.50
    return {
        "reliability": reliability,
        "career_starts": starts,
        "reference_race_count": total,
        "scored_reference_race_count": scored,
        "coverage": round(coverage, 3),
        "mean_reference_confidence": round(mean_confidence, 3),
        "mean_verified_component_coverage": round(mean_component_coverage, 3),
        "status": (
            "insufficient_opponent_evidence" if reliability == 0.25 else
            "partial_opponent_evidence" if reliability in (0.50, 0.75) else
            "sufficient_opponent_evidence"
        ),
    }


def combine_two_year_old_ability_score(past_run_score, opponent_level_score, reliability=1.0):
    """Apply the agreed evidence-confidence adjustment to the 2yo 60/40 base split."""
    if past_run_score is None or opponent_level_score is None:
        return None
    r = max(0.0, min(1.0, float(reliability)))
    opponent_weight = 0.40 * r
    past_run_weight = 1.0 - opponent_weight
    return round(past_run_weight * float(past_run_score) + opponent_weight * float(opponent_level_score), 1)


def combine_ability_score(base, condition_fit, workout, strong_workout=False, workout_confidence=1.0):
    """Training is displayed independently and never changes the provisional ability score."""
    condition_weight = 0.05 if condition_fit is not None and base is not None else 0.0
    if base is None:
        return None, 0.0
    score = base * (1.0-condition_weight)
    if condition_weight:
        score += float(condition_fit) * condition_weight
    return round(score, 1), 0.0


def resolve_target_going(target_conditions, declared_going):
    """Keep race-specific official going; use daily track page only to fill a missing value."""
    existing = target_conditions.get("going")
    if existing not in (None, ""):
        conflict = bool(declared_going and str(existing) != str(declared_going))
        return existing, conflict
    if declared_going:
        target_conditions["going"] = declared_going
    return target_conditions.get("going"), False


def enrich_condition_history(history, raw_reference_races):
    """Restore full official race conditions from the already deduplicated JRA result pages."""
    enriched = []
    for past in (history or [])[:4]:
        item = dict(past)
        url = item.get("race_result_url")
        reference = (raw_reference_races or {}).get(url, {}) if url else {}
        if reference:
            # Horse-profile history may already contain compact condition
            # details. Replace it only when the fetched official result page
            # actually exposes both surface and distance.
            official_summary = str(reference.get("race_summary") or "")
            has_surface = bool(re.search(r"(芝|ダート|ダ)", official_summary))
            has_distance = bool(re.search(r"[\d,]{3,5}\s*(?:メートル|ｍ|m)", official_summary))
            if has_surface and has_distance:
                item["race_summary"] = official_summary
                item["official_race_title"] = reference.get("race_title", "")
                item["race_metrics"] = reference.get("race_metrics", {})
        enriched.append(item)
    return enriched


def score_condition_fit(history, target_conditions, target_venue):
    if not history or not target_conditions:
        return None, {"status": "not_available"}
    target_surface=target_conditions.get("surface")
    target_distance=target_conditions.get("distance_m")
    target_going=target_conditions.get("going")
    if not target_surface or not target_distance:
        return None, {"status": "target_conditions_incomplete"}
    scores=[]
    evidence=[]
    for past in history[:4]:
        summary=f"{past.get('race_summary','')} {past.get('result_summary','')}"
        surface_match=re.search(r"(芝|ダート|ダ)(?:\s*[:：]?\s*(良|稍重|重|不良))?", summary)
        distance_match=re.search(
            r"(?:コース\s*[：:]?\s*)?([\d,]{3,5})\s*(?:メートル|ｍ|m)",
            summary,
        )
        if not surface_match or not distance_match:
            # Legacy compact forms such as "芝1600" remain supported.
            compact_match=re.search(r"(芝|ダート|ダ)\s*([\d,]{3,5})", summary)
            if not compact_match:
                continue
            surface_text=compact_match.group(1)
            past_distance=int(compact_match.group(2).replace(",",""))
        else:
            surface_text=surface_match.group(1)
            past_distance=int(distance_match.group(1).replace(",",""))
        past_surface="ダート" if surface_text == "ダ" else surface_text
        points=30 if past_surface==target_surface else 0
        distance_gap=abs(past_distance-int(target_distance))
        points += 30 if distance_gap<=200 else 20 if distance_gap<=400 else 10 if distance_gap<=600 else 0
        venue_match=bool(target_venue and target_venue in summary)
        points += 20 if venue_match else 0
        going_match = None
        if target_going:
            going_match_result = re.search(
                r"(?<![ぁ-んァ-ヶ一-龠])(稍重|不良|良|重)(?![ぁ-んァ-ヶ一-龠])",
                summary,
            )
            past_going = going_match_result.group(1) if going_match_result else None
            going_match = past_going == target_going
            points += 10 if going_match else 0
        direction_match = None
        variant_match = None
        same_course_configuration = None
        target_direction = target_conditions.get("direction")
        target_variant = target_conditions.get("course_variant")
        course_match = re.search(
            r"[（(](?:芝|ダート|ダ)[・･](右|左)(?:\s*(内|外))?[）)]",
            summary,
        )
        if course_match:
            past_direction, past_variant = course_match.groups()
            direction_match = past_direction == target_direction if target_direction else None
            variant_match = past_variant == target_variant if target_variant and past_variant else None
            if direction_match is not None and variant_match is not None:
                same_course_configuration = direction_match and variant_match
                points += 10 if same_course_configuration else 0
        scores.append(points)
        evidence.append({
            "surface":past_surface,"distance_m":past_distance,
            "distance_gap_m":distance_gap,"same_venue":venue_match,
            "same_going":going_match if target_going else None,
            "direction_match":direction_match,
            "course_variant_match":variant_match,
            "same_course_configuration":same_course_configuration,
            "match_score":points,
        })
    if not scores:
        return None, {"status": "past_conditions_not_parsed"}
    return round(sum(scores)/len(scores),1), {
        "status":"scored","runs_compared":len(scores),"run_evidence":evidence,
        "target":target_conditions,
    }


def running_style_profile(past_runs):
    ratios=[]
    for run in past_runs:
        evidence=run.get("evidence",{})
        pos=evidence.get("position_evidence",{})
        early=number(pos.get("3コーナー")) or number(pos.get("4コーナー"))
        field_size=number(evidence.get("field_size"))
        if early is not None and field_size is not None and field_size>1:
            ratios.append((early-1)/max(1,field_size-1))
    if not ratios:
        return None,None,0
    avg=sum(ratios)/len(ratios)
    style=("逃げ" if avg<=0.15 else "先行" if avg<=0.35 else
           "差し" if avg<=0.65 else "追込")
    return style,round(avg,3),len(ratios)


def forecast_pace(rows):
    profiles=[]
    for row in rows:
        style,ratio,count=running_style_profile(row.get("past_runs",[]))
        row["running_style"]=style
        row["running_style_position_ratio"]=ratio
        row["running_style_evidence_count"]=count
        row["running_style_confidence"]="高" if count>=3 else "中" if count==2 else "低" if count==1 else "未取得"
        profiles.append((row,style,ratio,count))
    known=[x for x in profiles if x[2] is not None]
    n=len(rows)
    coverage=len(known)/n if n else 0.0
    leaders=sum(1 for _,_,ratio,_ in known if ratio<=0.15)
    forward=sum(1 for _,_,ratio,_ in known if ratio<=0.35)
    if len(known)<3 or coverage<0.30:
        scenario="材料不足"
    elif leaders>=3 or forward>=math.ceil(n*0.40):
        scenario="ハイペース想定"
    elif leaders<=1 and forward<=math.ceil(n*0.20):
        scenario="スローペース想定"
    else:
        scenario="ミドルペース想定"
    fit_map={
        "ハイペース想定":{"逃げ":50,"先行":58,"差し":84,"追込":90},
        "スローペース想定":{"逃げ":90,"先行":85,"差し":62,"追込":52},
        "ミドルペース想定":{"逃げ":70,"先行":78,"差し":82,"追込":74},
    }
    for row,style,ratio,count in profiles:
        row["pace_fit_score"]=fit_map.get(scenario,{}).get(style) if style else None
    return {
        "scenario":scenario,
        "field_size":n,
        "horses_with_verified_position_history":len(known),
        "coverage":round(coverage,3),
        "estimated_leaders":leaders,
        "estimated_forward_runners":forward,
        "method":"過去走の公式3・4コーナー位置から脚質比率を算出。ペース想定と適性点は参考補正で、暫定能力点には混ぜない。",
    }


def rank_opponent_levels(rows):
    """Rank opponent-quality averages within each target race, retaining global rank separately."""
    # Stage 8 rank is based on the system-generated average only.
    # Peak and direct head-to-head remain separate evidence fields; they must
    # not reorder horses with equal averages. Python's stable sort preserves
    # the incoming target-card order for exact ties.
    ranked = sorted(
        [x for x in rows if x.get("opponent_level_average") is not None],
        key=lambda x: x.get("opponent_level_average"),
        reverse=True,
    )
    for index, horse in enumerate(ranked, 1):
        horse["opponent_level_rank"] = index
    for horse in rows:
        if horse.get("opponent_level_average") is None:
            horse["opponent_level_rank"] = None
    return ranked


def apply_track_bias_adjustment(base_score, adjustment):
    """Apply only a known venue/style bias as a small additive condition correction."""
    if base_score is None:
        return None
    delta = float(adjustment) if adjustment is not None else 0.0
    return round(max(0.0, min(100.0, float(base_score) + delta)), 1)


def draw_group(frame, max_frame):
    """Normalize JRA frame number into inside/middle/outside groups."""
    frame_number = number(frame)
    frame_count = number(max_frame)
    if frame_number is None or frame_count is None or frame_count < 2:
        return None
    if frame_number < 1 or frame_number > frame_count:
        return None
    ratio = (frame_number - 1) / (frame_count - 1)
    return "内" if ratio <= 0.25 else "中" if ratio <= 0.65 else "外"


def score_draw_fit(reference_races, venue, conditions, target_frame, target_max_frame):
    """Estimate frame suitability from deduplicated, pre-target JRA race fields."""
    target_group = draw_group(target_frame, target_max_frame)
    target_surface = (conditions or {}).get("surface")
    target_distance = number((conditions or {}).get("distance_m"))
    if not target_group or not venue or not target_surface or not target_distance:
        return None, None, {"status": "target_draw_conditions_missing"}

    effects = []
    total_group_runners = 0
    used_races = 0
    race_pattern = re.compile(
        r"(札幌|函館|福島|新潟|東京|中山|中京|京都|阪神|小倉)\s+.*?\s+(芝|ダート|ダ)\s*([\d,]+)"
    )
    for race in reference_races or []:
        summary = unicodedata.normalize("NFKC", str(race.get("race_summary") or ""))
        match = race_pattern.search(summary)
        if not match:
            continue
        race_venue, surface_text, distance_text = match.groups()
        race_surface = "ダート" if surface_text == "ダ" else surface_text
        race_distance = int(distance_text.replace(",", ""))
        if race_venue != venue or race_surface != target_surface:
            continue
        if abs(race_distance - target_distance) > 200:
            continue

        field = race.get("field", []) or race.get("runners", [])
        valid = []
        for runner in field:
            finish = number(runner.get("finish"))
            frame = number(runner.get("frame"))
            if finish is not None and frame is not None:
                valid.append((finish, frame))
        if len(valid) < 8:
            continue
        max_frame = max(frame for _, frame in valid)
        if max_frame < 2:
            continue
        field_size = len(valid)
        performances = [
            (frame, 100.0 * (1.0 - (finish - 1) / max(1, field_size - 1)))
            for finish, frame in valid
        ]
        overall = sum(value for _, value in performances) / len(performances)
        by_group = {"内": [], "中": [], "外": []}
        for frame, value in performances:
            group = draw_group(frame, max_frame)
            if group:
                by_group[group].append(value)
        values = by_group[target_group]
        if len(values) < 2:
            continue
        effects.append((sum(values) / len(values) - overall, min(len(values), 5)))
        total_group_runners += len(values)
        used_races += 1

    if used_races < 3 or total_group_runners < 12:
        return None, None, {
            "status": "insufficient_comparable_frame_history",
            "target_group": target_group,
            "comparable_races": used_races,
            "group_runner_count": total_group_runners,
            "required_races": 3,
            "required_group_runners": 12,
        }
    weight_sum = sum(weight for _, weight in effects)
    effect = sum(value * weight for value, weight in effects) / weight_sum
    adjustment = max(-1.5, min(1.5, effect * 0.05))
    confidence = "高" if used_races >= 8 and total_group_runners >= 30 else "中"
    return round(max(0.0, min(100.0, 50.0 + effect)), 1), round(adjustment, 2), {
        "status": "scored",
        "target_group": target_group,
        "historical_effect_points": round(effect, 2),
        "comparable_races": used_races,
        "group_runner_count": total_group_runners,
        "confidence": confidence,
        "source": "JRA公式参考レースの同競馬場・同芝ダート・距離±200mの枠番別着順相対値",
    }


def track_bias_fit(venue, conditions, style, pace_scenario):
    """Apply saved venue bias only where available evidence supports it."""
    surface = (conditions or {}).get("surface")
    variant = (conditions or {}).get("course_variant")
    if not style:
        return None, "脚質履歴不足"
    front = style in {"逃げ", "先行"}
    closer = style in {"差し", "追込"}
    if venue == "中山" and surface == "芝":
        points = 1.5 if style == "逃げ" else 1.0 if style == "先行" else -0.5 if style == "差し" else -1.0
        return points, "中山芝：内前有利（走行レーン未取得のため脚質面のみ）"
    if venue == "中山" and surface == "ダート":
        if pace_scenario == "ハイペース想定" and closer:
            return 0.5, "中山ダート：前有利を基本にハイペース時の差しも考慮"
        return (1.0 if front else -0.25 if closer else 0.0), "中山ダート：前有利（ペース補正併用）"
    if venue == "阪神" and surface == "ダート":
        return 0.0, "阪神ダート：フラット"
    if venue == "阪神" and surface == "芝":
        if variant in {"内", "内回り"}:
            points = 1.5 if style == "逃げ" else 1.0 if style == "先行" else -0.5 if closer else 0.0
            return points, "阪神芝内回り：イン前有利"
        if variant in {"外", "外回り"}:
            return (1.5 if closer else 0.0), "阪神芝外回り：外差し有利"
        return None, "阪神芝：内外回り未取得のため補正保留"
    if venue == "中京" and surface == "芝":
        return None, "中京芝：中〜外の走行レーン未取得のため補正保留"
    return None, "保存済み基準バイアスの対象外"



def rank_complete_field(rows):
    """Rank every declared runner; keep missing ability scores null and last."""
    scored = [row for row in rows if row.get("provisional_score") is not None]
    scored.sort(
        key=lambda row: (
            row["provisional_score"],
            row.get("past_run_average") or 0,
            row.get("past_run_peak") or 0,
        ),
        reverse=True,
    )
    unscored = sorted(
        [row for row in rows if row.get("provisional_score") is None],
        key=lambda row: (
            number(row.get("horse_number"))
            if number(row.get("horse_number")) is not None else 10**9,
            str(row.get("horse_name") or ""),
        ),
    )
    ordered = scored + unscored
    for rank, row in enumerate(ordered, 1):
        row["rank"] = rank
        row["ranking_score_status"] = (
            "scored" if row.get("provisional_score") is not None
            else "unscored_no_verified_ability_score"
        )
    return ordered

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--source",default="jra_week_data.json")
    p.add_argument("--opponent-data",default="jra_opponent_data.json")
    p.add_argument("--opponents",default="jra_opponent_scored.json")
    p.add_argument("--workouts",default="")
    p.add_argument("--base-ranking",default="")
    p.add_argument("--track-conditions",default="")
    p.add_argument("--output",default="jra_provisional_ranking.json")
    a=p.parse_args()
    src=json.loads(Path(a.source).read_text(encoding="utf-8"))
    raw=json.loads(Path(a.opponent_data).read_text(encoding="utf-8"))
    opp=json.loads(Path(a.opponents).read_text(encoding="utf-8"))
    track_data=json.loads(Path(a.track_conditions).read_text(encoding="utf-8")) if a.track_conditions and Path(a.track_conditions).exists() else {}
    track_venues=track_data.get("venues", {}) or {}
    raw_refs={(r.get("race_url") or r.get("url")):r for r in raw.get("reference_races",[]) if (r.get("race_url") or r.get("url"))}
    scored_refs={r.get("race_url"):r for r in opp.get("reference_races",[])}
    horse_strengths={}
    for h in opp.get("horses",[]):
      horse_strengths[(str(h.get("horse_number")),h.get("horse_name"))]=h
    workouts={}
    if a.workouts:
      w=json.loads(Path(a.workouts).read_text(encoding="utf-8"))
      workouts={str(k):v for k,v in w.get("horses",{}).items()}
    races = src.get("races") or src.get("race", {}).get("races") or (
      [src["race"]] if src.get("race") and src["race"].get("runners") else []
    )
    base_races={}
    if a.base_ranking and Path(a.base_ranking).exists():
      base_payload=json.loads(Path(a.base_ranking).read_text(encoding="utf-8"))
      for base_race in base_payload.get("races",[]):
        key=(str(base_race.get("date")),str(base_race.get("venue")),str(base_race.get("race_number")))
        base_races[key]=base_race
    out_races=[]
    for race in races:
      rows=[]
      key=(str(race.get("date") or src.get("requested_date")),str(race.get("venue")),str(race.get("race_number")))
      reusable_race=base_races.get(key)
      reusable_horses={(str(x.get("horse_number")),x.get("horse_name")):x for x in reusable_race.get("ranking",[])} if reusable_race else {}
      # Resolve race-level condition metadata before the horse loop so cached
      # finalization has the same output context as a full rebuild.
      target_conditions=dict(race.get("conditions",{}) or {})
      target_date_raw=str(race.get("date") or src.get("requested_date") or "")
      target_date_digits="".join(ch for ch in target_date_raw if ch.isdigit())[:8]
      target_date_iso=(f"{target_date_digits[:4]}-{target_date_digits[4:6]}-{target_date_digits[6:8]}"
                       if len(target_date_digits)==8 else target_date_raw)
      venue_condition=track_venues.get(race.get("venue"), {})
      venue_meeting_date=str(venue_condition.get("meeting_date") or "")
      official_condition_date_matched=bool(
        venue_condition.get("matches_target_date") is True
        and venue_meeting_date == target_date_iso
        and str(track_data.get("target_date") or "") == target_date_iso
      )
      surface_key=track_surface_key(target_conditions.get("surface"))
      declared_going=(venue_condition.get("declared_going") or {}).get(
        surface_key
      ) if official_condition_date_matched and surface_key else None
      resolved_going, going_conflict=resolve_target_going(target_conditions,declared_going)
      official_condition_matched=bool(official_condition_date_matched and declared_going and not going_conflict)
      for h in race.get("runners",[]):
        if reusable_race:
          cached=reusable_horses.get((str(h.get("horse_number")),h.get("horse_name")))
          if cached is None:
            raise ValueError("基礎ランキングに対象馬がありません: "+str(h.get("horse_name")))
          horse=copy.deepcopy(cached)
          workout=workouts.get(str(h.get("horse_number"))) or workouts.get(h.get("horse_name"))
          workout_score=workout.get("score") if isinstance(workout,dict) else None
          workout_confidence=workout.get("confidence",1.0) if isinstance(workout,dict) else (1.0 if workout_score is not None else 0.0)
          try: workout_score=float(workout_score) if workout_score is not None else None
          except (TypeError,ValueError): workout_score=None
          try: workout_confidence=float(workout_confidence) if workout_confidence is not None else 0.0
          except (TypeError,ValueError): workout_confidence=0.0
          strong_workout=is_two_year_old_new_or_maiden(race)
          two_year_old_target=is_two_year_old_race(race)
          if two_year_old_target:
            cached_confidence = horse.get("opponent_evidence_confidence")
            if not isinstance(cached_confidence, dict):
              cached_confidence = opponent_evidence_confidence({
                "reference_race_count": horse.get("opponent_reference_race_count", 0),
                "scored_reference_race_count": horse.get("opponent_scored_reference_race_count", 0),
                "opponent_level_coverage": horse.get("opponent_level_coverage", 0.0),
                "reference_races": horse.get("opponent_reference_races", []),
              }, horse.get("history_total_starts"))
            reliability = cached_confidence["reliability"]
            provisional=combine_two_year_old_ability_score(
              horse.get("past_run_composite"),horse.get("opponent_level_average"),reliability
            )
            workout_weight_applied=0.0
          else:
            provisional,workout_weight_applied=combine_ability_score(
              horse.get("past_run_composite"),horse.get("condition_fit_score"),
              workout_score,strong_workout,workout_confidence
            )
          adjustment=horse.get("combined_condition_adjustment") or 0.0
          final_score=apply_track_bias_adjustment(provisional,adjustment)
          horse.update({
            "workout_score":workout_score,"workout_confidence":workout_confidence,
            "workout_status":workout.get("status") if isinstance(workout,dict) else "not_available",
            "workout_verified_sessions":workout.get("verified_sessions",0) if isinstance(workout,dict) else 0,
            "workout_provider_rating":workout.get("provider_rating") if isinstance(workout,dict) else None,
            "workout_provider_comment":workout.get("provider_comment") if isinstance(workout,dict) else None,
            "workout_evidence":workout.get("evidence",[]) if isinstance(workout,dict) else [],
            "workout_weight_applied":workout_weight_applied,
            "workout_context":"2歳新馬・未勝利（強め）" if strong_workout else "通常レース（補助）",
            "base_provisional_score":round(provisional,1) if provisional is not None else None,
            "condition_adjusted_score":final_score,"provisional_score":final_score,
            "opponent_evidence_confidence":cached_confidence if two_year_old_target else horse.get("opponent_evidence_confidence"),
            "ability_score_components":({
              "past_run_composite":horse.get("past_run_composite"),
              "past_run_weight":round(1.0 - 0.40 * reliability, 3),
              "opponent_level_average":horse.get("opponent_level_average"),
              "opponent_level_weight":round(0.40 * reliability, 3),
              "opponent_evidence_confidence":cached_confidence,
              "calculated_score":provisional,
              "complete":provisional is not None,
            } if two_year_old_target else horse.get("ability_score_components")),
            "ability_status":(
              ("SCORED_CONFIDENCE_ADJUSTED" if provisional is not None and reliability < 1.0 else
               "SCORED_60_40" if provisional is not None else
               "INCOMPLETE_OPPONENT_EVIDENCE" if horse.get("past_run_composite") is not None and horse.get("opponent_level_average") is None else
               "INCOMPLETE_PAST_RUN" if horse.get("opponent_level_average") is not None and horse.get("past_run_composite") is None else
               "INCOMPLETE_BOTH")
              if two_year_old_target else
              ("SCORED" if horse.get("past_run_score_count",0) else "NO_PAST_RUNS" if horse.get("ability_status")=="WORKOUT_ONLY" else horse.get("ability_status"))
            ),
            "ability_note":(
              "2歳戦：過去走と過去対戦レベルの基本配分60:40を維持し、対戦根拠の信頼度に応じて対戦側ウェイトを補正。調教・条件適性は能力点に混入させない"
              if two_year_old_target else
              ("過去走評価＋条件適性補助。調教点は能力順位に不使用" if horse.get("past_run_score_count",0) else "過去走の能力材料不足。調教点のみでは能力順位を作らない")
            ),
          })
          horse.setdefault("coverage",{})["workout"]="provided" if workout_score is not None else "not_available"
          rows.append(horse)
          continue
        hs=horse_strengths.get((str(h.get("horse_number")),h.get("horse_name")),{})
        levels={x.get("race_url"):x for x in hs.get("reference_races",[])}
        runs=[]
        target_date = str(race.get("date") or src.get("requested_date") or "")
        # Exclude the target race and every later start, not only same-day rows.
        eligible_history = history_before_target_date(
            h.get("recent_history", []), target_date
        )
        for past in eligible_history[:4]:
          url=past.get("race_result_url")
          rawrace=raw_refs.get(url,{})
          row=match_runner_result(rawrace.get("runners") or rawrace.get("field",[]), h)
          if row is None:
            # No matching official result row: do not fabricate a performance score.
            runs.append({"race_summary":past.get("race_summary"),"score":None,"status":"missing_runner_result"})
            continue
          race_level_data=levels.get(url,{})
          race_score=race_level_data.get("race_strength_score")
          race_level_coverage=race_level_data.get("race_strength_coverage",0.0)
          val,evidence=score_past_run(
            row,rawrace,race_score,past.get("race_summary",""),
            race_level_coverage=race_level_coverage,
            horse_history=eligible_history,
            separate_opponent_level=is_two_year_old_race(race),
            target_race_summary=" ".join(str(x or "") for x in (
              race.get("race_title"), race.get("race_label"),
              (race.get("conditions") or {}).get("age_class"),
              (race.get("conditions") or {}).get("race_class"),
              (race.get("conditions") or {}).get("class"),
            ))
          )
          runs.append({"race_summary":past.get("race_summary"),"race_url":url,"score":val,"evidence":evidence})
        two_year_old_target=is_two_year_old_race(race)
        past_summary=aggregate_past_run_scores(runs, use_peak_in_composite=not two_year_old_target)
        vals=[x["score"] for x in runs if x.get("score") is not None]
        avg=past_summary["average"]
        peak=past_summary["peak"]
        past_composite=past_summary["composite"]
        recent=next((x["score"] for x in runs if x.get("score") is not None),None)
        trend=(runs[0]["score"]-runs[-1]["score"]) if len(runs)>=2 and runs[0].get("score") is not None and runs[-1].get("score") is not None else None
        workout=workouts.get(str(h.get("horse_number"))) or workouts.get(h.get("horse_name"))
        workout_score=workout.get("score") if isinstance(workout,dict) else None
        workout_confidence=workout.get("confidence", 1.0) if isinstance(workout,dict) else (1.0 if workout_score is not None else 0.0)
        try: workout_score=float(workout_score) if workout_score is not None else None
        except (TypeError,ValueError): workout_score=None
        try: workout_confidence=float(workout_confidence) if workout_confidence is not None else 0.0
        except (TypeError,ValueError): workout_confidence=0.0
        target_conditions=dict(race.get("conditions",{}) or {})
        target_date_raw=str(race.get("date") or src.get("requested_date") or "")
        target_date_digits="".join(ch for ch in target_date_raw if ch.isdigit())[:8]
        target_date_iso=(
          f"{target_date_digits[:4]}-{target_date_digits[4:6]}-{target_date_digits[6:8]}"
          if len(target_date_digits)==8 else target_date_raw
        )
        venue_condition=track_venues.get(race.get("venue"), {})
        venue_meeting_date=str(venue_condition.get("meeting_date") or "")
        official_condition_date_matched=bool(
          venue_condition.get("matches_target_date") is True
          and venue_meeting_date == target_date_iso
          and str(track_data.get("target_date") or "") == target_date_iso
        )
        surface_key=track_surface_key(target_conditions.get("surface"))
        declared_going=(venue_condition.get("declared_going") or {}).get(
          surface_key
        ) if official_condition_date_matched and surface_key else None
        resolved_going, going_conflict = resolve_target_going(target_conditions, declared_going)
        official_condition_matched=bool(official_condition_date_matched and declared_going and not going_conflict)
        condition_history = enrich_condition_history(eligible_history, raw_refs)
        fit_score,fit_evidence=score_condition_fit(
          condition_history,target_conditions,race.get("venue")
        )
        fit_evidence["official_track_condition"]={
          "status":("race_condition_conflict" if going_conflict else "matched_date" if official_condition_matched else "missing_or_stale"),
          "declared_going":declared_going,
          "race_specific_going":resolved_going,
          "going_conflict":going_conflict,
          "course_usage_text":venue_condition.get("course_usage_text") if official_condition_date_matched else None,
          "turf_condition":venue_condition.get("turf_condition") if official_condition_date_matched else None,
          "weather":venue_condition.get("weather") if official_condition_date_matched else None,
          "source_url":venue_condition.get("source_url") if official_condition_date_matched else None,
        }
        # 2yo ability keeps the agreed 60/40 base split, adjusted only by
        # opponent-evidence reliability: effective opponent weight = 0.40 * r.
        # The 2yo past-run input is the latest-four average; peak stays separate.
        # No condition-fit or workout points are mixed into this ability score.
        two_year_old_target = is_two_year_old_race(race)
        opponent_score_used = hs.get("opponent_level_average")
        opponent_confidence = opponent_evidence_confidence(
            hs, h.get("history_total_starts")
        ) if two_year_old_target else None
        opponent_reliability = opponent_confidence["reliability"] if opponent_confidence else 1.0
        opponent_weight_applied = 0.40 * opponent_reliability if two_year_old_target else 0.0
        past_run_weight_applied = 1.0 - opponent_weight_applied if two_year_old_target else 1.0
        if two_year_old_target:
          provisional = combine_two_year_old_ability_score(
            past_composite, opponent_score_used, opponent_reliability
          )
          ability_status = (
            "SCORED_CONFIDENCE_ADJUSTED" if provisional is not None and opponent_reliability < 1.0 else
            "SCORED_60_40" if provisional is not None else
            "INCOMPLETE_OPPONENT_EVIDENCE" if past_composite is not None and opponent_score_used is None else
            "INCOMPLETE_PAST_RUN" if opponent_score_used is not None and past_composite is None else
            "INCOMPLETE_BOTH"
          )
        else:
          provisional=past_composite
          provisional, _ = combine_ability_score(
            provisional, fit_score, workout_score, False, workout_confidence
          )
          ability_status=(
            "SCORED" if vals else "WORKOUT_ONLY" if workout_score is not None
            else "NO_PAST_RUNS" if not eligible_history
            else "MISSING_RESULT_EVIDENCE"
          )
        strong_workout = is_two_year_old_new_or_maiden(race)
        workout_weight_applied = 0.0
        rows.append({
          "horse_number":h.get("horse_number"),"horse_name":h.get("horse_name"),
          "gate_number":h.get("gate_number"),"sex":h.get("sex"),"age":h.get("age"),
          "win_odds":h.get("win_odds"),"popularity":h.get("popularity"),
          "horse_weight":h.get("horse_weight"),"horse_weight_change":h.get("horse_weight_change"),
          "jockey":h.get("jockey"),"carried_weight":h.get("carried_weight"),"trainer":h.get("trainer"),
          "ability_status":ability_status,
          "ability_note":("2歳戦：過去走近4走平均点と過去対戦レベルの基本配分60:40を、対戦根拠の信頼度rで補正。最高点は別表示し、紐・穴候補の判断材料として保持。調教・条件適性は能力点に混入させない" if two_year_old_target else "過去走評価を基礎に条件適性を補助。調教点は能力順位に不使用") if vals else "過去走の能力材料不足。調教点のみでは能力順位を作らない",
          "ability_formula":"past_run_and_opponent_level_confidence_adjusted_60_40_base" if two_year_old_target else "past_run_composite",
          "ability_score_components":{
            "past_run_composite":past_composite,
            "past_run_weight":round(past_run_weight_applied, 3),
            "opponent_level_average":opponent_score_used if two_year_old_target else None,
            "opponent_level_weight":round(opponent_weight_applied, 3),
            "opponent_evidence_confidence":opponent_confidence,
            "calculated_score":provisional,
            "complete":provisional is not None
          },
          "past_run_peak":round(peak,1) if peak is not None else None,
          "past_run_average":round(avg,1) if avg is not None else None,
          "past_run_composite":past_composite,
          "past_run_composite_method":past_summary.get("composite_method", "average_75_peak_25"),
          "past_run_peak_role_signal":peak,
          "past_run_score_count":past_summary["used"],
          "past_run_latest":past_summary["latest"],
          "past_run_trend":past_summary["trend"],
          "past_run_consistency":past_summary["consistency"],
          "recent_score":past_summary["latest"],
          "trend":past_summary["trend"],
          "opponent_level_rank":None,
          "opponent_level_global_rank":hs.get("rank"),
          "opponent_level_average":hs.get("opponent_level_average"),
          "opponent_level_peak":hs.get("opponent_level_peak"),
          "direct_head_to_head_score":hs.get("direct_head_to_head_score"),
          "direct_head_to_head_count":hs.get("direct_head_to_head_count",0),
          "direct_head_to_head_wins":hs.get("direct_head_to_head_wins",0),
          "direct_head_to_head_draws":hs.get("direct_head_to_head_draws",0),
          "direct_head_to_head_losses":hs.get("direct_head_to_head_losses",0),
          "direct_opponent_count":hs.get("direct_opponent_count",0),
          "direct_head_to_head_evidence":hs.get("direct_head_to_head_evidence",[]),
          "opponent_level_coverage":hs.get("opponent_level_coverage"),
          "opponent_reference_race_count":hs.get("reference_race_count",0),
          "opponent_scored_reference_race_count":hs.get("scored_reference_race_count",0),
          "opponent_reference_races":hs.get("reference_races",[]),
          "opponent_evidence_confidence":opponent_confidence,
          "workout_score":workout_score,"workout_confidence":workout_confidence,
          "workout_status":workout.get("status") if isinstance(workout,dict) else "not_available",
          "workout_verified_sessions":workout.get("verified_sessions",0) if isinstance(workout,dict) else 0,
          "workout_provider_rating":workout.get("provider_rating") if isinstance(workout,dict) else None,
          "workout_provider_comment":workout.get("provider_comment") if isinstance(workout,dict) else None,
          "workout_evidence":workout.get("evidence",[]) if isinstance(workout,dict) else [],
          "workout_weight_applied":workout_weight_applied,
          "workout_context":"2歳新馬・未勝利（強め）" if strong_workout else "通常レース（補助）",
          "condition_fit_score":fit_score,"condition_fit_evidence":fit_evidence,
          "provisional_score":round(provisional,1) if provisional is not None else None,
          "past_runs":runs,
          "history_checked":h.get("history_checked") is True,
          "history_total_starts":h.get("history_total_starts"),
          "history_source":h.get("history_source"),
          "history_scope":h.get("history_scope"),
          "history_non_start_records":h.get("history_non_start_records",[]),
          "coverage":{"past_runs":sum(1 for run in runs if run.get("status") != "missing_runner_result"),"required_past_runs":min(4,int(h.get("history_total_starts") or 0)) if h.get("history_checked") is True and h.get("history_total_starts") is not None else 4,
            "workout":"provided" if workout_score is not None else "not_available",
            "condition_fit":"scored" if fit_score is not None else "not_scored",
            "positioning":sum("位置取り" not in x.get("evidence",{}).get("missing_evidence",[]) for x in runs if x.get("score") is not None),
            "lap_pace":sum("ペース・展開" not in x.get("evidence",{}).get("missing_evidence",[]) for x in runs if x.get("score") is not None),
            "closing_speed_and_opponent_quality":sum("走りの質・余力" not in x.get("evidence",{}).get("missing_evidence",[]) for x in runs if x.get("score") is not None),
            "trip_trouble":sum("不利・条件面" not in x.get("evidence",{}).get("missing_evidence",[]) for x in runs if x.get("score") is not None)}
        })
      opponent_level_ranked=rank_opponent_levels(rows)
      pace_forecast=forecast_pace(rows)
      track_bias_ranked=[]
      target_max_frame=max(
        (number(horse.get("gate_number")) or 0 for horse in rows),
        default=0,
      )
      # Draw-fit evidence depends on the inside/middle/outside group, not
      # the individual gate number. Calculate each group once per target race.
      # This preserves the exact score/evidence while avoiding repeated scans
      # across every historical reference-race field for horses in the same group.
      draw_fit_cache={}
      for horse in rows:
        if reusable_race:
          # The cached base ranking already contains the identical draw and
          # venue-bias evidence; only workout-dependent ability is refreshed.
          continue
        target_draw_group=draw_group(horse.get("gate_number"),target_max_frame)
        if target_draw_group not in draw_fit_cache:
          draw_fit_cache[target_draw_group]=score_draw_fit(
            raw_refs.values(),race.get("venue"),race.get("conditions",{}),
            horse.get("gate_number"),target_max_frame
          )
        draw_score,draw_adjustment,draw_evidence=draw_fit_cache[target_draw_group]
        horse["draw_fit_score"]=draw_score
        horse["draw_bias_adjustment"]=draw_adjustment
        horse["draw_fit_evidence"]=draw_evidence
        bias_points,bias_note=track_bias_fit(
          race.get("venue"),race.get("conditions",{}),
          horse.get("running_style"),pace_forecast.get("scenario")
        )
        horse["base_provisional_score"]=horse.get("provisional_score")
        horse["track_bias_adjustment"]=bias_points
        horse["track_bias_evidence"]=bias_note
        total_condition_adjustment=(bias_points or 0.0)+(draw_adjustment or 0.0)
        horse["combined_condition_adjustment"]=round(total_condition_adjustment,2)
        horse["condition_adjusted_score"]=apply_track_bias_adjustment(
          horse.get("base_provisional_score"),total_condition_adjustment
        )
        # The displayed provisional ranking includes evidenced draw and venue-bias
        # corrections. Keep the unadjusted ability score and each correction auditable.
        horse["provisional_score"]=horse["condition_adjusted_score"]
      track_bias_ranked=sorted(
        [x for x in rows if x.get("condition_adjusted_score") is not None],
        key=lambda x:(x["condition_adjusted_score"],x.get("past_run_average") or 0),reverse=True
      )
      for bias_rank,horse in enumerate(track_bias_ranked,1):
        horse["condition_adjusted_rank"]=bias_rank
      condition_ranked=sorted(
        [x for x in rows if x.get("condition_fit_score") is not None],
        key=lambda x:x["condition_fit_score"],reverse=True
      )
      for condition_rank,horse in enumerate(condition_ranked,1):
        horse["condition_rank"]=condition_rank
      workout_ranked=sorted(
        [x for x in rows if x.get("workout_score") is not None],
        key=lambda x:x["workout_score"],reverse=True
      )
      for workout_rank,horse in enumerate(workout_ranked,1):
        horse["workout_rank"]=workout_rank
      # All field positions come from this system function; null ability scores stay null.
      complete_field_ranking=rank_complete_field(rows)
      scored_rows=[x for x in complete_field_ranking if x["provisional_score"] is not None]
      unscored_rows=[x for x in complete_field_ranking if x["provisional_score"] is None]
      out_races.append({"date":race.get("date") or src.get("requested_date"),"venue":race.get("venue"),
        "race_number":race.get("race_number"),"race_title":race.get("race_title") or race.get("race_label"),
        "cname":race.get("cname"),"manual_input_verified":race.get("manual_input_verified") is True,
        "runner_count":len(rows),"ranked_count":len(scored_rows),
        "field_ranked_count":len(complete_field_ranking),"unscored_count":len(unscored_rows),
        "conditions":target_conditions,"entry_card_conditions":race.get("conditions",{}),
        "official_track_condition":({**venue_condition, "going_conflict":going_conflict, "race_specific_going":resolved_going} if official_condition_date_matched else None),
        "track_condition_status":("race_condition_conflict" if going_conflict else "matched_date" if official_condition_matched else "missing_or_stale"),
        "pace_forecast":pace_forecast,
        "track_bias_status":"保存済み会場基準を脚質情報の範囲で部分適用（当日更新・走行レーン未取得）",
        "course_variant_status":"過去走の右左・内外を公式結果から確認できる範囲で照合。枠別走行レーンは未取得",
        "condition_ranked_count":len(condition_ranked),
        "opponent_level_ranked_count":len(opponent_level_ranked),
        "opponent_level_coverage":round(len(opponent_level_ranked)/len(rows),3) if rows else 0.0,
        "track_bias_ranked_count":len(track_bias_ranked),
        "track_bias_coverage":round(sum(1 for x in rows if x.get("track_bias_adjustment") is not None)/len(rows),3) if rows else 0.0,
        "track_bias_ranking":track_bias_ranked,
        "condition_coverage":round(len(condition_ranked)/len(rows),3) if rows else 0.0,
        "condition_ranking":condition_ranked,
        "workout_status":"available" if workout_ranked else "not_available",
        "workout_ranked_count":len(workout_ranked),
        "workout_coverage":round(len(workout_ranked)/len(rows),3) if rows else 0.0,
        "workout_ranking":workout_ranked,
        "ranking":complete_field_ranking})
    all_horses = [horse for race in out_races for horse in race.get("ranking", [])]
    all_past_runs = [run for horse in all_horses for run in horse.get("past_runs", [])]
    eligible_past_runs = [
        run for run in all_past_runs
        if run.get("evidence", {}).get("scoring_status") not in ("not_started", "incomplete_run")
    ]
    scored_past_runs = [run for run in eligible_past_runs if run.get("score") is not None]
    reference_rows = list(raw_refs.values())
    lap_required_references = [
        item for item in reference_rows
        if "障害" not in str(item.get("race_summary", ""))
    ]
    lap_verified_references = sum(
        bool((item.get("race_metrics") or {}).get("lap_data_verified"))
        for item in lap_required_references
    )
    opponent_reference_rows = opp.get("reference_races", []) or []
    opponent_scored_references = sum(
        item.get("strength_score") is not None for item in opponent_reference_rows
    )
    all_opponent_followups = [
        item for race_row in opponent_reference_rows
        for item in (
            list(race_row.get("top3_career_evidence", []))
            + list(race_row.get("relevant_4_5_career_evidence", []))
        )
    ]
    # A verified absence of later starts is a checked, not-applicable case.
    # Failed profile lookups remain in the denominator and keep stage 6 partial.
    followup_checked = sum(
        followup_is_not_applicable(item)
        or item.get("followup_basis") in (
            "next_start", "next_next_fallback",
            "next_start_nonfinish", "next_next_nonfinish_fallback",
        )
        for item in all_opponent_followups
    )
    # Stage 2 measures retrieval of available history, not whether every
    # retrieved run could be scored. Scoring coverage belongs to stages 5 and 8.
    history_complete = sum(
        history_retrieval_is_complete(
            horse, race.get("race_title", ""), race.get("conditions")
        )
        for race in out_races for horse in race.get("ranking", [])
    )
    # Do not remove a run from the denominator merely because its lap or
    # corner data failed to load. Every eligible flat past run must be checked.
    # Stage four covers every actual flat start, including a DNF/DSQ.
    # Stage five/eight separately exclude incomplete performances from normal
    # ability scoring, but that must not hide them from race-shape review.
    pace_required_runs = [
        run for run in all_past_runs
        if run.get("evidence", {}).get("scoring_status") != "not_started"
        and "障害" not in str(run.get("race_summary", ""))
    ]
    pace_verified_runs = sum(
        past_run_pace_analysis_complete(run) for run in pace_required_runs
    )
    self_analysis_complete_runs = sum(
        past_run_self_analysis_complete(run) for run in eligible_past_runs
    )
    six_dimension_complete_runs = sum(
        past_run_eight_dimension_complete(run) for run in eligible_past_runs
    )
    latest_trend_complete = sum(
        horse.get("past_run_score_count", 0) < 2
        or (
            horse.get("past_run_latest") is not None
            and horse.get("past_run_trend") is not None
            and horse.get("past_run_consistency") is not None
        )
        for horse in all_horses
    )
    condition_required_horses = [
        horse for horse in all_horses if horse.get("past_run_score_count", 0) > 0
    ]
    condition_scored = sum(
        horse.get("condition_fit_score") is not None
        for horse in condition_required_horses
    )
    track_condition_matched_races = sum(
        race.get("track_condition_status") == "matched_date" for race in out_races
    )
    track_condition_coverage = (
        track_condition_matched_races / len(out_races) if out_races else 0.0
    )
    # A user-supplied pre-race going is valid target-condition evidence;
    # official same-day track observations remain a separately reported field.
    input_going_covered = sum(
        bool((race.get("conditions") or {}).get("going")) for race in out_races
    )
    going_condition_coverage = (
        sum(
            bool((race.get("conditions") or {}).get("going"))
            or race.get("track_condition_status") == "matched_date"
            for race in out_races
        ) / len(out_races) if out_races else 0.0
    )
    condition_stage_verified = condition_scored
    draw_fit_scored = sum(
        horse.get("draw_fit_score") is not None for horse in condition_required_horses
    )
    workout_scored = sum(
        horse.get("workout_score") is not None
        and bool(horse.get("workout_evidence") or horse.get("workout_provider_rating") or horse.get("workout_provider_comment"))
        for horse in all_horses
    )
    workout_clock_verified = sum(
        (horse.get("workout_verified_sessions") or 0) > 0 for horse in all_horses
    )
    ranked_count = sum(horse.get("rank") is not None for horse in all_horses)
    def stage_row(number, name, numerator, denominator, detail, strict=True, force_partial=False):
        coverage = round(numerator / denominator, 3) if denominator else 0.0
        complete = bool(denominator) and numerator >= denominator and (not strict or coverage == 1.0) and not force_partial
        return {
            "stage": number, "name": name,
            "status": "complete" if complete else "partial",
            "coverage": coverage, "verified": numerator, "required": denominator,
            "detail": detail,
        }
    stage_audit = [
        stage_row(1, "資料・出走馬・条件の確定",
                  sum(target_materials_complete(src, race) for race in out_races),
                  len(out_races),
                  "JRA公式取得成功・対象日/競馬場/R・芝ダート/距離/馬場・全馬の馬番/馬名重複なし・手入力時は公式照合済み"),
        stage_row(2, "全馬の過去4走取得", history_complete, len(all_horses),
                  "対象日より前の過去走。新馬・未勝利の初出走のみ履歴なしを適用外、それ以外の履歴0は未取得扱い"),
        stage_row(3, "参考レースのラップ・ペース分析", lap_verified_references,
                  len(lap_required_references), "平地競走の公式ラップ検証済み参考レース。障害競走は公式ラップ非掲載のため対象外"),
        stage_row(4, "過去走ごとの展開・位置関係分析", pace_verified_runs,
                  len(pace_required_runs), "全ての対象平地過去走を分母に含め、公式ラップ・位置取りの両方を確認。未取得走も除外せず未完了として計上"),
        stage_row(5, "各馬の過去走内容評価", self_analysis_complete_runs,
                  len(eligible_past_runs), f"自身の走破・着差・位置・展開・上がり・公式不利情報を確認。採点済み{len(scored_past_runs)}走／対象{len(eligible_past_runs)}走"),
        stage_row(6, "過去対戦相手の次走・次々走調査",
                  followup_checked, len(all_opponent_followups),
                  "1〜3着馬、4・5着馬、3着とのタイム差0.5秒以内または上がり3F上位3位の中団馬を確認。次走・次々走または後続出走なしを確認。取得失敗は未完了"),
        stage_row(7, "過去対戦レベル100点評価", opponent_scored_references,
                  len(opponent_reference_rows), "重複排除した参考レースの採点"),
        stage_row(8, "過去走8項目100点採点", six_dimension_complete_runs,
                  len(eligible_past_runs), f"確認済み根拠の重みが最低40点以上の過去走を採点完了扱い。欠損項目は加点せず再正規化。採点済み{len(scored_past_runs)}走／基準充足{six_dimension_complete_runs}走／対象{len(eligible_past_runs)}走"),
        stage_row(9, "最高・平均・最新・推移・安定性集計",
                  latest_trend_complete, len(all_horses),
                  "最新値・トレンド・再現性を含む過去走集計"),
        stage_row(10, "今回条件適性評価", condition_stage_verified, len(condition_required_horses),
                  f"距離・コース・芝ダート適性{condition_scored}/{len(condition_required_horses)}頭。入力または公式馬場情報{input_going_covered}/{len(out_races)}レース入力済み（公式当日一致{track_condition_matched_races}）。比較可能な過去枠順からの適性{draw_fit_scored}/{len(condition_required_horses)}頭。根拠不足の枠は未補正",
                  force_partial=condition_stage_requires_partial(going_condition_coverage)),
        stage_row(11, "調教評価", workout_scored, len(all_horses),
                  f"調教点と根拠記録あり{workout_scored}頭、うち外部取得時計等の照合済み{workout_clock_verified}頭"),
        stage_row(12, "全馬比較・暫定能力ランキング確定",
                  ranked_count, len(all_horses),
                  "全出走馬を同一基準で順位化。前段階の未完了は別途残す"),
    ]
    if any(item["status"] != "complete" for item in stage_audit[:-1]):
        stage_audit[-1]["status"] = "partial"
        stage_audit[-1]["detail"] += "。前工程に未完了があるため最終確定扱いにしない"
    all_stages_complete = all(item["status"] == "complete" for item in stage_audit)
    out={"schema_version":"0.4.0","source":"JRA official race cards/results/horse profiles",
      "generated_at":src.get("generated_at"),
      "prediction_created_at":datetime.now(timezone.utc).isoformat(),
      "target_date_cutoff":src.get("requested_date"),"status":"COMPLETE" if all_stages_complete else "PARTIAL_EVIDENCE",
      "stage_audit":stage_audit,"completed_stage_count":sum(x["status"]=="complete" for x in stage_audit),"stage_count":12,
      "official_track_condition_coverage":round(track_condition_coverage,3),
      "purpose":"All-race provisional ability ranking pipeline. Scores are emitted only for matched official past-run records.",
      "ranking_formula":"2yo target races: retain the 60/40 base split, but scale the opponent share by opponent-evidence reliability r: final = past-run composite × (1 - 0.40r) + opponent-level average × (0.40r). r is 0.25/0.50/0.75/1.00 according to verified opponent-evidence completeness and career-start context; a genuinely low opponent score is not treated as missing evidence. Past-run composite remains the latest-four average only for 2yo target races, with peak retained separately. If either component is missing, the official 2yo ability score remains null; no neutral score is invented. Workouts, current-condition fit, and track/draw adjustments remain separate. Other age groups retain their existing formula. Missing evidence and coverage are reported.",
      "past_run_scoring_weights":{"走破内容":20,"走破タイム":15,"着差":10,"位置取り":10,"ペース・展開":10,"走りの質・余力":10,"不利・条件面":10,"クラス実績":15,"minimum_verified_weight":40},
      "limitations":["JRA result-page lap splits and 3/4-corner positions are parsed where the official result page exposes them; historical pages without these fields remain explicitly unscored.",
        "Condition-fit uses official surface/distance/venue/going and explicit direction/course-variant evidence where published; frame-level lane evidence is unavailable.",
        "JRA public source currently supplies no verified workout score in this pipeline; workout_score remains null unless a documented input file is provided.",
        "Officially recorded trouble keywords are detected when present; unrecorded trip loss is not guessed.",
        "Pace forecast uses verified historical corner positions and is reported separately; jockey intent and unverified pace claims are not inferred."],
      "races":out_races}
    Path(a.output).write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"status":out["status"],"races":len(out_races),
      "runners":sum(x["runner_count"] for x in out_races),
      "ranked":sum(x["ranked_count"] for x in out_races),"output":a.output},ensure_ascii=False))
if __name__=="__main__":main()
