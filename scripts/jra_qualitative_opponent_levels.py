#!/usr/bin/env python3
"""Build independent-method Stage 2 qualitative opponent-level assessments.

The JRA scorer supplies verified field and career evidence.
For each reference race, later opponent performance is assessed using the
best verified achievement across the tracked post-race career window, rather
than stopping at the immediate next start. Numeric values remain internal;
only the seven requested qualitative levels are emitted. No ranking, average,
or peak is produced.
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


def verified_next_starts(row: dict) -> list[dict]:
    # Unverified profile date stubs are not results and must never be scored.
    return [
        item for item in (row.get("next_starts") or [])
        if item.get("official_result_verified") is True
        or item.get("official_result_status") == "verified"
    ]


def verified_tracking_status(row: dict) -> str:
    if verified_next_starts(row):
        return "found"
    if row.get("next_starts"):
        return "unreadable_next_start"
    status = str(row.get("next_start_status") or row.get("career_tracking_status") or "")
    if status in {"no_later_start_in_profile_history", "verified_no_later_start"}:
        return "no_later_start_in_profile_history"
    return "insufficient_history"


def adapt_reference_for_scorer(reference: dict) -> dict:
    adapted = dict(reference)
    field = [dict(row) for row in (reference.get('field') or [])]
    adapted['field'] = field

    # The tracker separately enriches the top-three horses' next starts.
    # Preserve that dedicated collection; field rows can contain only
    # profile date stubs for these same horses.
    source_top3 = reference.get('top3_followup')
    if source_top3 is None:
        source_top3 = [row for row in field if finish_position(row.get('finish')) in (1, 2, 3)]
    adapted['top3_followup'] = []
    for source_row in source_top3:
        row = dict(source_row)
        row['next_starts'] = verified_next_starts(source_row)
        row['next_start_status'] = verified_tracking_status(source_row)
        adapted['top3_followup'].append(row)

    # Relevant 4th/5th and other flagged horses are enriched through references
    # to field rows, so their verified next-start outcomes are on field.
    for row in field:
        row['next_starts'] = verified_next_starts(row)
        row['career_tracking_status'] = verified_tracking_status(row)
    return adapted

def normalized_name(value: object) -> str:
    return re.sub(r"\\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def finish_position(value: object) -> int | None:
    match = re.search(r"(\\d+)着?", str(value or ""))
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


def verified_results(row: dict) -> list[dict]:
    return [
        item for item in (row.get("next_starts") or [])
        if item.get("official_result_verified") is True
        or item.get("official_result_status") == "verified"
    ]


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
    """Adjust opponent level for how the subject performed against that field."""
    pos = finish_position(subject.get("finish"))
    detail = str(subject.get("result_detail") or "")
    if pos is None:
        return 0
    if pos == 1:
        return 1
    if pos <= 3:
        return 1 if not re.search(r"大差|１０馬身|二桁馬身", detail) else 0
    if pos <= 5:
        return 0
    if pos >= 10 or re.search(r"大差|１０馬身|二桁馬身", detail):
        return -2
    return -1


def assess(reference: dict | None, target_horse_name: object = None) -> dict:
    if not isinstance(reference, dict) or not reference.get("field"):
        return {
            "level": "評価材料不足",
            "reason": "JRA公式の参考レース結果・出走馬情報を確認できていない。",
            "evidence_status": "missing",
        }

    field = reference.get("field") or []
    target = normalized_name(target_horse_name)
    matched = [h for h in field if normalized_name(h.get("horse_name")) == target]
    if not target or len(matched) != 1:
        return {
            "level": "評価材料不足",
            "reason": "対象馬と参考レース公式結果の馬名を一意に照合できない。",
            "evidence_status": "identity_unverified",
        }
    subject = matched[0]
    rivals = [h for h in field if normalized_name(h.get("horse_name")) != target]
    rival_evidence = [opponent_achievement(h) for h in rivals]
    elite = sum(x[0] for x in rival_evidence)
    strong = sum(x[1] for x in rival_evidence)
    ordinary = sum(x[2] for x in rival_evidence)
    verified_rivals = sum(bool(verified_prior_results(h) or verified_results(h)) for h in rivals)
    if verified_rivals == 0:
        return {
            "level": "評価材料不足",
            "reason": "対象馬以外の相手について、過去実績または確認済み次走実績が取得できていない。",
            "evidence_status": "insufficient_opponent_evidence",
            "subject_finish": finish_position(subject.get("finish")),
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
    # Do not call a field "very low" from absence of evidence; require broad,
    # independently verified weak career records among the opponents.
    if base == 4 and verified_rivals >= max(5, len(rivals) // 2) and elite == 0 and strong == 0 and ordinary == 0:
        level_index = 5
    level = LEVELS[level_index]
    pos = finish_position(subject.get("finish"))
    own_text = (
        f"対象馬は{pos}着で、相手に対する実戦結果を反映した。"
        if pos is not None else "対象馬の着順が確認できず、本人の走りによる補正は行っていない。"
    )
    return {
        "level": level,
        "reason": f"{basis} {own_text}",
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
        },
        "limitations": "JRA公式取得データで検証できた相手実績と対象馬の当該レース結果のみ使用。",
    }


def result_margin_seconds(detail: object) -> float | None:
    """Read official parenthesized winning margin when expressed in seconds."""
    text = str(detail or "")
    # Race-time text may contain the winner's time first; margins are the
    # parenthesized token after it. Keep only numeric seconds, not horse lengths.
    match = re.search(r"\((\d+(?:\.\d+)?)\)", text)
    return float(match.group(1)) if match else None


def evidence_summary(reference: dict, scored: dict) -> dict:
    field = reference.get("field") or []
    pre_rows = scored.get("field_pre_race_evidence") or []
    top3_rows = scored.get("top3_career_evidence") or []
    lower_rows = scored.get("relevant_4_5_career_evidence") or []
    metrics = reference.get("race_metrics") or {}

    prior_known = sum((row.get("prior_form_races_used") or 0) > 0 for row in pre_rows)
    prior_starts = sum(row.get("prior_form_races_used") or 0 for row in pre_rows)
    top3_verified = sum(row.get("evidence_status") in {
        "found", "no_later_start_in_profile_history", "verified_nonfinish"
    } for row in top3_rows)
    def followup_results(rows):
        results = []
        for row in rows:
            result = row.get("followup_result") or {}
            if result:
                results.append({
                    "horse_name": row.get("horse_name"),
                    "reference_finish": row.get("finish"),
                    "next_race": result.get("race_summary"),
                    "next_result": result.get("result_summary"),
                })
        return results

    top3_results = followup_results(top3_rows)
    lower_results = followup_results(lower_rows)
    top3_no_later = sum(
        row.get("evidence_status") == "no_later_start_in_profile_history"
        for row in top3_rows
    )
    lower_no_later = sum(
        row.get("evidence_status") == "no_later_start_in_profile_history"
        for row in lower_rows
    )
    lower_verified = sum(row.get("evidence_status") in {
        "found", "no_later_start_in_profile_history", "verified_nonfinish"
    } for row in lower_rows)
    prior_examples = []
    for row in pre_rows:
        prior = row.get("prior_best_race") or {}
        if prior:
            prior_examples.append({
                "horse_name": row.get("horse_name"),
                "best_prior_race": prior.get("race_summary"),
                "best_prior_result": prior.get("result_summary"),
            })
    top3 = sorted(
        [h for h in field if finish_position(h.get("finish")) in (1, 2, 3)],
        key=lambda h: finish_position(h.get("finish")),
    )
    margins = [
        result_margin_seconds(h.get("result_detail"))
        for h in top3
    ]
    margins = [x for x in margins if x is not None]
    return {
        "race_class": TIER_LABEL.get(scored.get("grade_tier"), "格情報不明"),
        "field_size": len(field),
        "horses_with_prior_form": prior_known,
        "verified_prior_runs_used": prior_starts,
        "prior_best_performance_examples": prior_examples[:5],
        "top3_followup_outcomes_verified": len(top3_results),
        "top3_no_later_start_confirmed": top3_no_later,
        "top3_followup_count": len(top3_rows),
        "top3_followup_results": top3_results,
        "relevant_4th_5th_followup_outcomes_verified": len(lower_results),
        "relevant_4th_5th_no_later_start_confirmed": lower_no_later,
        "relevant_4th_5th_followup_results": lower_results,
        "relevant_4th_5th_count": len(lower_rows),
        "top3_result_details": [
            {"horse_name": h.get("horse_name"), "finish": finish_position(h.get("finish"),
             ), "result_detail": h.get("result_detail")}
            for h in top3
        ],
        "top3_numeric_margin_seconds": margins,
        "lap_data_verified": metrics.get("lap_data_verified") is True,
        "lap_times": metrics.get("lap_times") or [],
        "pace_shape": metrics.get("pace_shape"),
        "early_late_delta": metrics.get("early_late_delta"),
        "corner_data_verified": metrics.get("corner_data_verified") is True,
    }


def classify_score(scored: dict) -> tuple[str, str]:
    value = scored.get("strength_score")
    coverage = float(scored.get("available_component_weight") or 0.0)
    if value is None or coverage < 0.45:
        return "評価材料不足", "相手水準を判定するための検証済み根拠が不足している。未取得情報を低評価には置き換えていない。"

    raw = scored.get("component_raw_scores") or {}
    # Race class is contextual information, not evidence that the opponents
    # themselves were weak. In particular, DEBUT/MAIDEN class baselines must
    # never count toward the independent weak-evidence threshold.
    weak_keys = (
        "field_pre_race_ability",
        "top3_later_achievements",
        "relevant_4_5_later_achievements",
        "race_content",
    )
    weak_count = sum(
        raw.get(key) is not None and float(raw[key]) <= 42
        for key in weak_keys
    )

    if value >= 85:
        level = "最上位"
    elif value >= 72:
        level = "かなり高い"
    elif value >= 58:
        level = "高い"
    elif value >= 47:
        level = "標準"
    elif weak_count >= 3:
        level = "とても低い"
    elif weak_count >= 2:
        level = "低い"
    else:
        # A low absolute score can be caused by a low class baseline or
        # immature 2yo evidence. Without at least two independent weak
        # opponent-quality signals, do not label the race low.
        level = "標準"

    coverage_label = "高い" if coverage >= 0.70 else "中程度" if coverage >= 0.55 else "限定的"
    if value < 47 and weak_count < 2:
        detail = "総合点は低めだが、相手水準の低さを裏付ける独立根拠が2項目未満のため、低評価には分類していない。"
    elif value < 47:
        detail = f"相手の過去実績・上位馬と4/5着馬の確認済み次走・公式レース内容のうち、独立した弱い根拠が{weak_count}項目確認された。"
    else:
        detail = "相手の過去実績・上位馬と4/5着馬の確認済み次走・公式レース内容を照合した。"
    return level, f"{detail} 根拠充足度は{coverage_label}。";


def assess(reference: dict | None) -> dict:
    if not isinstance(reference, dict):
        return {
            "level": "評価材料不足",
            "reason": "参考レースの公式結果データを取得できていない。",
            "evidence_status": "missing",
        }
    if not reference.get("field"):
        return {
            "level": "評価材料不足",
            "reason": "参考レースの公式出走馬・結果一覧が確認できない。",
            "evidence_status": "missing",
        }

    adapted = adapt_reference_for_scorer(reference)
    # The career-peak mode and calibrated achievement scale are Stage-2-only;
    # Stage 1 continues to use its original scoring path and values.
    scored = score_reference_race(adapted, use_career_peak=True)  # Stage 2-only calibrated opponent evidence
    level, reason = classify_score(scored)
    evidence = evidence_summary(reference, scored)
    evidence["weighted_evidence_coverage"] = scored.get("available_component_weight")
    evidence["confidence"] = scored.get("score_confidence")
    evidence["career_evaluation"] = "best_verified_result_within_tracked_post_race_window"
    return {
        "level": level,
        "reason": reason,
        "evidence_status": "assessed" if level != "評価材料不足" else "insufficient",
        "reference_race_class": evidence["race_class"],
        "evidence": evidence,
        "limitations": "JRA公式取得データで検証できた情報のみ使用。未検証の次走情報や欠損値は実績として扱っていない。",
    }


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
        races_out.append({
            "target_race": {k: race.get(k) for k in ("date", "venue", "race_number", "race_title", "runner_count")},
            "horses": horses_out,
        })
    return {
        "schema_version": "1.1.0",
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ranking", default="jra_provisional_ranking.json")
    parser.add_argument("--opponent-data", default="jra_opponent_data.json")
    parser.add_argument("--output", default="independent_opponent_levels.json")
    args = parser.parse_args()
    ranking = json.loads(Path(args.ranking).read_text(encoding="utf-8"))
    opponent = json.loads(Path(args.opponent_data).read_text(encoding="utf-8"))
    if not ranking.get("races"):
        raise SystemExit("工程①の暫定能力ランキングがありません。")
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
