#!/usr/bin/env python3
"""新オークスAI runner: consumes the completed stage-1 ranking and runs stages 2-12.

Free/local execution only. Stage 1 is treated as immutable input; this module never
rebuilds or rescales its ability scores. Missing evidence stays missing.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import jra_classic_prediction as classic


STAGE_NAMES = {
    2: "展開・ペース判断",
    3: "馬場・コース・距離・枠順適性",
    4: "参考レースによる能力評価の再確認・修正",
    5: "勝率・3着以内率算出",
    6: "期待値ランキング",
    7: "単勝評価",
    8: "過去対戦レベルランキング",
    9: "調教ランキング",
    10: "能力と今回条件の総合評価",
    11: "役割選定",
    12: "最終予想",
}


def load_json(path: str) -> dict[str, Any]:
    if not path:
        return {}
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def _horse_no(h: dict[str, Any]) -> str:
    return str(h.get("horse_number") or h.get("馬番") or "")


def _stage(old_status: dict[str, Any], number: int, name: str, **extra: Any) -> dict[str, Any]:
    old = dict(old_status)
    old.update({"stage": number, "name": name})
    old.update(extra)
    return old


def build_new_oakes_race(race: dict[str, Any], args_data: dict[str, Any]) -> dict[str, Any]:
    # build_race is reused only for downstream condition/probability/evidence work.
    # Its incoming stage-1 horse scores are not re-created by this module.
    result = classic.build_race(
        race, 0, args_data["market"], args_data["workouts"],
        args_data["workout_videos"], args_data["bias"],
        args_data["track_conditions"], args_data["calibration"],
        args_data["source_date"],
    )
    if not result:
        raise ValueError("stage-1 ranking contains no runners")

    old = {x["stage"]: x for x in result.get("stage_status", [])}
    # Stage 1 is deliberately outside this system. Existing ability values are
    # retained as received, with a traceable source marker.
    source_rows = race.get("ranking", [])
    if len(source_rows) != len(result["ranking"]):
        raise ValueError("stage-1 runner count changed during downstream processing")
    source_by_no = {_horse_no(h): h for h in source_rows}
    for h in result["ranking"]:
        src = source_by_no.get(_horse_no(h))
        if src is None:
            raise ValueError("downstream runner does not match stage-1 input")
        for key in ("final_score", "classic_rank", "past_run_peak", "past_run_average",
                    "past_run_scores", "opponent_level_average", "opponent_level_peak"):
            if key in src:
                h[key] = src[key]

    # Stage 2-4 use the already supplied pace, condition and reference-race evidence.
    pace = race.get("pace_forecast") or {}
    stage2 = _stage(old.get(3, {}), 2, STAGE_NAMES[2],
                    evidence=pace, status="complete" if pace.get("scenario") and pace.get("scenario") != "材料不足"
                    else ("not_applicable_newcomers" if classic.newcomer_only(result["ranking"]) else "partial"))
    stage3 = _stage(old.get(4, {}), 3, STAGE_NAMES[3])
    stage4 = _stage(old.get(6, {}), 4, STAGE_NAMES[4],
                    reference_race_recheck="reused_from_stage_1_reference_data",
                    score_revision="only_if_supported_by_reference_evidence")

    # The probability model uses stage-1 ability values plus the downstream race context.
    stage5 = _stage(old.get(10, {}), 5, STAGE_NAMES[5])
    for h in result["ranking"]:
        odds = h.get("win_odds")
        pwin = h.get("win_probability")
        h["win_expected_value"] = round(pwin * odds, 3) if pwin is not None and odds else None
        h["win_bet_assessment"] = (
            "可能" if pwin is not None and odds and pwin * odds >= 1.0 and pwin >= 0.08
            else "不可" if pwin is not None and odds else "判定材料不足"
        )
    ev_order = sorted(result["ranking"], key=lambda h: h.get("win_expected_value") or -1, reverse=True)
    stage6 = {
        "stage": 6, "name": STAGE_NAMES[6],
        "status": "complete" if any(h.get("win_expected_value") is not None for h in result["ranking"]) else "partial",
        "ranking": [{"horse_number": _horse_no(h), "horse_name": h.get("horse_name"),
                     "expected_value": h.get("win_expected_value")} for h in ev_order],
    }
    stage7 = {
        "stage": 7, "name": STAGE_NAMES[7],
        "status": "complete" if all(h.get("win_bet_assessment") != "判定材料不足" for h in result["ranking"]) else "partial",
        "assessments": [{"horse_number": _horse_no(h), "assessment": h.get("win_bet_assessment")} for h in result["ranking"]],
    }

    # Stages 8 and 9 are independent displays of existing evidence, never added again.
    opponent_order = sorted(result["ranking"], key=lambda h: h.get("opponent_level_average") or -1, reverse=True)
    stage8 = {
        "stage": 8, "name": STAGE_NAMES[8],
        "status": old.get(8, {}).get("status", "partial"),
        "ranking": [{"horse_number": _horse_no(h), "horse_name": h.get("horse_name"),
                     "opponent_level_average": h.get("opponent_level_average"),
                     "opponent_level_peak": h.get("opponent_level_peak")} for h in opponent_order],
        "score_added_again": False,
    }
    workout_order = sorted(
        [h for h in result["ranking"] if h.get("workout_score") is not None],
        key=lambda h: h["workout_score"], reverse=True,
    )
    stage9 = {
        "stage": 9, "name": STAGE_NAMES[9],
        "status": old.get(2, {}).get("status", "partial"),
        "ranking": [{"rank": i + 1, "horse_number": _horse_no(h),
                     "horse_name": h.get("horse_name"), "workout_score": h.get("workout_score"),
                     "workout_evidence": h.get("workout_evidence")} for i, h in enumerate(workout_order)],
        "score_added_to_ability_again": False,
    }

    # Deterministic, fully local decision engine. It is explicit that this is
    # a rule-based automatic assessment, not a paid/remote LLM call.
    local = classic.build_local_decision(result)
    integrated_order = sorted(
        result["ranking"],
        key=lambda h: (h.get("final_score") if h.get("final_score") is not None else -1,
                       h.get("top3_probability") or 0), reverse=True,
    )
    top = integrated_order[0]
    stage10 = {
        "stage": 10, "name": STAGE_NAMES[10], "status": "complete",
        "assessment": (
            f"能力順位を土台に、展開={result.get('race_shape') or '材料不足'}、"
            f"当日バイアス={result.get('coverage', {}).get('day_bias')}、"
            "距離・コース・枠・対戦水準・調教・勝率/複勝率・オッズを統合。"
            f"現時点の総合先頭候補は{top.get('horse_name')}。"
            "未取得情報は加点・減点せず、自信度に反映する。"
        ),
        "integrated_leader": {"horse_number": _horse_no(top), "horse_name": top.get("horse_name")},
        "limitations": ["判断は明示されたローカルルールによる自動評価。入力されていない映像所見等は推測しない。"],
    }
    decision = local
    role = decision["stage12"]
    final = decision["stage13"]
    order = [str(x) for x in final["purchase_order"]]
    marks = {str(k): v for k, v in final["marks"].items()}
    role_map = {
        "axis": set(map(str, role.get("axis", []))),
        "expected_value_s": {str(role["expected_value_s"])} if role.get("expected_value_s") else set(),
        "hole_s": {str(role["hole_s"])} if role.get("hole_s") else set(),
        "one_change_longshot": {str(role["one_change_longshot"])} if role.get("one_change_longshot") else set(),
        "pico": set(map(str, role.get("pico", []))),
        "secondary": set(map(str, role.get("secondary", []))),
    }
    by_no = {_horse_no(h): h for h in result["ranking"]}
    for h in result["ranking"]:
        n = _horse_no(h)
        h["roles"] = {k: n in v for k, v in role_map.items()}
        h["final_mark"] = marks.get(n, "")
    cutoff = int(final.get("buy_cutoff_after", min(5, len(order))))
    purchase_rows = [
        {"priority": i + 1, "horse_number": n, "horse_name": by_no[n].get("horse_name"),
         "mark": marks.get(n, ""), "purchase": i < cutoff,
         "roles": by_no[n].get("roles", {})}
        for i, n in enumerate(order)
    ]
    stage11 = {
        "stage": 11, "name": STAGE_NAMES[11], "status": "complete",
        "decision_source": "automatic_local_rules",
        "roles": role,
        "reasons": {
            "axis": "能力を軸に今回条件・勝ち切り可能性を優先。単なる複勝率順ではない。",
            "secondary": "能力順位の上から機械的に選ばず、ピーク・平均・対戦水準・展開適性を確認。",
            "unfilled_roles": "基準を満たさない役割は該当なし。無理に選定しない。",
        },
    }
    stage12 = {
        "stage": 12, "name": STAGE_NAMES[12], "status": "complete",
        "decision_source": "automatic_local_rules",
        "purchase_order": purchase_rows,
        "buy_cutoff_after": cutoff,
        "buy_line": [by_no[n].get("horse_name") for n in order[:cutoff]],
        "conclusion": final.get("conclusion", ""),
        "all_runners_included": len(order) == len(by_no) and set(order) == set(by_no),
    }
    result["stage_status"] = [stage2, stage3, stage4, stage5, stage6, stage7, stage8, stage9, stage10, stage11, stage12]
    result["stage_count"] = 12
    result["stage1"] = {"status": "complete_external_input", "source": "completed_provisional_ranking",
                       "recalculated": False, "runner_count": len(source_rows)}
    result["stage10"] = stage10
    result["stage11"] = stage11
    result["stage12"] = stage12
    result["purchase_order"] = purchase_rows
    result["buy_line"] = stage12["buy_line"]
    result["final_marks"] = [
        {"horse_number": n, "horse_name": by_no[n].get("horse_name"),
         "mark": marks.get(n, ""), "roles": by_no[n].get("roles", {})}
        for n in order
    ]
    result["roles"] = role
    result["assistant_judgment_status"] = "not_used_local_automatic"
    result["decision_engine"] = "automatic_local_rules_free"
    result["evidence_complete"] = all(x.get("status") in ("complete", "not_applicable_newcomers") for x in result["stage_status"])
    result["complete"] = result["evidence_complete"]
    result["execution_complete"] = all(x.get("status") in ("complete", "not_applicable_newcomers", "partial") for x in result["stage_status"])
    result["conclusion"] = {
        "axis": [by_no[n].get("horse_name") for n in role.get("axis", [])],
        "expected_value_s": by_no[str(role["expected_value_s"])].get("horse_name") if role.get("expected_value_s") else None,
        "win_bet_status": "可能" if any(h.get("win_bet_assessment") == "可能" for h in result["ranking"]) else "不可",
        "hole_s": by_no[str(role["hole_s"])].get("horse_name") if role.get("hole_s") else None,
        "one_change_longshot": by_no[str(role["one_change_longshot"])].get("horse_name") if role.get("one_change_longshot") else None,
        "summary": stage12["conclusion"],
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="新オークスAI: completed stage 1 input -> automatic stages 2-12")
    parser.add_argument("--ranking", default="jra_provisional_ranking.json")
    parser.add_argument("--market", default="")
    parser.add_argument("--workouts", default="")
    parser.add_argument("--workout-videos", default="")
    parser.add_argument("--track-bias", default="")
    parser.add_argument("--track-conditions", default="")
    parser.add_argument("--calibration", default="")
    parser.add_argument("--output", default="new_oakes_ai.json")
    args = parser.parse_args()
    ranking = load_json(args.ranking)
    if not ranking.get("races"):
        raise ValueError("completed stage-1 ranking input must contain races")
    data = {
        "market": load_json(args.market), "workouts": load_json(args.workouts),
        "workout_videos": load_json(args.workout_videos), "bias": load_json(args.track_bias),
        "track_conditions": load_json(args.track_conditions), "calibration": load_json(args.calibration),
        "source_date": ranking.get("target_date_cutoff"),
    }
    races = [build_new_oakes_race(r, data) for r in ranking["races"]]
    output = {
        "schema_version": "2.0.0", "framework": "新オークスAI",
        "stage1_policy": "既存の完成済み暫定能力ランキングを入力として使用。再計算・変更しない。",
        "stage_count": 12, "newly_executed_stages": list(range(2, 13)),
        "decision_engine": "automatic_local_rules_free",
        "paid_api_used": False, "openai_api_used": False,
        "race_count": len(races),
        "status": "complete" if races and all(r["complete"] for r in races) else "PARTIAL_EVIDENCE",
        "execution_status": "complete" if races and all(r["execution_complete"] for r in races) else "partial_execution",
        "races": races,
    }
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": output["status"], "execution_status": output["execution_status"],
                      "race_count": len(races), "output": args.output}, ensure_ascii=False))


if __name__ == "__main__":
    main()
