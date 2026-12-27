#!/usr/bin/env python3
"""Score the actual strength of JRA reference races and feed it to each runner.

The score separates race quality from an individual horse's performance.
All values are evidence-based 0-100 estimates; missing components are omitted
from the weighted score and their coverage is always reported separately.
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse
from pathlib import Path

# Class strength is an input, not the final answer. These values are normalized
# to a 0-100 scale and contribute only 15% of the total race score.
CLASS_POINTS = {
    "G1": 100.0, "G2": 92.0, "G3": 84.0, "LISTED": 76.0,
    "OPEN": 70.0, "3WIN": 64.0, "2WIN": 58.0, "1WIN": 52.0,
    "MAIDEN": 46.0, "DEBUT": 42.0, 
}
# Achievement score uses a lower class baseline so a G1 4th/5th is not
# accidentally treated as equal to a G1 winner after clamping.
PERFORMANCE_CLASS_BASE = {
    "G1": 90.0, "G2": 82.0, "G3": 74.0, "LISTED": 66.0,
    "OPEN": 60.0, "3WIN": 54.0, "2WIN": 48.0, "1WIN": 42.0,
    "MAIDEN": 36.0, "DEBUT": 32.0,
}
# Stage 2 has its own achievement scale. A verified maiden win or a 1-win
# class placing is meaningful evidence of opponent quality; the legacy scale
# compressed these ordinary but relevant 2yo achievements into the 30s-40s.
STAGE2_CLASS_POINTS = {
    "G1": 98.0, "G2": 92.0, "G3": 86.0, "LISTED": 82.0,
    "OPEN": 78.0, "3WIN": 74.0, "2WIN": 70.0, "1WIN": 66.0,
    "MAIDEN": 58.0, "DEBUT": 54.0,
}
STAGE2_PERFORMANCE_CLASS_BASE = {
    "G1": 94.0, "G2": 88.0, "G3": 82.0, "LISTED": 78.0,
    "OPEN": 74.0, "3WIN": 70.0, "2WIN": 68.0, "1WIN": 64.0,
    "MAIDEN": 56.0, "DEBUT": 52.0,
}
GRADE_WEIGHT = 0.15
FIELD_PRE_WEIGHT = 0.20
TOP3_CAREER_WEIGHT = 0.35
RELEVANT_4_5_WEIGHT = 0.20
RACE_CONTENT_WEIGHT = 0.10


# JRA race-name aliases cover profile summaries that omit the printed G-grade.
# Explicit grade tokens always take precedence over this lookup.
NAMED_GRADED_RACES = {
    "G1": (
        "フェブラリーS", "高松宮記念", "大阪杯", "桜花賞", "皐月賞",
        "天皇賞(春)", "天皇賞（春）", "NHKマイルC", "NHKマイルカップ",
        "ヴィクトリアマイル", "オークス", "優駿牝馬", "日本ダービー",
        "東京優駿", "安田記念", "宝塚記念", "スプリンターズS",
        "秋華賞", "菊花賞", "天皇賞(秋)", "天皇賞（秋）",
        "エリザベス女王杯", "マイルCS", "マイルチャンピオンシップ",
        "ジャパンC", "ジャパンカップ", "チャンピオンズC",
        "チャンピオンズカップ", "阪神JF", "阪神ジュベナイルフィリーズ",
        "朝日杯FS", "朝日杯フューチュリティS", "有馬記念", "ホープフルS",
    ),
    "G2": (
        "日経新春杯", "AJCC", "アメリカJCC", "東海S", "京都記念",
        "中山記念", "チューリップ賞", "フィリーズレビュー", "金鯱賞",
        "阪神大賞典", "日経賞", "ニュージーランドT", "NZT",
        "阪神牝馬S", "京王杯SC", "目黒記念", "札幌記念",
        "セントウルS", "ローズS", "ローズステークス", "紫苑S",
        "セントライト記念", "神戸新聞杯", "毎日王冠", "京都大賞典",
        "府中牝馬S", "富士S", "スワンS", "京王杯2歳S",
        "デイリー杯2歳S", "アルゼンチン共和国杯", "ステイヤーズS",
        "阪神C", "阪神カップ", "弥生賞", "弥生賞ディープインパクト記念",
        "青葉賞", "京都新聞杯", "目黒記念", "オールカマー",
        "札幌記念", "中山記念", "アイルランド", "アルゼンチン", "フローラS", "東スポ2歳S", "デイリー2S",
    ),
    "G3": (
        "中山金杯", "京都金杯", "シンザン記念", "フェアリーS",
        "京成杯", "きさらぎ賞", "クイーンC", "共同通信杯",
        "ダイヤモンドS", "ダイヤモンド", "小倉牝馬S", "クイーンS", "ラジNIK賞", "サウジRC", "阪急杯", "オーシャンS", "中山牝馬S",
        "ファルコンS", "フラワーC", "マーチS", "ダービー卿CT",
        "アンタレスS", "福島牝馬S", "新潟大賞典", "平安S",
        "毎日杯", "葵S", "エプソムC", "函館スプリントS", "ラジオNIKKEI賞",
        "CBC賞", "七夕賞", "函館記念", "中京記念", "関屋記念",
        "小倉記念", "キーンランドC", "新潟記念", "京成杯AH",
        "紫苑S", "シリウスS", "サウジアラビアRC", "アルテミスS",
        "ファンタジーS", "みやこS", "武蔵野S", "福島記念",
        "京都2歳S", "チャレンジC", "中日新聞杯", "カペラS",
        "ターコイズS", "ラジオNIKKEI賞", "アイビスサマーダッシュ",
        "ユニコーンS", "レパードS", "小倉2歳S", "札幌2歳S",
        "新潟2歳S", "函館2歳S", "京阪杯", "鳴尾記念",
    ),
}

# Many JRA special races omit the formal class in horse-profile summaries.
# These aliases cover common named 1-win/2-win/3-win races; unknown names remain
# neutral rather than being guessed.
NAMED_CLASS_RACES = {
    "LISTED": (
        "スイートピー", "まほろばS", "東風S", "ニューイヤー", "キャピタルS",
        "都大路S", "大阪城S", "オクトーバー", "アンドロメダ", "メトロポリタ",
        "朱鷺S", "安土城S", "谷川岳S", "新潟牝馬S", "アネモネS",
        "クロッカスS", "紅梅S", "オアシスS", "エニフS", "福島民友C",
        "グリーンCC", "大沼S", "仁川S", "ブラジルC", "萩ステークス",
        "橘ステークス",
    ),
    "OPEN": ("コスモス賞", "昇竜S", "名鉄杯", "三宮S"),
    "3WIN": (
        "日高S", "奥羽S", "晩秋S", "秋色S", "ユートピアS", "飛鳥S",
        "むらさき賞", "難波S", "六甲アイランドS", "サンタクロースS",
        "納屋橋S", "長岡S", "多摩川S", "フリーウェイS", "紅葉S",
        "豊明S", "オークランドサマー", "ポプラS", "三河S", "薩摩S",
    ),
    "2WIN": (
        "チバテレ杯", "摩周湖特別", "御宿特別", "tvk賞", "精進湖特別",
        "山中湖特別", "かもめ島特別", "五色沼特別", "茨城新聞杯",
        "松島特別", "HTB杯", "テレビ山梨杯", "羊ヶ丘特別", "尾張特別",
        "初凪賞", "中京日経賞", "西湖特別", "三鷹特別", "国立特別",
        "清里特別", "木更津特別", "駒場特別", "磐梯山特別", "鷹巣山特別", "北野特別", "堀川特別",
    ),
    "1WIN": (
        "柏崎特別", "赤松賞", "ベゴニア賞", "ひいらぎ賞", "黒松賞",
        "寒椿賞", "こうやまき賞", "万両賞", "つわぶき賞", "葉牡丹賞",
        "サフラン賞", "アスター賞", "紫菊賞", "りんどう賞",
    ),
}


def class_tier(summary: str) -> str:
    raw = str(summary or "")
    s = raw.upper().replace("Ｇ", "G").replace("Ⅰ", "I").replace("Ⅱ", "II").replace("Ⅲ", "III")
    # Match explicit grade tokens without confusing G1 with race numbers.
    if re.search(r"G\s*(?:1|I)(?![A-Z0-9])", s): return "G1"
    if re.search(r"G\s*(?:2|II)(?![A-Z0-9])", s): return "G2"
    if re.search(r"G\s*(?:3|III)(?![A-Z0-9])", s): return "G3"
    for tier, names in NAMED_GRADED_RACES.items():
        if any(name in raw for name in names): return tier
    for tier, names in NAMED_CLASS_RACES.items():
        if any(name in raw for name in names): return tier
    if "リステッド" in raw or re.search(r"(?<![A-Z])L(?![A-Z])", s): return "LISTED"
    if "オープン" in raw or re.search(r"(?<![A-Z])OP(?![A-Z])", s): return "OPEN"
    if re.search(r"3勝クラス|3勝ク|1600万", raw): return "3WIN"
    if re.search(r"2勝クラス|2勝ク|1000万", raw): return "2WIN"
    if re.search(r"1勝クラス|1勝ク|500万", raw): return "1WIN"
    if "未勝利" in raw: return "MAIDEN"
    if "新馬" in raw: return "DEBUT"
    return "UNKNOWN"


def finish_position(value) -> int | None:
    s = str(value or "")
    m = re.search(r"(\d+)\s*着", s)
    if not m:
        m = re.fullmatch(r"\s*(\d+)\s*", s)
    return int(m.group(1)) if m else None


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, float(value)))


def performance_points(run: dict) -> float | None:
    """Later result quality: class is primary, placing differentiates achievement."""
    pos = finish_position(run.get("result_summary", ""))
    if pos is None:
        return None
    tier = class_tier(run.get("race_summary", ""))
    if tier == "UNKNOWN":
        return None
    base = PERFORMANCE_CLASS_BASE[tier]
    placing = {1: 10.0, 2: 7.0, 3: 4.0, 4: 1.0, 5: -1.0}.get(pos, -7.0)
    return round(clamp(base + placing), 1)


def stage2_performance_points(run: dict) -> float | None:
    """Stage-2-only 0-100 scale for verified career achievements."""
    pos = finish_position(run.get("result_summary", ""))
    if pos is None:
        return None
    tier = class_tier(run.get("race_summary", ""))
    if tier == "UNKNOWN":
        return None
    base = STAGE2_PERFORMANCE_CLASS_BASE[tier]
    placing = {1: 8.0, 2: 5.0, 3: 2.0, 4: 0.0, 5: -2.0}.get(pos, -6.0)
    return round(clamp(base + placing), 1)


def best_performance(
    runs: list[dict] | None, scorer=performance_points
) -> tuple[float | None, dict | None]:
    scored = [(scorer(x), x) for x in (runs or [])]
    scored = [(p, r) for p, r in scored if p is not None]
    if not scored:
        return None, None
    return max(scored, key=lambda x: (x[0], str(x[1].get("date", ""))))

def recent_form_performance(
    runs: list[dict] | None, limit: int = 4, scorer=performance_points
) -> dict:
    """Use the latest four verified pre-race results; average leads, peak supports."""
    scored = []
    for run in (runs or [])[:limit]:
        points = scorer(run)
        if points is not None:
            scored.append({"points": points, "run": run})
    if not scored:
        return {
            "composite": None, "average": None, "peak": None,
            "used": 0, "evidence": [],
        }
    values = [x["points"] for x in scored]
    average = sum(values) / len(values)
    peak = max(values)
    composite = 0.75 * average + 0.25 * peak
    return {
        "composite": round(composite, 1),
        "average": round(average, 1),
        "peak": round(peak, 1),
        "used": len(scored),
        "evidence": scored,
    }

def next_start_performance(next_starts: list[dict] | None) -> tuple[float | None, dict | None, str]:
    """Score the immediate next start; use the next-next only if unreadable."""
    runs = sorted((next_starts or []), key=lambda x: str(x.get("date", "")))
    # Excluded/cancelled records are not starts; skip them. A verified DNF or
    # disqualification is a readable next-start outcome, not a reason to use
    # the next-next result as a fallback.
    runs = [
        run for run in runs
        if not re.search(r"除外|取消|発走除外", str(run.get("result_summary", "")))
    ]
    if not runs:
        return None, None, "no_next_start"
    first_result = str(runs[0].get("result_summary", ""))
    if re.search(r"中止|失格|競走中止", first_result):
        return None, runs[0], "next_start_nonfinish"
    score = performance_points(runs[0])
    if score is not None:
        return score, runs[0], "next_start"
    if len(runs) > 1:
        second_result = str(runs[1].get("result_summary", ""))
        if re.search(r"中止|失格|競走中止", second_result):
            return None, runs[1], "next_next_nonfinish_fallback"
        score = performance_points(runs[1])
        if score is not None:
            return score, runs[1], "next_next_fallback"
    return None, None, "next_start_result_unreadable"



def best_career_performance(
    runs: list[dict] | None, scorer=stage2_performance_points
) -> tuple[float | None, dict | None, str]:
    """Use the best verified achievement across all tracked later starts.

    The immediate next start is not a sufficient proxy for opponent quality:
    subsequent starts through the target-date cutoff must also be considered.
    """
    candidates = []
    for run in runs or []:
        if re.search(r"除外|取消|発走除外|中止|失格|競走中止",
                     str(run.get("result_summary", ""))):
            continue
        points = scorer(run)
        if points is not None:
            candidates.append((points, run))
    if not candidates:
        nonfinish = next((run for run in (runs or []) if re.search(
            r"中止|失格|競走中止", str(run.get("result_summary", "")))), None)
        if nonfinish:
            return None, nonfinish, "next_start_nonfinish"
        return None, None, "next_start_result_unreadable" if runs else "no_next_start"
    points, run = max(candidates, key=lambda item: (
        item[0], str(item[1].get("date", ""))))
    return points, run, "best_career_achievement"


def followup_evidence_status(
    score: float | None,
    basis: str,
    tracker_status: str | None,
) -> str:
    """Distinguish verified absence from failed or unreadable follow-up evidence."""
    if score is not None:
        return "found"
    if basis == "next_start_nonfinish":
        return "verified_nonfinish"
    if basis == "no_next_start" and tracker_status == "no_later_start_in_profile_history":
        return "no_later_start_in_profile_history"
    if basis == "next_start_result_unreadable":
        return "unreadable_next_start"
    if basis == "next_next_nonfinish_fallback":
        return "partial_next_start_unreadable"
    return tracker_status or "insufficient_history"

def weighted_average(rows: list[tuple[float, float]]) -> tuple[float | None, int]:
    """Average verified values only; missing evidence is never assigned 50."""
    if not rows:
        return None, 0
    return sum(v * w for v, w in rows) / sum(w for _, w in rows), len(rows)


def race_content_points(race: dict) -> tuple[float | None, list]:
    """Score race-content only when verified top-three time data exists."""
    field = race.get("field", []) or []
    top3 = sorted(
        [h for h in field if finish_position(h.get("finish")) in (1, 2, 3)],
        key=lambda h: finish_position(h.get("finish")),
    )
    times = []
    for horse in top3:
        detail = str(horse.get("result_detail", ""))
        match = re.search(r"(?<!\d)(\d{1,2}):(\d{2}\.\d)", detail)
        if match:
            times.append((finish_position(horse.get("finish")),
                          int(match.group(1)) * 60 + float(match.group(2))))
    evidence = []
    raw = None
    if len(times) >= 2:
        spread = round(max(x[1] for x in times) - min(x[1] for x in times), 2)
        raw = 75.0 if spread <= 0.2 else 65.0 if spread <= 0.4 else 55.0 if spread <= 0.7 else 50.0 if spread <= 1.0 else 40.0
        evidence.append({"kind": "top3_time_spread_seconds", "value": round(spread, 2)})

    metrics = race.get("race_metrics", {}) or {}
    if metrics.get("lap_data_verified"):
        evidence.append({
            "kind": "official_lap_times",
            "lap_times": metrics.get("lap_times", []),
            "closing_4f": metrics.get("closing_4f"),
            "closing_3f": metrics.get("closing_3f"),
            "pace_shape": metrics.get("pace_shape"),
            "early_late_delta": metrics.get("early_late_delta"),
        })
    if metrics.get("corner_data_verified"):
        evidence.append({
            "kind": "official_corner_positions",
            "corners": sorted(metrics.get("corner_positions", {}).keys()),
        })
    return raw, evidence


def scoring_field_with_top_five(race: dict) -> list[dict]:
    """Merge unified 1st-5th follow-up histories into the scored race field."""
    field = [dict(row) for row in (race.get("field", []) or [])]
    if "top5_followup" not in race:
        return field
    for followup in race.get("top5_followup", []) or []:
        name = normalized_horse_name(followup.get("horse_name"))
        if not name:
            continue
        matches = [
            row for row in field
            if normalized_horse_name(row.get("horse_name")) == name
        ]
        if len(matches) == 1:
            target = matches[0]
            for key in ("next_starts", "career_tracking_status", "followup_relevant"):
                if key in followup:
                    target[key] = followup[key]
        elif not matches:
            field.append(dict(followup))
        # Ambiguous same-name rows are deliberately not guessed or merged.
    return field


def score_reference_race(race: dict, *, use_career_peak: bool = False) -> dict:
    tier = class_tier(race.get("race_summary", ""))
    grade_scale = STAGE2_CLASS_POINTS if use_career_peak else CLASS_POINTS
    grade_value = grade_scale[tier] if tier != "UNKNOWN" else None
    field_scorer = stage2_performance_points if use_career_peak else performance_points

    field = scoring_field_with_top_five(race)
    field_pre_rows = []
    for horse in field:
        prior_form = recent_form_performance(
            horse.get("prior_races", []), limit=4, scorer=field_scorer
        )
        prior_best, prior_run = best_performance(
            horse.get("prior_races", [])[:4], scorer=field_scorer
        )
        field_pre_rows.append({
            "horse_name": horse.get("horse_name"),
            "finish": finish_position(horse.get("finish")),
            "prior_best_points": prior_best,
            "prior_best_race": prior_run,
            "prior_form_average_points": prior_form["average"],
            "prior_form_peak_points": prior_form["peak"],
            "prior_form_composite_points": prior_form["composite"],
            "prior_form_races_used": prior_form["used"],
            "prior_form_evidence": prior_form["evidence"],
            "prior_race_count": min(4, len(horse.get("prior_races", []))),
            "reference_race_verified_in_profile": horse.get("reference_race_verified_in_profile") is True,
            "evidence_status": "found" if prior_form["composite"] is not None else "insufficient_history",
            "_value": prior_form["composite"],
        })
    tracked_prior_values = [
        (x["_value"], 1.0) for x in field_pre_rows if x["_value"] is not None
    ]
    field_pre_score, field_pre_count = weighted_average(tracked_prior_values)
    # A horse with no starts before this reference race is not a missing
    # profile: when its profile confirms the reference race, prior-form scoring
    # is genuinely not applicable to that horse. Only applicable horses belong
    # in the component-coverage denominator.
    field_pre_not_applicable = [
        row for row, horse in zip(field_pre_rows, field)
        if row["prior_race_count"] == 0
        and horse.get("reference_race_verified_in_profile") is True
    ]
    field_pre_eligible_count = len(field) - len(field_pre_not_applicable)
    field_pre_coverage = (
        field_pre_count / field_pre_eligible_count
        if field_pre_eligible_count else 0.0
    )
    if not field:
        field_pre_history_status = "no_field"
    elif field_pre_eligible_count == 0:
        field_pre_history_status = "not_applicable_no_prior_starts"
    elif field_pre_count == field_pre_eligible_count:
        field_pre_history_status = "complete"
    else:
        field_pre_history_status = "partial"

    unified_top5 = race.get("top5_followup") or []
    if unified_top5:
        top3 = [
            row for row in unified_top5
            if finish_position(row.get("finish")) in (1, 2, 3)
        ]
    else:
        top3 = race.get("top3_followup", []) or []
    top3_values = []
    top3_rows = []
    finish_weights = {1: 1.0, 2: 0.9, 3: 0.8}
    for horse in top3:
        next_starts = horse.get("next_starts", [])
        best, best_run, followup_basis = (
            best_career_performance(next_starts, scorer=field_scorer)
            if use_career_peak else next_start_performance(next_starts)
        )
        pos = finish_position(horse.get("finish"))
        weight = finish_weights.get(pos, 0.8)
        if best is not None:
            top3_values.append((best, weight))
        followup_tier = class_tier(best_run.get("race_summary", "")) if best_run else None
        followup_pos = finish_position(best_run.get("result_summary", "")) if best_run else None
        followup_class_points = (
            STAGE2_PERFORMANCE_CLASS_BASE.get(followup_tier)
            if use_career_peak else PERFORMANCE_CLASS_BASE.get(followup_tier)
        ) if followup_tier else None
        followup_placing_points = (
            {1: 10.0, 2: 7.0, 3: 4.0, 4: 1.0, 5: -1.0}.get(followup_pos, -7.0)
            if followup_pos is not None else None
        )
        evidence_status = followup_evidence_status(
            best, followup_basis,
            horse.get("career_tracking_status") or horse.get("next_start_status"),
        )
        top3_rows.append({
            "horse_name": horse.get("horse_name"), "finish": pos,
            "followup_relevant": bool(horse.get("followup_relevant") or pos in (4, 5)),
            "followup_points": best, "followup_result": best_run,
            "followup_basis": followup_basis, "next_start_count": len(next_starts),
            "followup_class_tier": followup_tier,
            "followup_class_points": followup_class_points,
            "followup_placing_points": followup_placing_points,
            "evidence_status": evidence_status,
        })
    top3_score, top3_scored_count = weighted_average(top3_values)
    complete_followup_statuses = {
        "found", "no_later_start_in_profile_history", "verified_nonfinish"
    }
    top3_count = sum(
        row["evidence_status"] in complete_followup_statuses for row in top3_rows
    )

    lower_rows = []
    for horse in field:
        pos = finish_position(horse.get("finish"))
        if pos is None or pos <= 3:
            continue
        if pos not in (4, 5) and not horse.get("followup_relevant"):
            continue
        # Score the complete tracked later career, not only the immediate
        # next start or an arbitrary two-record slice.
        later = horse.get("next_starts", []) or []
        best, best_run, followup_basis = (
            best_career_performance(later, scorer=field_scorer)
            if use_career_peak else next_start_performance(later)
        )
        weight = 1.0 / (1.0 + max(0, pos - 4) * 0.08)
        evidence_status = followup_evidence_status(
            best, followup_basis, horse.get("career_tracking_status")
        )
        lower_rows.append({
            "horse_name": horse.get("horse_name"), "finish": pos,
            "followup_relevant": bool(horse.get("followup_relevant") or pos in (4, 5)),
            "followup_points": best, "followup_result": best_run,
            "followup_basis": followup_basis, "next_start_count": len(later),
            "evidence_status": evidence_status,
            "_value": best, "_weight": weight,
        })
    lower_score, lower_scored_count = weighted_average([
        (x["_value"], x["_weight"]) for x in lower_rows if x["_value"] is not None
    ])
    lower_count = sum(
        row["evidence_status"] in complete_followup_statuses for row in lower_rows
    )
    content_score, content_evidence = race_content_points(race)

    raw_components = {
        "race_grade": grade_value,
        "field_pre_race_ability": round(field_pre_score, 1) if field_pre_score is not None else None,
        "top3_later_achievements": round(top3_score, 1) if top3_score is not None else None,
        "relevant_4_5_later_achievements": round(lower_score, 1) if lower_score is not None else None,
        "race_content": round(content_score, 1) if content_score is not None else None,
    }
    weights = {
        "race_grade": 0.05 if use_career_peak else GRADE_WEIGHT,
        "field_pre_race_ability": FIELD_PRE_WEIGHT,
        "top3_later_achievements": TOP3_CAREER_WEIGHT,
        "relevant_4_5_later_achievements": RELEVANT_4_5_WEIGHT,
        "race_content": RACE_CONTENT_WEIGHT,
    }
    top3_coverage = top3_count / len(top3) if top3 else 0.0
    lower_coverage = lower_count / len(lower_rows) if lower_rows else 1.0
    component_coverage = {
        "race_grade": 1.0 if grade_value is not None else 0.0,
        "field_pre_race_ability": field_pre_coverage,
        "top3_later_achievements": top3_coverage,
        "relevant_4_5_later_achievements": lower_coverage,
        "race_content": 1.0 if content_score is not None else 0.0,
    }
    effective_weights = {
        k: weights[k] * component_coverage[k] if raw_components[k] is not None else 0.0
        for k in raw_components
    }
    available_weight = sum(effective_weights.values())
    not_applicable_weight = (
        weights["field_pre_race_ability"] if field_pre_history_status == "not_applicable_no_prior_starts" else 0.0
    )
    if top3 and top3_score is None and all(
        row["evidence_status"] in complete_followup_statuses for row in top3_rows
    ):
        not_applicable_weight += weights["top3_later_achievements"]
    if not lower_rows or (
        lower_score is None and all(
            row["evidence_status"] in complete_followup_statuses for row in lower_rows
        )
    ):
        not_applicable_weight += weights["relevant_4_5_later_achievements"]
    # Preserve the documented rule: use confirmed components only and
    # re-normalize their configured weights. Missing evidence is not a zero.
    total = (
        round(sum(raw_components[k] * effective_weights[k] for k in raw_components if raw_components[k] is not None) / available_weight, 1)
        if available_weight >= 0.25 else None
    )
    components = {
        k: (round(value * effective_weights[k] / available_weight, 2) if value is not None and total is not None else None)
        for k, value in raw_components.items()
    }
    coverage = {
        "field_prior_history": round(field_pre_coverage, 3) if field else 0.0,
        "field_prior_history_status": field_pre_history_status,
        "field_prior_history_eligible_horses": field_pre_eligible_count,
        "field_prior_history_not_applicable_horses": len(field_pre_not_applicable),
        "top3_career": round(top3_count / len(top3), 3) if top3 else 0.0,
        "relevant_4_5_career": round(lower_count / len(lower_rows), 3) if lower_rows else 0.0,
        "race_content": content_score is not None,
        "weighted_component_coverage": round(available_weight, 3),
        "scored": total is not None,
    }
    confidence = (
        "証拠不足" if total is None else
        "高" if available_weight >= 0.70 else
        "中" if available_weight >= 0.45 else "低"
    )
    band = (
        "証拠不足" if total is None else
        "最上位" if total >= 85 else "高水準・大" if total >= 72 else
        "高水準・中" if total >= 65 else "高水準・小" if total >= 58 else
        "標準上位" if total >= 53 else "標準" if total >= 47 else "低め"
    )
    return {
        "race_url": race.get("race_url"),
        "race_summary": race.get("race_summary"),
        "race_date": race.get("race_date"),
        "target_date_cutoff": race.get("target_date_cutoff"),
        "race_metrics": race.get("race_metrics", {}),
        "grade_tier": tier,
        "field_size": len(field),
        "strength_score": total,
        "strength_band": band,
        "score_confidence": confidence,
        "score_components": components,
        "component_coverage": component_coverage,
        "component_raw_scores": raw_components,
        "available_component_weight": round(available_weight, 3),
        "not_applicable_component_weight": round(not_applicable_weight, 3),
        "verified_component_weight": round(available_weight, 3),
        "evidence_coverage": {
            **coverage,
            "top3_career_status": "complete" if top3 and top3_count == len(top3) else "partial",
            "relevant_4_5_career_status": (
                "not_applicable_no_relevant_horses" if not lower_rows else
                "complete" if lower_count == len(lower_rows) else "partial"
            ),
        },
        "field_pre_race_history_status": field_pre_history_status,
        "field_pre_race_eligible_horse_count": field_pre_eligible_count,
        "field_pre_race_not_applicable_horse_count": len(field_pre_not_applicable),
        "top3_career_evidence": top3_rows,
        "relevant_4_5_career_evidence": [
            {k: v for k, v in x.items() if not k.startswith("_")} for x in lower_rows
        ],
        "field_pre_race_evidence": [
            {k: v for k, v in x.items() if not k.startswith("_")} for x in field_pre_rows
        ],
        "race_content_evidence": content_evidence,
    }



def normalized_horse_name(value: object) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def unique_name_match(rows: list[dict], name: object) -> dict | None:
    target = normalized_horse_name(name)
    if not target:
        return None
    matches = [row for row in rows or [] if normalized_horse_name(row.get("horse_name")) == target]
    return matches[0] if len(matches) == 1 else None


def direct_head_to_head(reference_races: list[dict]) -> dict[tuple[str, str], dict]:
    """Summarize verified direct results between horses in the current target field."""
    evidence_by_horse = defaultdict(list)
    for race in reference_races:
        appearances = race.get("appearances_in_target_field", []) or []
        if len(appearances) < 2:
            continue
        targets = []
        seen = set()
        for app in appearances:
            name = str(app.get("horse_name") or "")
            target_number = str(app.get("horse_number") or "")
            matched = unique_name_match(race.get("field", []), name)
            pos = finish_position(matched.get("finish")) if matched else None
            identity = (target_number, name)
            if name and pos is not None and identity not in seen:
                seen.add(identity)
                targets.append((identity, name, pos))
        for i, (identity, name, pos) in enumerate(targets):
            for other_identity, other_name, other_pos in targets[i + 1:]:
                if pos < other_pos:
                    outcome, reverse = "win", "loss"
                elif pos > other_pos:
                    outcome, reverse = "loss", "win"
                else:
                    outcome = reverse = "draw"
                base = {
                    "race_url": race.get("race_url"),
                    "race_summary": race.get("race_summary"),
                    "race_date": race.get("race_date"),
                }
                evidence_by_horse[identity].append({
                    **base, "opponent_horse_name": other_name,
                    "opponent_target_horse_number": other_identity[0],
                    "finish": pos, "opponent_finish": other_pos,
                    "outcome": outcome,
                })
                evidence_by_horse[other_identity].append({
                    **base, "opponent_horse_name": name,
                    "opponent_target_horse_number": identity[0],
                    "finish": other_pos, "opponent_finish": pos,
                    "outcome": reverse,
                })
    output = {}
    for identity, evidence in evidence_by_horse.items():
        wins = sum(x["outcome"] == "win" for x in evidence)
        draws = sum(x["outcome"] == "draw" for x in evidence)
        losses = sum(x["outcome"] == "loss" for x in evidence)
        count = wins + draws + losses
        output[identity] = {
            "direct_head_to_head_count": count,
            "direct_head_to_head_wins": wins,
            "direct_head_to_head_draws": draws,
            "direct_head_to_head_losses": losses,
            "direct_head_to_head_score": round(100.0 * (wins + 0.5 * draws) / count, 1) if count else None,
            "direct_opponent_count": len({x["opponent_horse_name"] for x in evidence}),
            "direct_head_to_head_evidence": sorted(
                evidence, key=lambda x: (x.get("race_date") or "", x.get("race_summary") or ""), reverse=True
            ),
        }
    return output




def canonical_reference_race_key(url: str) -> str:
    """Use JRA CNAME as race identity so www/app/sp host variants deduplicate."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    cname = parse_qs(parsed.query).get("CNAME", [None])[0]
    if cname:
        return f"CNAME:{cname}"
    return raw


def expected_reference_urls_by_horse(source: dict) -> dict[tuple[str, object], set[str]]:
    """Count every date-verified target-horse reference URL, including fetch failures."""
    expected = defaultdict(set)
    for target_race in source.get("races", []) or []:
        for runner in target_race.get("runners", []) or []:
            name, number = runner.get("horse_name"), runner.get("horse_number")
            if not name:
                continue
            identity = (name, number)
            for past in runner.get("recent_history", []) or []:
                url = past.get("race_result_url") or past.get("url")
                key = canonical_reference_race_key(url)
                if key:
                    expected[identity].add(key)
    return expected

def rank_horse_opponent_levels(horses: list[dict]) -> list[dict]:
    """Rank by average only; preserve source order for exact average ties."""
    horses.sort(
        key=lambda row: (
            row["opponent_level_average"]
            if row["opponent_level_average"] is not None else -1
        ),
        reverse=True,
    )
    rank = 0
    for horse in horses:
        if horse["opponent_level_average"] is not None:
            rank += 1
            horse["rank"] = rank
            horse["opponent_level_status"] = "scored"
        else:
            horse["rank"] = None
            horse["opponent_level_status"] = "evidence_insufficient"
    return horses

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="jra_opponent_data.json")
    parser.add_argument("--source", default="jra_week_data.json")
    parser.add_argument("--output", default="jra_opponent_scored.json")
    args = parser.parse_args()
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    source = json.loads(Path(args.source).read_text(encoding="utf-8"))

    scored = []
    by_horse = defaultdict(list)
    expected_reference_urls = expected_reference_urls_by_horse(source)
    direct_records = direct_head_to_head(data.get("reference_races", []))
    # Include every target runner, even when no reference race can be scored.
    for target_race in source.get("races", []) or []:
        for runner in target_race.get("runners", []) or []:
            name, number = runner.get("horse_name"), runner.get("horse_number")
            if name:
                by_horse[(name, number)]
    for race in data.get("reference_races", []):
        result = score_reference_race(race)
        scored.append(result)
        for app in race.get("appearances_in_target_field", []):
            name, number = app.get("horse_name"), app.get("horse_number")
            if name:
                pos = None
                matched = unique_name_match(race.get("field", []), name)
                if matched is not None:
                    pos = finish_position(matched.get("finish"))
                by_horse[(name, number)].append({
                    "race_summary": race.get("race_summary"),
                    "race_url": race.get("race_url"),
                    "finish": pos,
                    "race_strength_score": result["strength_score"],
                    "race_strength_band": result["strength_band"],
                    "race_strength_confidence": result["score_confidence"],
                    "race_strength_coverage": result["verified_component_weight"],
                    "race_strength_available_component_weight": result["available_component_weight"],
                    "race_strength_not_applicable_weight": result["not_applicable_component_weight"],
                    "race_strength_components": result["score_components"],
                    "race_strength_component_coverage": result["component_coverage"],
                    "race_strength_evidence_coverage": result["evidence_coverage"],
                    "race_strength_field_prior_history_status": result["field_pre_race_history_status"],
                })

    horses = []
    for (name, number), rows in by_horse.items():
        confidence_weight = {"高": 1.0, "中": 0.7, "低": 0.4}
        weighted_values = [
            (x["race_strength_score"], confidence_weight.get(x.get("race_strength_confidence"), 0.0))
            for x in rows if x.get("race_strength_score") is not None
        ]
        values = [value for value, _ in weighted_values]
        weight_sum = sum(weight for _, weight in weighted_values)
        expected_count = len(expected_reference_urls.get((name, number), set()))
        reference_count = expected_count if expected_count else len(rows)
        horses.append({
            "horse_name": name, "horse_number": number,
            "reference_race_count": reference_count,
            "expected_reference_race_count": reference_count,
            "scored_reference_race_count": len(values),
            "missing_or_unscored_reference_race_count": max(0, reference_count - len(values)),
            "opponent_level_coverage": round(len(values) / reference_count, 3) if reference_count else 0.0,
            "opponent_level_average": round(sum(value * weight for value, weight in weighted_values) / weight_sum, 1) if weight_sum else None,
            "opponent_level_peak": round(max(values), 1) if values else None,
            **direct_records.get((str(number or ""), str(name or "")), {
                "direct_head_to_head_count": 0, "direct_head_to_head_wins": 0,
                "direct_head_to_head_draws": 0, "direct_head_to_head_losses": 0,
                "direct_head_to_head_score": None, "direct_opponent_count": 0,
                "direct_head_to_head_evidence": [],
            }),
            "reference_races": rows,
        })
    rank_horse_opponent_levels(horses)

    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official race results and horse profiles",
        "scoring_version": "1.9",
        "target_date": source.get("requested_date"),
        "target_runner_entries": source.get("runner_entries", 0),
        "target_horse_count": len(horses),
        "unique_reference_races": len(scored),
        "horse_count_with_reference_scores": sum(1 for h in horses if h["opponent_level_average"] is not None),
        "reference_races_with_scores": sum(1 for r in scored if r["strength_score"] is not None),
        "reference_races_with_complete_field_prior_history": sum(
            1 for r in scored if (r.get("evidence_coverage") or {}).get("field_prior_history", 0) >= 1.0
        ),
        "average_field_prior_history_coverage": round(
            sum((r.get("evidence_coverage") or {}).get("field_prior_history", 0) for r in scored) / len(scored), 3
        ) if scored else 0.0,
        "reference_races_with_complete_scoring_evidence": sum(
            1 for r in scored if (r.get("verified_component_weight", 0) + r.get("not_applicable_component_weight", 0)) >= 1.0
        ),
        "average_verified_component_weight": round(
            sum(r.get("verified_component_weight", 0) for r in scored) / len(scored), 3
        ) if scored else 0.0,
        "reference_races": scored,
        "horses": horses,
        "scoring_weights": {
            "race_grade": GRADE_WEIGHT,
            "field_pre_race_ability": FIELD_PRE_WEIGHT,
            "top3_later_achievements": TOP3_CAREER_WEIGHT,
            "relevant_4_5_later_achievements": RELEVANT_4_5_WEIGHT,
            "race_content": RACE_CONTENT_WEIGHT,
        },
        "method": [
            "全参考レースをURLで重複排除して一度だけ採点する。",
            "レース格は15%。格だけでレース順位を決めない。",
            "出走馬のレース前能力は直近4走の平均を75%、ピークを25%として集約し、レース水準の20%で評価する。",
            "1〜3着馬の次走実績を最優先し、次走の結果が判定不能な場合だけ次々走で補完する。G1勝利はG1のクラス点と1着加点で強く評価する。",
            "4・5着馬に加え、3着馬とのタイム差が0.5秒以内または上がり3F上位3位の中団馬を補助対象にし、次走を評価する。判定不能時のみ次々走で補完する。",
            "レース内容は検証済みの上位馬タイム差がある場合だけ採点し、ラップ・ペース・コーナー位置は取得できた範囲を根拠として保存する。未取得項目は加点・減点しない。",
            "データ不足は他項目へのウェイト再配分を行わず、各項目の固定ウェイト内で反映し、根拠カバレッジを別に記録する。",
            "算出したレース水準を、そのレースに出走した対象馬全員の過去対戦レベルに反映する。",
            "対象馬同士が同じ参考レースで直接対決した場合、公式着順から勝敗・引分・対戦数を別指標として集計する。直接対決は証拠がある場合のみ表示し、未対戦を負け扱いしない。",
        ],
        "limitations": [
            "確認済み項目の合計実効ウェイトが25%未満の参考レースは数値化せず、信頼度を併記する。",
            "キャリア追跡はJRA馬プロフィールに掲載された範囲（取得上限100走）に依存する。",
            "これは過去対戦レベル指標。各馬の過去走100点能力採点・調教点との統合は別工程。",
        ],
    }
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "scoring_version": output["scoring_version"],
        "unique_reference_races": len(scored),
        "horse_count": len(horses),
        "reference_races_with_4_5_followup_evidence": sum(
            x.get("evidence_coverage", {}).get("relevant_4_5_career", 0) > 0 for x in scored
        ),
        "reference_races_with_complete_field_prior_history": output["reference_races_with_complete_field_prior_history"],
        "average_field_prior_history_coverage": output["average_field_prior_history_coverage"],
        "reference_races_with_complete_scoring_evidence": output["reference_races_with_complete_scoring_evidence"],
        "average_verified_component_weight": output["average_verified_component_weight"],
        "output": args.output,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
