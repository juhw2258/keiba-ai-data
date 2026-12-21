#!/usr/bin/env python3
"""Score JRA reference-race strength from top-three finishers' subsequent runs."""
from __future__ import annotations
import argparse, json, re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


def finish_position(value: str):
    match = re.search(r"(\d+)着", value or "")
    return int(match.group(1)) if match else None


def class_bonus(summary: str) -> float:
    text = summary or ""
    if re.search(r"G\s*I{1,3}|Ｇ\s*[ⅠⅡⅢ]", text, re.I):
        if re.search(r"G\s*I\b|Ｇ\s*Ⅰ", text, re.I): return 18.0
        if re.search(r"G\s*II\b|Ｇ\s*Ⅱ", text, re.I): return 13.0
        return 10.0
    if "オープン" in text or "リステッド" in text: return 9.0
    if "3勝クラス" in text: return 7.0
    if "2勝クラス" in text: return 5.0
    if "1勝クラス" in text: return 3.0
    return 0.0


def result_points(run: dict):
    summary = str(run.get("result_summary", ""))
    position = finish_position(summary)
    if position is None:
        return None, {"usable": False, "reason": "finish_position_missing", "summary": summary}
    base = {1: 88.0, 2: 76.0, 3: 68.0, 4: 60.0, 5: 54.0}.get(position, 45.0 if position <= 9 else 35.0)
    bonus = class_bonus(str(run.get("race_summary", "")))
    return min(100.0, base + bonus), {
        "usable": True, "finish": position, "base_points": base,
        "class_bonus": bonus, "race_summary": run.get("race_summary", ""),
        "result_summary": summary,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", default="jra_opponent_data.json")
    p.add_argument("--source", default="jra_week_data.json")
    p.add_argument("--output", default="jra_opponent_scored.json")
    args = p.parse_args()
    tracked_data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    source_data = json.loads(Path(args.source).read_text(encoding="utf-8"))
    tracked = tracked_data.get("reference_races", [])
    scored_races = []
    for race in tracked:
        details = []
        for horse in race.get("top3_followup", []):
            chosen = None
            evidence = None
            # Next start is primary; second subsequent start is fallback only.
            for index, run in enumerate(horse.get("next_starts", [])[:2]):
                points, detail = result_points(run)
                if points is not None:
                    chosen, evidence = points, {**detail, "lookahead": index + 1}
                    break
            details.append({
                "horse_name": horse.get("horse_name"),
                "finish_in_reference_race": horse.get("finish"),
                "next_start_points": chosen,
                "evidence": evidence or {"usable": False, "reason": horse.get("next_start_status", "no_followup")},
            })
        usable = [(x["next_start_points"], [1.25, 1.0, 0.9][i]) for i, x in enumerate(details) if x["next_start_points"] is not None]
        coverage = len(usable) / 3
        if usable:
            raw = sum(v*w for v,w in usable) / sum(w for _,w in usable)
            score = round(50.0 + (raw - 50.0) * (0.65 + 0.35*coverage), 1)
        else:
            score = 50.0
        scored_races.append({
            "race_url": race.get("race_url"), "race_summary": race.get("race_summary"),
            "race_date": race.get("race_date"),
            "target_appearances": race.get("appearances_in_target_field", []),
            "top3_followup_scores": details, "followup_coverage": round(coverage, 3),
            "strength_score": score,
            "strength_band": "最上位" if score >= 78 else "上位" if score >= 68 else "やや上位" if score >= 58 else "標準" if score >= 45 else "低め",
            "evidence_count": len(usable),
        })
    by_horse = defaultdict(list)
    for race in scored_races:
        for app in race["target_appearances"]:
            name = app.get("horse_name")
            if name:
                by_horse[(name, app.get("horse_number"))].append({
                    "race_summary": race["race_summary"], "race_url": race["race_url"],
                    "strength_score": race["strength_score"], "strength_band": race["strength_band"],
                    "followup_coverage": race["followup_coverage"],
                })
    horses = []
    for (name, number), rows in by_horse.items():
        scores = [x["strength_score"] for x in rows]
        horses.append({
            "horse_name": name, "horse_number": number, "reference_race_count": len(rows),
            "opponent_level_average": round(sum(scores)/len(scores), 1),
            "opponent_level_peak": round(max(scores), 1), "reference_races": rows,
        })
    horses.sort(key=lambda x: (x["opponent_level_average"], x["opponent_level_peak"]), reverse=True)
    target_url = source_data.get("race", {}).get("url", "")
    if not target_url and source_data.get("race", {}).get("runners"):
        target_url = source_data["race"]["runners"][0].get("recent_history", [{}])[0].get("race_url", "")
    date_matches = re.findall(r"(20\\d{6})", target_url)
    inferred_date = (
        datetime.strptime(date_matches[-1], "%Y%m%d").date().isoformat()
        if date_matches else None
    )
    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official website; top-three finishers' JRA follow-up records",
        "scoring_version": "0.1", "target_date": source_data.get("requested_date") or source_data.get("race", {}).get("race_date") or inferred_date,\n        "target_race_url": target_url or None,
        "target_runner_entries": source_data.get("runner_entries") or len(source_data.get("race", {}).get("runners", [])),
        "unique_reference_races": len(tracked),
        "reference_races_with_followup_evidence": sum(bool(x["evidence_count"]) for x in scored_races),
        "reference_races_without_followup_evidence": sum(not x["evidence_count"] for x in scored_races),
        "horse_count_with_reference_scores": len(horses),
        "reference_races": scored_races, "horses": horses,
        "limitations": [
            "0.1版は次走以降の着順とクラス表記による暫定指標。ラップ・展開・馬場・着差の補正は未統合。",
            "次走情報がない場合は低評価にせず中立50点とし、根拠件数を別表示。",
            "能力ランキングの過去走100点評価とは別指標。直接置き換えない。",
        ],
    }
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: output[k] for k in [
        "unique_reference_races", "reference_races_with_followup_evidence",
        "reference_races_without_followup_evidence", "horse_count_with_reference_scores",
    ]} | {"output": args.output}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
