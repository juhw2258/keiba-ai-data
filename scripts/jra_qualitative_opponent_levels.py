#!/usr/bin/env python3
"""Build Stage 2 opponent levels with independent categorical evidence rules.

Each target horse is assessed against the verified career evidence of its
actual rivals, then adjusted for its own result in that reference race.
No legacy numeric scorer, aggregate score, average, peak, or ranking is used.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import unicodedata

LEVELS = ["最上位", "かなり高い", "高い", "標準", "低い", "とても低い", "評価材料不足"]
TIER_LABEL = {
    "DEBUT": "新馬", "MAIDEN": "未勝利", "1WIN": "1勝クラス",
    "2WIN": "2勝クラス", "3WIN": "3勝クラス", "OPEN": "オープン",
    "LISTED": "リステッド", "G3": "G3", "G2": "G2", "G1": "G1",
}


def canonical_race_key(url: object) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    cname = parse_qs(urlparse(raw).query).get("CNAME", [None])[0]
    return f"CNAME:{cname}" if cname else raw


def race_url_map(payload: dict) -> dict:
    result = {}
    for race in payload.get("reference_races", []) or []:
        key = canonical_race_key(race.get("race_url") or race.get("url"))
        if key:
            result[key] = race
    return result


def normalized_name(value: object) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def finish_position(value: object) -> int | None:
    match = re.search(r"(\d+)着?", str(value or ""))
    return int(match.group(1)) if match else None


def race_tier(summary: object) -> str:
    text = str(summary or "")
    patterns = [
        (("GⅠ", "G1"), "G1"), (("GⅡ", "G2"), "G2"),
        (("GⅢ", "G3"), "G3"), (("リステッド", "L競走"), "LISTED"),
        (("オープン", "OP"), "OPEN"), (("3勝クラス", "3勝"), "3WIN"),
        (("2勝クラス", "2勝"), "2WIN"), (("1勝クラス", "1勝"), "1WIN"),
        (("未勝利",), "MAIDEN"), (("新馬", "メイクデビュー"), "DEBUT"),
    ]
    for tokens, tier in patterns:
        if any(token in text for token in tokens):
            return tier
    return "UNKNOWN"


def official_race_name_from_summary(value: object) -> str | None:
    """Extract the official race title from the JRA profile's full race summary."""
    summary = re.sub(r"\s+", " ", str(value or "")).strip()
    if not summary:
        return None
    # JRA horse-profile histories include the complete official race header,
    # even when the result page's heading selector did not yield race_name.
    body_match = re.search(
        r"天候\s+.+?\s+(?:芝|ダート|ダ)\s+(?:良|稍重|重|不良)\s+(.+)$",
        summary,
    )
    if not body_match:
        return None
    body = body_match.group(1).strip()
    generic = re.match(
        r"((?:2歳|3歳|3歳以上)\s*(?:新馬|未勝利|[123]勝クラス))(?=\s|$)",
        body,
    )
    if generic:
        return generic.group(1)
    named = re.match(
        r"(.+?)\s+(?=(?:2歳|3歳|3歳以上|障害[34]歳以上)\s)",
        body,
    )
    if named:
        name = named.group(1).strip()
        if name and not re.fullmatch(r"(?:芝|ダート|ダ)", name):
            return name
    # Some JRA summaries omit the explicit age/class separator; retain a
    # clearly recognizable graded/listed race title only.
    graded = re.match(r"(.+?\s+G[123ⅠⅡⅢ])(?=\s|$)", body)
    return graded.group(1).strip() if graded else None


def verified_results(row: dict) -> list[dict]:
    """Use only JRA-origin history rows or explicitly matched official result pages."""
    return [
        item for item in (row.get("next_starts") or [])
        if item.get("jra_profile_history_verified") is True
        or item.get("official_result_verified") is True
        or item.get("official_result_status") == "verified"
    ]


def followup_rows_for_assessment(reference: dict) -> list[dict]:
    """Use unified 1st-5th evidence and preserve additional relevant midpack evidence."""
    if "top5_followup" in reference:
        top5 = list(reference.get("top5_followup") or [])
        # The legacy supplementary list also contains 4th/5th; retain only
        # positions beyond fifth here so those finishers are never double-counted.
        extra_relevant = [
            row for row in (reference.get("relevant_4_5_followup") or [])
            if (finish_position(row.get("finish")) or 0) > 5
        ]
        return top5 + extra_relevant
    return (
        list(reference.get("top3_followup") or [])
        + list(reference.get("relevant_4_5_followup") or [])
    )


def finish_display_label(value: object) -> str:
    """Preserve official non-finisher outcomes instead of inventing a placing."""
    position = finish_position(value)
    if position is not None:
        return f"{position}着"
    text = str(value or "")
    for label in ("競走中止", "中止", "取消", "除外", "失格", "落馬"):
        if label in text:
            return label
    return "着順未確認"


def top_five_followup_summary(reference: dict) -> list[dict]:
    """Expose next-start evidence for the official field's exact first-five finishers."""
    source_rows = [
        row for row in followup_rows_for_assessment(reference)
        if finish_position(row.get("finish")) in (1, 2, 3, 4, 5)
    ]
    official_top_five = [
        row for row in (reference.get("field") or [])
        if finish_position(row.get("finish")) in (1, 2, 3, 4, 5)
    ]
    # The official result table is the identity/placing authority. Tracker
    # records may enrich it, but may never replace it with a different horse.
    if official_top_five:
        official_top_five.sort(key=lambda row: finish_position(row.get("finish")) or 99)
        rows = []
        used = set()
        for finisher in official_top_five:
            position = finish_position(finisher.get("finish"))
            name = normalized_name(finisher.get("horse_name"))
            candidates = [
                (index, row) for index, row in enumerate(source_rows)
                if index not in used
                and finish_position(row.get("finish")) == position
                and normalized_name(row.get("horse_name")) == name
            ]
            if candidates:
                index, row = candidates[0]
                used.add(index)
                rows.append(row)
            else:
                rows.append({
                    "finish": position,
                    "horse_name": finisher.get("horse_name"),
                    "career_tracking_status": "top_five_followup_record_missing",
                    "next_starts": [],
                })
    else:
        rows = sorted(
            source_rows,
            key=lambda row: finish_position(row.get("finish")) or 99,
        )

    output = []
    seen = set()
    for row in rows:
        position = finish_position(row.get("finish"))
        name = normalized_name(row.get("horse_name"))
        identity = (position, name)
        if identity in seen:
            continue
        seen.add(identity)
        starts = sorted(
            verified_results(row),
            key=lambda item: (str(item.get("date") or ""), str(item.get("race_summary") or "")),
        )
        immediate = starts[0] if starts else None
        tracker_status = str(
            row.get("career_tracking_status")
            or row.get("next_start_status")
            or ""
        )
        if immediate:
            status = "verified"
        elif tracker_status == "no_later_start_in_profile_history":
            status = "no_later_start_in_profile_history"
        elif tracker_status:
            status = tracker_status
        else:
            status = "followup_result_unverified"
        output.append({
            "finish": position,
            "horse_name": row.get("horse_name"),
            "next_start_race_name": (
                immediate.get("official_race_name")
                or immediate.get("race_name")
                or official_race_name_from_summary(immediate.get("race_summary"))
            ) if immediate else None,
            "next_start_race_name_status": (
                "verified" if immediate and (
                    immediate.get("official_race_name")
                    or immediate.get("race_name")
                    or official_race_name_from_summary(immediate.get("race_summary"))
                ) else "unverified" if immediate else "not_applicable"
            ),
            "next_start_race_summary": immediate.get("race_summary") if immediate else None,
            "next_start_finish": finish_position(immediate.get("result_summary")) if immediate else None,
            "next_start_finish_label": finish_display_label(immediate.get("result_summary")) if immediate else None,
            "next_start_result": immediate.get("result_summary") if immediate else None,
            "next_start_date": immediate.get("date") if immediate else None,
            "followup_status": status,
            "verified_next_start_count": len(starts),
            "non_start_next_start_records": [{
                "race_name": (
                    item.get("official_race_name")
                    or item.get("race_name")
                    or official_race_name_from_summary(item.get("race_summary"))
                ),
                "result": item.get("result_summary"),
                "finish_label": finish_display_label(item.get("result_summary")),
                "date": item.get("date"),
            } for item in (row.get("non_start_next_start_records") or [])],
            "verified_next_starts": [{
                "race_name": (
                    item.get("official_race_name")
                    or item.get("race_name")
                    or official_race_name_from_summary(item.get("race_summary"))
                ),
                "race_summary": item.get("race_summary"),
                "finish": finish_position(item.get("result_summary")),
                "finish_label": finish_display_label(item.get("result_summary")),
                "result": item.get("result_summary"),
                "date": item.get("date"),
            } for item in starts],
        })
    return output


def top_five_followup_reason(rows: list[dict]) -> str:
    """Compact, auditable interpretation of the first-five follow-up evidence."""
    if not rows:
        return "上位5頭の次走実績は取得できていない。"
    parts = []
    for row in rows:
        label = f"{row.get('finish')}着 {row.get('horse_name') or '馬名未確認'}"
        if row.get("followup_status") == "verified":
            race = row.get("next_start_race_name")
            placing = row.get("next_start_finish_label") or "着順未確認"
            if race:
                note = "（取消・除外等の非出走記録は次走から除外）" if row.get("non_start_next_start_records") else ""
                parts.append(f"{label}→{race} {placing}{note}")
            else:
                parts.append(f"{label}→次走レース名未確認 {placing}")
        elif row.get("followup_status") == "no_later_start_in_profile_history":
            non_starts = row.get("non_start_next_start_records") or []
            if non_starts:
                details = "／".join(
                    f"{item.get('race_name') or 'レース名未確認'} "
                    f"{item.get('finish_label') or '着順未確認'}"
                    for item in non_starts
                )
                parts.append(f"{label}→対象日まで実際の出走なし（非出走記録: {details}）")
            else:
                parts.append(f"{label}→対象日まで次走なし")
        else:
            parts.append(f"{label}→次走実績未確認（{row.get('followup_status')}）")
    return "上位5頭の次走実績: " + "／".join(parts) + "。"


def verified_prior_results(row: dict) -> list[dict]:
    # Prior results were collected from JRA horse profiles and official result pages.
    return [x for x in (row.get("prior_races") or []) if x.get("result_summary")]


def opponent_achievement(row: dict) -> tuple[int, int, int]:
    """Return counts of elite, strong and ordinary verified achievements."""
    elite = strong = ordinary = 0
    for item in verified_prior_results(row) + verified_results(row):
        pos = finish_position(item.get("result_summary"))
        tier = race_tier(item.get("race_summary"))
        if pos is None:
            continue
        if tier in {"G1", "G2", "G3"} and pos <= 3:
            elite += 1
        elif tier in {"LISTED", "OPEN", "3WIN", "2WIN", "1WIN"} and pos <= 3:
            strong += 1
        elif pos == 1 or (pos <= 3 and tier in {"MAIDEN", "DEBUT"}):
            ordinary += 1
    return elite, strong, ordinary


def own_performance_adjustment(subject: dict) -> int:
    """Reflect finish position and verified numeric margin, without inventing data."""
    pos = finish_position(subject.get("finish"))
    detail = str(subject.get("result_detail") or "")
    margin = result_margin_seconds(detail)
    extreme_loss = bool(re.search(r"大差|１０馬身|二桁馬身", detail))
    if pos is None:
        return 0
    if pos == 1:
        return 1
    if pos <= 3:
        if extreme_loss:
            return 0
        return 1 if margin is not None and margin <= 0.2 else 0
    if pos <= 5:
        return 1 if margin is not None and margin <= 0.2 else 0
    if pos >= 10 or extreme_loss:
        return -2
    if margin is not None and margin <= 0.2:
        return 0
    return -1


def assess(reference: dict | None, target_horse_name: object = None) -> dict:
    if not isinstance(reference, dict) or not reference.get("field"):
        return {
            "level": "評価材料不足",
            "reason": "JRA公式の参考レース結果・出走馬情報を確認できていない。",
            "evidence_status": "missing",
            "top_five_followup": [],
            "followup_analysis": "参考レース自体を確認できていないため、上位5頭と次走実績は判定できない。",
        }

    field = [dict(row) for row in (reference.get("field") or [])]
    # Merge the unified first-five follow-up evidence by exact horse identity.
    # Legacy tracker artifacts without top5_followup retain the old two-list path.
    followup_rows = followup_rows_for_assessment(reference)
    top_five_summary = top_five_followup_summary(reference)
    official_top_five_ids = {
        (finish_position(row.get("finish")), normalized_name(row.get("horse_name")))
        for row in top_five_summary
    }
    followup_rows = [
        row for row in followup_rows
        if finish_position(row.get("finish")) not in (1, 2, 3, 4, 5)
        or (finish_position(row.get("finish")), normalized_name(row.get("horse_name"))) in official_top_five_ids
    ]
    followup_reason = top_five_followup_reason(top_five_summary)
    expected_top_five = [
        row for row in (reference.get("field") or [])
        if finish_position(row.get("finish")) in (1, 2, 3, 4, 5)
    ]
    top_five_complete = (
        len(top_five_summary) == len(expected_top_five)
        and all(
            row.get("followup_status") in {"verified", "no_later_start_in_profile_history"}
            for row in top_five_summary
        )
    )
    for followup in followup_rows:
        name = normalized_name(followup.get("horse_name"))
        matches = [row for row in field if normalized_name(row.get("horse_name")) == name]
        if len(matches) == 1:
            matches[0]["next_starts"] = verified_results(followup)
    target = normalized_name(target_horse_name)
    matched = [h for h in field if normalized_name(h.get("horse_name")) == target]
    if not target or len(matched) != 1:
        return {
            "level": "評価材料不足",
            "reason": "対象馬と参考レース公式結果の馬名を一意に照合できない。",
            "evidence_status": "identity_unverified",
            "top_five_followup": top_five_summary,
            "followup_analysis": followup_reason,
        }
    subject = matched[0]
    if not top_five_complete:
        return {
            "level": "評価材料不足",
            "reason": "参考レース上位5頭の次走以降実績が全頭分そろっていないため、対戦レベルを確定しない。",
            "evidence_status": "insufficient_top_five_followup",
            "subject_finish": finish_position(subject.get("finish")),
            "top_five_followup": top_five_summary,
            "followup_analysis": followup_reason,
        }
    rivals = [h for h in field if normalized_name(h.get("horse_name")) != target]
    rival_evidence = [opponent_achievement(h) for h in rivals]
    elite = sum(x[0] for x in rival_evidence)
    strong = sum(x[1] for x in rival_evidence)
    ordinary = sum(x[2] for x in rival_evidence)
    verified_rivals = sum(bool(verified_prior_results(h) or verified_results(h)) for h in rivals)
    minimum_verified_rivals = min(
        4,
        sum(
            1 for row in expected_top_five
            if normalized_name(row.get("horse_name")) != target
        ),
    )
    if minimum_verified_rivals == 0 or verified_rivals < minimum_verified_rivals:
        return {
            "level": "評価材料不足",
            "reason": "上位5頭の追跡結果を含め、相手実績の確認件数が判定に必要な最低数へ達していない。",
            "evidence_status": "insufficient_opponent_evidence",
            "subject_finish": finish_position(subject.get("finish")),
            "top_five_followup": top_five_summary,
            "followup_analysis": followup_reason,
        }

    # Ordinal evidence rules: no numeric composite score and no race-class shortcut.
    if elite >= 2 or (elite >= 1 and strong >= 2):
        base = 0
        basis = "相手に重賞上位実績馬が複数、または重賞実績馬と上級条件上位馬が確認できる。"
    elif elite >= 1 or strong >= 3:
        base = 1
        basis = "相手に重賞上位実績馬、または上級条件で複数の上位実績馬が確認できる。"
    elif strong >= 1 or ordinary >= 3:
        base = 2
        basis = "相手に上級条件の上位実績、または複数の勝ち上がり・上位実績馬が確認できる。"
    elif ordinary >= 1 or verified_rivals >= max(3, len(rivals) // 3):
        base = 3
        basis = "相手に勝ち上がり実績はあるが、上級条件での実績は限定的。"
    else:
        base = 4
        basis = "確認できた相手の上位実績が少なく、相手水準は低め。"

    adjustment = own_performance_adjustment(subject)
    level_index = max(0, min(5, base - adjustment))
    # "Very low" requires broad verified weak-opponent evidence. A poor
    # finish by the subject alone must never create this category.
    broad_weak_evidence = (
        base == 4
        and verified_rivals >= max(5, len(rivals) // 2)
        and elite == 0 and strong == 0 and ordinary == 0
    )
    if not broad_weak_evidence:
        level_index = min(level_index, 4)
    else:
        level_index = 5
    level = LEVELS[level_index]
    pos = finish_position(subject.get("finish"))
    own_text = (
        f"対象馬は{pos}着で、相手に対する実戦結果を反映した。"
        if pos is not None else "対象馬の着順が確認できず、本人の走りによる補正は行っていない。"
    )
    return {
        "level": level,
        "reason": f"{basis} {own_text} {followup_reason}",
        "evidence_status": "assessed",
        "reference_race_class": race_tier(reference.get("race_summary")),
        "evidence": {
            "opponents_checked": len(rivals),
            "opponents_with_verified_career_results": verified_rivals,
            "opponent_elite_achievements": elite,
            "opponent_strong_achievements": strong,
            "opponent_ordinary_achievements": ordinary,
            "subject_finish": pos,
            "subject_result_detail": subject.get("result_detail"),
            "subject_performance_adjustment": adjustment,
            "top_five_finishers_with_verified_followup": sum(
                1 for row in followup_rows_for_assessment(reference)
                if finish_position(row.get("finish")) in (1, 2, 3, 4, 5)
                and bool(verified_results(row))
            ),
            "top_five_verified_followup_records": sum(
                len(verified_results(row))
                for row in followup_rows_for_assessment(reference)
                if finish_position(row.get("finish")) in (1, 2, 3, 4, 5)
            ),
        },
        "top_five_followup": top_five_summary,
        "followup_analysis": followup_reason,
        "limitations": "JRA公式取得データで検証できた相手実績と対象馬の当該レース結果のみ使用。",
    }


def result_margin_seconds(detail: object) -> float | None:
    """Read official parenthesized winning margin when expressed in seconds."""
    text = str(detail or "")
    # Race-time text may contain the winner's time first; margins are the
    # parenthesized token after it. Keep only numeric seconds, not horse lengths.
    match = re.search(r"\((\d+(?:\.\d+)?)\)", text)
    return float(match.group(1)) if match else None


def build(ranking: dict, opponent_data: dict) -> dict:
    references = race_url_map(opponent_data)
    races_out = []
    total_runs = 0
    insufficient = 0
    for race in ranking.get("races", []) or []:
        horses_out = []
        for horse in race.get("ranking", []) or []:
            runs_out = []
            for index, run in enumerate((horse.get("past_runs") or [])[:4]):
                key = canonical_race_key(run.get("race_url"))
                assessment = assess(references.get(key) if key else None, horse.get("horse_name"))
                if assessment["level"] == "評価材料不足":
                    insufficient += 1
                total_runs += 1
                runs_out.append({
                    "past_run": ["前走", "2走前", "3走前", "4走前"][index],
                    "race_summary": run.get("race_summary"),
                    "race_url": run.get("race_url"),
                    "opponent_level": assessment,
                })
            horses_out.append({
                "horse_number": horse.get("horse_number"),
                "horse_name": horse.get("horse_name"),
                "past_races": runs_out,
            })
        race_title = str(race.get("race_title") or "")
        races_out.append({
            "target_race": {k: race.get(k) for k in ("date", "venue", "race_number", "race_title", "runner_count")},
            "opponent_level_mode": "強" if "2歳" in race_title else "普通",
            "horses": horses_out,
        })
    return {
        "schema_version": "1.2.0",
        "system": "independent_prediction_stage2_qualitative_opponent_levels",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "GitHub repository JRA official-data collector output only",
        "numeric_scores": False,
        "averages_peaks_rankings": False,
        "levels": LEVELS,
        "reference_race_count": len(references),
        "past_run_count": total_runs,
        "insufficient_evidence_count": insufficient,
        "races": races_out,
    }


def ranking_transport_from_jra_source(source: dict) -> dict:
    """Build one independent Stage-2 transport row per target race; never consume Stage 1 scores."""
    race = source.get("race") or {}
    race_rows = race.get("races") or source.get("races") or []
    runners = race.get("runners") or []
    if not runners:
        raise SystemExit("JRA公式取得データに対象出走馬がありません。")

    # The JRA collector flattens runners across every selected race. Group by
    # the official date/venue/race number instead of incorrectly assigning all
    # runners to race_rows[0] (which silently mixed fields on multi-race runs).
    metadata = {}
    for row in race_rows:
        key = (
            str(row.get("date") or ""),
            str(row.get("venue") or ""),
            str(row.get("race_number") or ""),
        )
        metadata[key] = row

    grouped = {}
    for runner in runners:
        key = (
            str(runner.get("race_date") or ""),
            str(runner.get("venue") or ""),
            str(runner.get("race_number") or ""),
        )
        if not all(key):
            raise SystemExit(
                "JRA公式取得データの出走馬に日付・競馬場・R番号がありません: "
                + str(runner.get("horse_name") or "馬名不明")
            )
        runs = [{
            "race_summary": row.get("race_summary"),
            "race_url": row.get("race_result_url") or row.get("race_url"),
        } for row in (runner.get("recent_history") or [])[:4]]
        grouped.setdefault(key, []).append({
            "horse_number": runner.get("horse_number"),
            "horse_name": runner.get("horse_name"),
            "past_runs": runs,
        })

    output_races = []
    for key, horses in sorted(grouped.items()):
        target_meta = metadata.get(key, {})
        if not target_meta:
            raise SystemExit(f"JRA公式出馬表メタデータと出走馬を照合できません: {key}")
        output_races.append({
            "date": target_meta.get("date") or key[0],
            "venue": target_meta.get("venue") or key[1],
            "race_number": target_meta.get("race_number") or key[2],
            "race_title": target_meta.get("race_title") or target_meta.get("race_label"),
            "runner_count": len(horses),
            "ranking": horses,
        })
    return {"races": output_races}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", help="JRA raw race/history JSON; preferred Stage 2-only input")
    parser.add_argument("--ranking", default="jra_provisional_ranking.json",
                        help="Legacy transport input only; ranking scores are never read")
    parser.add_argument("--opponent-data", default="jra_opponent_data.json")
    parser.add_argument("--output", default="independent_opponent_levels.json")
    args = parser.parse_args()
    if args.source:
        raw_source = json.loads(Path(args.source).read_text(encoding="utf-8"))
        ranking = ranking_transport_from_jra_source(raw_source)
    else:
        ranking = json.loads(Path(args.ranking).read_text(encoding="utf-8"))
    opponent = json.loads(Path(args.opponent_data).read_text(encoding="utf-8"))
    if not ranking.get("races"):
        raise SystemExit("工程②の対象出走馬・過去走データがありません。")
    result = build(ranking, opponent)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "system": result["system"],
        "target_races": len(result["races"]),
        "horses": sum(len(x["horses"]) for x in result["races"]),
        "past_runs": result["past_run_count"],
        "insufficient_evidence": result["insufficient_evidence_count"],
        "numeric_scores": False,
        "output": args.output,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
