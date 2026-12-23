#!/usr/bin/env python3
"""Export evidence and an editable decision template for ChatGPT's stages 10-12."""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def pipeline_timing_from_environment() -> dict[str, Any]:
    started_ns = int(os.environ.get("JRA_PIPELINE_START_NS", "0") or 0)
    started_at = (
        datetime.fromtimestamp(started_ns / 1_000_000_000, tz=timezone.utc).isoformat()
        if started_ns > 0 else None
    )
    return {
        "started_at_utc": started_at,
        "machine_handoff_created_at_utc": datetime.now(timezone.utc).isoformat(),
        "assistant_judgment_completed_at_utc": None,
        "timing_source": os.environ.get(
            "JRA_PIPELINE_START_SOURCE",
            "github_actions_job_start_and_chatgpt_completion",
        ),
    }


def build_decision_template(race: dict[str, Any], pipeline_timing: dict[str, Any]) -> dict[str, Any]:
    """Create a structurally complete, deliberately unfilled ChatGPT decision skeleton."""
    ranking = race.get("ranking") or []
    runners = sorted(
        ranking,
        key=lambda row: (
            row.get("stage1_rank") if isinstance(row.get("stage1_rank"), int) else 10**9,
            str(row.get("horse_number") or ""),
        ),
    )
    numbers = [str(row.get("horse_number")) for row in runners if row.get("horse_number") is not None]
    return {
        "pipeline_timing": {
            "started_at_utc": pipeline_timing.get("started_at_utc"),
            "machine_handoff_created_at_utc": pipeline_timing.get("machine_handoff_created_at_utc"),
            "assistant_judgment_completed_at_utc": None,
        },
        "race_key": "|".join(str(race.get(k) or "") for k in ("date", "venue", "race_number")),
        "stage10": {
            "integrated_ranking": [
                {"horse_number": no, "rank": None, "score": None, "reason": ""}
                for no in numbers
            ]
        },
        "stage11": {
            "integrated_assessment": "",
            "race_confidence_grade": "保留",
            "race_shape": "",
            "axis": [],
            "expected_value_s": None,
            "win_bet": None,
            "hole_s": None,
            "one_change_longshot": None,
            "pico": [],
            "secondary": [],
            "selection_reasons": {
                "axis": "", "expected_value_s": "", "win_bet": "",
                "hole_s": "", "one_change_longshot": "", "pico": "", "secondary": "",
            },
        },
        "stage12": {
            "purchase_order": numbers,
            "buy_cutoff_after": 0,
            "marks": {no: "" for no in numbers},
            "conclusion": "",
            "buy_line": [],
            "all_runners_included": True,
        },
    }


def validate_system_stage1(race: dict[str, Any]) -> dict[str, Any]:
    """Fail closed unless the machine-generated stage-1 field ranking is complete."""
    rows = race.get("ranking") or []
    expected = race.get("runner_count")
    expected = int(expected) if expected is not None else len(rows)
    if not rows or len(rows) != expected:
        raise ValueError(
            f"①機械ランキングの全頭数が一致しません: expected={expected}, actual={len(rows)}"
        )
    numbers = [str(row.get("horse_number") or "") for row in rows]
    ranks = [row.get("stage1_rank") for row in rows]
    if any(not value for value in numbers) or len(set(numbers)) != len(numbers):
        raise ValueError("①機械ランキングの馬番が欠落または重複しています")
    if any(not isinstance(rank, int) for rank in ranks) or sorted(ranks) != list(range(1, expected + 1)):
        raise ValueError("①機械ランキングの順位が全頭分そろっていません")
    unscored = sum(
        row.get("stage1_score") is None
        and row.get("past_run_score") is None
        and row.get("provisional_score") is None
        for row in rows
    )
    return {
        "system_generated": True,
        "source_file": "jra_provisional_ranking.json",
        "field_ranked_count": len(rows),
        "unscored_count": unscored,
        "recalculated": False,
    }


def build_packet(prediction: dict[str, Any]) -> dict[str, Any]:
    pipeline_timing = pipeline_timing_from_environment()
    races = []
    for race in prediction.get("races", []):
        stage1_integrity = validate_system_stage1(race)
        stages = race.get("stage_status", [])
        stages_2_9 = [stage for stage in stages if 2 <= int(stage.get("stage", 0)) <= 9]
        races.append({
            "race": {
                "race_key": "|".join(str(race.get(k) or "") for k in ("date", "venue", "race_number")),
                "date": race.get("date"),
                "venue": race.get("venue"),
                "race_number": race.get("race_number"),
                "race_title": race.get("race_title"),
                "conditions": race.get("conditions", {}),
                "race_shape": race.get("race_shape"),
                "race_confidence_grade": race.get("race_confidence_grade"),
            },
            "stage1_immutable": {
                **stage1_integrity,
                "ability_ranking": race.get("ability_ranking", []),
                # The final prediction object also carries separate Stage 9
                # workout evidence on runner rows. Never leak those fields into
                # the immutable Stage 1 payload.
                "ranking_rows": [
                    {key: value for key, value in row.items()
                     if not key.startswith("workout_")}
                    for row in race.get("ranking", [])
                ],
            },
            "stages_2_to_9": stages_2_9,
            "machine_context_stage10": race.get("stage10", {}),
            "machine_candidate_audit_stage11": (race.get("roles") or {}).get("candidate_audit", {}),
            "machine_draft_roles_stage11": race.get("roles", {}),
            "machine_draft_stage12": race.get("stage12", {}),
            "decision_template": build_decision_template(race, pipeline_timing),
            "assistant_decision_request": {
                "required_stages": [10, 11, 12],
                "required_pre_marks_header": ["レース自信度", "紐頭数"],
                "required_visible_output_sections": [
                    "1. レース自信度",
                    "2. ペース",
                    "3. 軸",
                    "4. 期待値S",
                    "5. 単勝評価（勝率・3着以内率と⑥期待値ランキングの全頭比較を併記）",
                    "6. 能力ランキング（①の不変ランキングと⑧過去対戦レベルランキングを併記）",
                    "7. 調教ランキング（⑨を独立表示。①の能力点に調教点を混ぜない）",
                    "8. ピコ型",
                    "9. 穴S",
                    "10. 最終印（実際の購入順。全頭・馬番馬名・購入境界線）",
                    "11. 結論",
                    "12. 買いライン",
                    "13. 最終チェック（①〜⑫の実行状況・不足根拠を明示）",
                ],
                "instructions": [
                    "ユーザー向け最終回答は判断JSONだけで終わらせず、required_visible_output_sectionsの13項目を指定順にすべて表示する。項目を省略したり、未表示の工程を完了扱いにしてはならない。",
                    "⑤の勝率・3着以内率と⑥の期待値ランキングは全頭比較で表示する。オッズ欠損馬は期待値順位を捏造せず未算出と明記する。",
                    "⑧の過去対戦レベルランキングは全頭分を独立表示し、①への二重加算をしない。",
                    "⑨の調教ランキングは全頭分を独立表示し、調教点を①の能力点へ混ぜない。調教根拠の信頼度・不足も表示する。",
                    "⑩の総合評価は①の能力順位を単純転記せず、全頭の今回条件適性を比較した別順位として表示する。",
                    "⑪の紐選定では最高点、平均点・安定感、過去対戦レベルの3つの候補漏れ監査を実行し、確認対象と採否理由を記載する。能力順位順の機械選定は禁止。",
                    "⑫の最終印見出しは『12 最終印（実際の購入順）』。全出走馬を実際の購入優先順に並べ、購入対象外はその後ろに⑩の総合評価順位順で全頭掲載する。全頭を一度ずつ記載し、購入馬と非購入馬の境界に横線を一本だけ置く。馬の各行には横線を入れない。購入馬だけ馬名全体に下線を付ける。買いラインは購入馬と完全一致させる。馬名右側の役割表記は軸・期待値S・穴S・一変大穴・ピコのみ。役割のない馬は馬名だけ。全ランキングに馬番・馬名を併記する。最終印の直前にレース自信度と紐頭数を表示する。",
                    "Stage 1 is the complete system-generated field ranking from jra_provisional_ranking.json; copy its exact rank and score fields unchanged. Never create, infer, re-score, sort, or fill in stage-1 ranks yourself. Unscored runners retain null scores and the system-assigned bottom positions.",
                    "Stage 1 scores and ranks are immutable; never edit or recalculate them.",
                    "Reassess the full field using stages 1-9, not just the machine's draft ranking.",
                    "Machine role and purchase-order drafts are candidate aids only; independently re-evaluate every runner and do not copy the draft mechanically.",
                    "Stage 10: integrate ability, pace, track/course/distance/draw, opponent level, workout, win and top-3 probabilities.",
                    "Stage 11: select axis, expected-value S, hole S, one-change longshot, pico and secondary horses using existing criteria; no forced selections; overlapping roles are allowed.",
                    "Before selecting secondary horses, explicitly audit peak score, average/stability, and opponent level for omitted candidates. Do not select secondary horses by ability rank alone.",
                    "Role limits: axis 2-4; expected-value S at most 1; hole S at most 1; one-change longshot at most 1; pico at most 5; secondary at most 6. Roles may overlap. If criteria are not met, return no selection for that role.",
                    "Existing validation gates (do not relax): expected-value S requires calibrated probabilities, expected_value >= 1.05, and win_probability > market_implied_probability; win-bet possible requires calibrated probabilities, win_probability >= 0.08 and expected_value >= 1.0; hole S requires calibrated probabilities, win_odds >= 8, top3_probability >= 0.18 and opponent_level_average >= 70; one-change longshot requires trend >= 8, workout_score >= 90, workout_confidence >= 0.7 and win_odds >= 10; pico requires lower-half integrated rank, past_run_peak >= field mean + 4 and opponent_level_peak >= 65; each secondary horse must meet at least 2 of the 6 existing evidence signals (peak, average, opponent level, top3 probability, condition fit, pace fit).",
                    "Stage 12: return every runner exactly once. Put purchased runners first in actual purchase-priority order; after them list every non-purchased runner in Stage10 integrated_ranking order. The first buy_cutoff_after horses are exactly the purchased set. Place exactly one visual divider after them. buy_line must exactly equal that purchased prefix. Set the buy cutoff to a maximum of 6 horses (buy cutoff of at most 6).",
                    "Use only these role tags on horse names: 軸, 期待値S, 穴S, 一変大穴, ピコ. Secondary is not a displayed role tag.",
                    "Do not invent missing evidence. Mark the relevant stage partial when evidence is insufficient.",
                    "Return pipeline_timing with started_at_utc and machine_handoff_created_at_utc copied exactly from the packet. After completing stages 10-12, obtain the actual current UTC time immediately before returning the decision and set assistant_judgment_completed_at_utc to that timestamp; do not estimate or invent a timestamp.",
                    "Fill decision_template as the response JSON. Replace every null, blank string, empty list, and provisional ordering with your actual judgment; preserve race_key and the two copied timing values exactly.",
                ],
                "response_schema": {
                    "pipeline_timing": {
                        "started_at_utc": "copy exact packet value or null",
                        "machine_handoff_created_at_utc": "copy exact packet value",
                        "assistant_judgment_completed_at_utc": "actual current UTC ISO-8601 timestamp",
                    },
                    "race_key": "date|venue|race_number (must exactly match the packet race)",
                    "stage10": {
                        "integrated_ranking": [
                            {"horse_number": "string", "rank": 1, "score": 0.0, "reason": "string"}
                        ]
                    },
                    "stage11": {
                        "integrated_assessment": "全頭比較の総合判断",
                        "race_confidence_grade": "A|B|C|保留",
                        "race_shape": "ペース・レース形状",
                        "axis": ["horse_number"],
                        "expected_value_s": None,
                        "win_bet": None,
                        "hole_s": None,
                        "one_change_longshot": None,
                        "pico": [],
                        "secondary": [],
                        "selection_reasons": {
                            "axis": "string",
                            "expected_value_s": "string or 該当なしの理由",
                            "win_bet": "string or 該当なしの理由",
                            "hole_s": "string or 該当なしの理由",
                            "one_change_longshot": "string or 該当なしの理由",
                            "pico": "string or 該当なしの理由",
                            "secondary": "string",
                        },
                    },
                    "stage12": {
                        "purchase_order": ["horse_number; purchased horses first in actual purchase-priority order, then non-purchased horses in Stage10 integrated_ranking order; every runner exactly once"],
                        "buy_cutoff_after": 5,
                        "marks": {"horse_number": "◎|○|▲|△|☆|消|"},
                        "role_tags": {"horse_number": ["軸|期待値S|穴S|一変大穴|ピコ; only these tags; omit empty entries"]},
                        "conclusion": "string",
                        "buy_line": ["horse_number; must equal purchase_order[:buy_cutoff_after]"],
                        "all_runners_included": True,
                    },
                },
                "status": "pending_chatgpt_judgment",
            },
        })
    # Execution and evidence completion are deliberately separate. A stage
    # is complete only when every race explicitly reports status="complete".
    stage_status_by_race = {}
    for race in prediction.get("races", []):
        key = "|".join(str(race.get(k) or "") for k in ("date", "venue", "race_number"))
        status_map = {
            int(item.get("stage")): str(item.get("status") or "missing")
            for item in (race.get("stage_status") or [])
            if item.get("stage") is not None and 2 <= int(item.get("stage")) <= 9
        }
        stage_status_by_race[key] = {
            str(stage): status_map.get(stage, "missing") for stage in range(2, 10)
        }
    all_stage_statuses = list(stage_status_by_race.values())
    completed_stages = [
        stage for stage in range(2, 10)
        if all(statuses.get(str(stage)) == "complete" for statuses in all_stage_statuses)
    ] if all_stage_statuses else []
    partial_or_missing_stages = [
        stage for stage in range(2, 10) if stage not in completed_stages
    ]
    return {
        "schema_version": "1.0.0",
        "framework": "新オークスAI",
        "paid_api_used": False,
        "pipeline_timing": pipeline_timing,
        "stage1_policy": "immutable_input_only",
        "machine_attempted_stages": list(range(2, 10)),
        "machine_completed_stages": completed_stages,
        "machine_partial_or_missing_stages": partial_or_missing_stages,
        "machine_stage_status_by_race": stage_status_by_race,
        "chatgpt_judgment_stages": [10, 11, 12],
        "race_count": len(races),
        "races": races,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prediction", default="jra_classic_prediction_final.json")
    parser.add_argument("--output", default="new_oakes_ai_assistant_packet.json")
    args = parser.parse_args()
    prediction = json.loads(Path(args.prediction).read_text(encoding="utf-8"))
    packet = build_packet(prediction)
    Path(args.output).write_text(
        json.dumps(packet, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({
        "status": "handoff_packet_created",
        "race_count": packet["race_count"],
        "machine_completed_stages": packet["machine_completed_stages"],
        "chatgpt_judgment_stages": packet["chatgpt_judgment_stages"],
        "output": args.output,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
