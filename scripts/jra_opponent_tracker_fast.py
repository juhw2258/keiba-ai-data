#!/usr/bin/env python3
"""Deduplicate JRA reference races and track the full field plus top-three career results.

Date-wide runs use checkpointed progress and four profile workers.

Requests are limited to JRA's official smartphone pages. Two workers are used
with an independent polite request interval per worker. HTML is cached on disk.
"""
from __future__ import annotations

import argparse
import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from pathlib import Path

from jra_client import JRAClient


def finish_position(value) -> int | None:
    match = re.search(r"\d+", str(value or ""))
    return int(match.group(0)) if match else None


def race_time_seconds(value) -> float | None:
    match = re.search(r"(?:(\d+):)?(\d{1,2})\.(\d)", str(value or ""))
    if not match:
        return None
    minutes = int(match.group(1) or 0)
    seconds = int(match.group(2))
    tenths = int(match.group(3))
    return minutes * 60 + seconds + tenths / 10


def parse_jra_date(value: str) -> date | None:
    match = re.search(r"(20\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日", value)
    if not match:
        return None
    try:
        return date(*(int(x) for x in match.groups()))
    except ValueError:
        return None


def parse_target_date(value) -> date | None:
    if isinstance(value, str):
        compact = re.fullmatch(r"(20\d{2})(\d{2})(\d{2})", value.strip())
        if compact:
            try:
                return date(*(int(x) for x in compact.groups()))
            except ValueError:
                return None
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    return parse_jra_date(str(value or ""))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="jra_race_data.json")
    parser.add_argument("--output", default="jra_opponent_data.json")
    parser.add_argument("--history-limit", type=int, default=3)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--cache-dir", default=".cache/jra")
    args = parser.parse_args()
    started = time.monotonic()

    source = json.loads(Path(args.input).read_text(encoding="utf-8"))
    target_date = parse_target_date(source.get("requested_date"))
    runners = source["race"]["runners"]
    references: dict[str, dict] = {}
    for runner in runners:
        for past in runner.get("recent_history", []):
            url = past.get("race_result_url")
            if not url:
                continue
            item = references.setdefault(url, {
                "url": url,
                "appearances": [],
                "race_summary": past.get("race_summary", ""),
            })
            item["appearances"].append({
                "horse_name": runner.get("horse_name"),
                "horse_number": runner.get("horse_number"),
            })

    # Reuse target-runner histories already downloaded by the date collector.
    target_profile_histories = {
        runner.get("horse_profile_url"): {
            "url": runner.get("horse_profile_url"),
            "horse_name": runner.get("horse_name", ""),
            "history": runner.get("recent_history", []),
        }
        for runner in runners if runner.get("horse_profile_url")
    }

    thread_state = threading.local()
    clients = []
    clients_lock = threading.Lock()

    def get_client() -> JRAClient:
        if not hasattr(thread_state, "client"):
            thread_state.client = JRAClient(delay_seconds=args.delay, timeout=15, cache_dir=args.cache_dir)
            with clients_lock:
                clients.append(thread_state.client)
        return thread_state.client

    def fetch_race(item):
        url, reference = item
        try:
            result = get_client().race_result(url)
            return {
                "reference": reference,
                "race_date": parse_jra_date(reference["race_summary"]),
                "result": result,
                "error": None,
            }
        except Exception as exc:
            return {"reference": reference, "race_date": None, "result": None, "error": str(exc)}

    print(json.dumps({"stage": "reference_races", "unique_reference_races": len(references)}, ensure_ascii=False), flush=True)
    race_rows = []
    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 4))) as pool:
        futures = [pool.submit(fetch_race, item) for item in references.items()]
        for completed, future in enumerate(as_completed(futures), 1):
            race_rows.append(future.result())
            if completed % 25 == 0 or completed == len(futures):
                # Preserve race-result progress as well as the later profile stage.
                partial_races = []
                partial_failures = []
                for row in race_rows:
                    if row["error"]:
                        partial_failures.append({"kind": "reference_race", "url": row["reference"]["url"], "error": row["error"]})
                    else:
                        partial_races.append({
                            **row["reference"],
                            "race_date": row["race_date"].isoformat() if row["race_date"] else None,
                            "race_title": row["result"].get("title", ""),
                            "top3": row["result"]["top3"],
                        })
                progress = {
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "source": "JRA official website",
                    "target_race_url": source["race"]["url"],
        "target_date_cutoff": target_date.isoformat() if target_date else None,
                    "target_runner_count": len(runners),
                    "target_history_count": sum(len(x.get("recent_history", [])) for x in runners),
                    "unique_reference_race_count": len(references),
                    "reference_races_completed": completed,
                    "reference_races_pending": len(futures) - completed,
                    "stage": "reference_race_results_in_progress",
                    "failures": partial_failures,
                    "reference_races": partial_races,
                }
                Path(args.output).write_text(
                    json.dumps(progress, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                print(json.dumps({"stage": "reference_race_progress", "completed": completed, "total": len(futures), "checkpoint_saved": True}, ensure_ascii=False), flush=True)

    reference_results = []
    failures = []
    profile_jobs = {}
    for row in race_rows:
        if row["error"]:
            failures.append({"kind": "reference_race", "url": row["reference"]["url"], "error": row["error"]})
            continue
        result = row["result"]
        reference_results.append({
            **row["reference"],
            "race_date": row["race_date"].isoformat() if row["race_date"] else None,
            "race_title": result.get("title", ""),
            "race_metrics": result.get("race_metrics", {}),
            "top3": result["top3"],
            "runners": result["runners"],
        })
        winner = next(
            (x for x in result["runners"] if finish_position(x.get("finish")) == 1),
            None,
        )
        winner_time = race_time_seconds(winner.get("race_time")) if winner else None
        young_or_maiden = bool(re.search(r"2歳|新馬|未勝利", row["reference"].get("race_summary", "")))
        for horse in result["runners"]:
            finish_pos = finish_position(horse.get("finish"))
            if finish_pos is None or finish_pos > 5:
                continue
            # Always follow 1st-3rd. Follow 4th-5th only when the finish is
            # close (<=0.5s from the winner), or the reference race is a
            # juvenile/newcomer/maiden race where opponent quality is pivotal.
            if finish_pos in {4, 5} and not young_or_maiden:
                horse_time = race_time_seconds(horse.get("race_time"))
                if winner_time is None or horse_time is None or horse_time - winner_time > 0.5:
                    continue
            profile_url = horse.get("horse_profile_url")
            if profile_url:
                profile_jobs.setdefault(profile_url, horse.get("horse_name", ""))

    print(json.dumps({"stage": "priority_profiles", "reference_races_fetched": len(reference_results), "unique_reference_priority_profiles": len(profile_jobs), "reference_failures": len(failures)}, ensure_ascii=False), flush=True)

    reused_target_profiles = sum(1 for url in profile_jobs if url in target_profile_histories)

    # Save a durable intermediate result before the potentially long profile stage.
    # GitHub Actions can upload this file even if a later step times out.
    checkpoint = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official website",
        "target_race_url": source["race"]["url"],
        "target_race_count": len(source["race"].get("races", [])) or 1,
        "target_runner_count": len(runners),
        "target_history_count": sum(len(x.get("recent_history", [])) for x in runners),
        "unique_reference_race_count": len(references),
        "reference_races_fetched": len(reference_results),
        "unique_reference_priority_horse_profiles": len(profile_jobs),
        "reused_target_runner_profiles": reused_target_profiles,
        "stage": "reference_races_complete_priority_profiles_pending",
        "followup_policy": "1st-3rd all; 4th-5th if <=0.5s from winner or 2yo/newcomer/maiden reference race",
        "failures": failures,
        "reference_races": reference_results,
    }
    Path(args.output).write_text(
        json.dumps(checkpoint, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({"stage": "checkpoint_saved", "output": args.output}, ensure_ascii=False), flush=True)

    def fetch_profile(item):
        profile_url, horse_name = item
        cached_target_profile = target_profile_histories.get(profile_url)
        # The date collector stores only the last four starts. That is not
        # enough to inspect all follow-up starts from an older reference race.
        # Reuse only a genuinely complete profile history; otherwise fetch it.
        if cached_target_profile and len(cached_target_profile.get("history", [])) >= args.history_limit:
            return profile_url, cached_target_profile, None
        try:
            return profile_url, get_client().horse_history(profile_url, limit=args.history_limit), None
        except Exception as exc:
            return profile_url, {"history": []}, str(exc)

    profile_rows = []
    horse_profiles = {}
    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 4))) as pool:
        futures = [pool.submit(fetch_profile, item) for item in profile_jobs.items()]
        for completed, future in enumerate(as_completed(futures), 1):
            profile_url, profile, error = future.result()
            profile_rows.append((profile_url, profile, error))
            horse_profiles[profile_url] = profile
            if error:
                failures.append({"kind": "horse_profile", "url": profile_url, "error": error})
            if completed % 25 == 0 or completed == len(futures):
                # Persist completed profiles in the same artifact path so partial
                # progress survives a runner timeout or cancellation.
                progress = {
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "source": "JRA official website",
                    "target_race_url": source["race"]["url"],
                    "target_runner_count": len(runners),
                    "unique_reference_race_count": len(references),
                    "reference_races_fetched": len(reference_results),
                    "unique_reference_priority_horse_profiles": len(profile_jobs),
                    "profiles_completed": completed,
                    "profiles_pending": len(futures) - completed,
                    "stage": "priority_profile_tracking_in_progress",
                    "followup_policy": "1st-3rd all; 4th-5th if <=0.5s from winner or 2yo/newcomer/maiden reference race",
                    "failures": failures,
                    "reference_races": reference_results,
                    "horse_profiles": horse_profiles,
                }
                Path(args.output).write_text(
                    json.dumps(progress, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                print(json.dumps({"stage": "top3_profile_progress", "completed": completed, "total": len(futures), "checkpoint_saved": True}, ensure_ascii=False), flush=True)

    print(json.dumps({"stage": "profile_results", "profiles_fetched": len(profile_rows)}, ensure_ascii=False), flush=True)

    tracked = []
    next_start_counts = Counter()
    for reference in reference_results:
        race_date = date.fromisoformat(reference["race_date"]) if reference["race_date"] else None
        tracked_top3 = []
        for horse in reference["top3"]:
            profile_url = horse.get("horse_profile_url")
            profile = horse_profiles.get(profile_url or "")
            later_runs = []
            if profile:
                for run in profile.get("history", []):
                    if not run.get("race_result_url"):
                        continue
                    run_date = parse_jra_date(run.get("race_summary", ""))
                    if (
                        race_date and run_date and run_date > race_date
                        and (target_date is None or run_date < target_date)
                    ):
                        later_runs.append({**run, "date": run_date.isoformat()})
            later_runs.sort(key=lambda x: x["date"])
            next_starts = later_runs[:2]
            if profile is None or (profile_url and any(
                f.get("kind") == "horse_profile" and f.get("url") == profile_url for f in failures
            )):
                status = "profile_fetch_failed"
                next_start_counts["profile_fetch_failed"] += 1
            elif next_starts:
                status = "found"
                next_start_counts["found"] += 1
            else:
                status = "no_later_start_in_profile_history"
                next_start_counts["no_later_start_in_profile_history"] += 1
            tracked_top3.append({
                "finish": horse.get("finish"),
                "horse_number": horse.get("horse_number"),
                "horse_name": horse.get("horse_name"),
                "horse_profile_url": profile_url,
                "corner_positions": horse.get("corner_positions", {}),
                "final_3f": horse.get("final_3f"),
                "race_time": horse.get("race_time"),
                "next_starts": next_starts,
                "subsequent_career_results": later_runs,
                "best_subsequent_result": max(
                    later_runs,
                    key=lambda x: (
                        {"G1": 100, "G2": 94, "G3": 88, "L": 83, "OP": 79,
                         "3WIN": 74, "2WIN": 68, "1WIN": 62}.get(
                            "G1" if re.search(r"G\\s*I\\b|G[Ⅰ]", x.get("race_summary", "").upper()) else
                            "G2" if re.search(r"G\\s*II\\b|G[Ⅱ]", x.get("race_summary", "").upper()) else
                            "G3" if re.search(r"G\\s*III\\b|G[Ⅲ]", x.get("race_summary", "").upper()) else
                            "L" if "リステッド" in x.get("race_summary", "") else
                            "OP" if "オープン" in x.get("race_summary", "") else
                            "3WIN" if "3勝クラス" in x.get("race_summary", "") else
                            "2WIN" if "2勝クラス" in x.get("race_summary", "") else
                            "1WIN" if "1勝クラス" in x.get("race_summary", "") else "1WIN", 56)
                        + (35 if "1着" in x.get("result_summary", "") else
                           25 if "2着" in x.get("result_summary", "") else
                           18 if "3着" in x.get("result_summary", "") else 0)
                    ), default=None),
                "next_start_status": status,
            })
        field_rows = []
        for horse in reference["runners"]:
            profile_url = horse.get("horse_profile_url")
            profile = horse_profiles.get(profile_url or "")
            prior = []
            subsequent = []
            if profile:
                for run in profile.get("history", []):
                    run_date = parse_jra_date(run.get("race_summary", ""))
                    if not run_date or not race_date:
                        continue
                    record = {"race_summary": run.get("race_summary", ""),
                              "result_summary": run.get("result_summary", ""),
                              "date": run_date.isoformat()}
                    if run_date < race_date:
                        prior.append(record)
                    elif (
                        run_date > race_date
                        and (target_date is None or run_date < target_date)
                        and run.get("race_result_url")
                    ):
                        subsequent.append(record)
            subsequent.sort(key=lambda x: x["date"])
            field_rows.append({
                "finish": horse.get("finish"),
                "horse_name": horse.get("horse_name"),
                "result_detail": horse.get("result_detail", ""),
                "corner_positions": horse.get("corner_positions", {}),
                "final_3f": horse.get("final_3f"),
                "race_time": horse.get("race_time"),
                "prior_races": prior[:8],
                "subsequent_career_results": subsequent,
                "career_tracking_status": "found" if subsequent else (
                    "no_later_start_in_profile_history" if profile else
                    "not_priority" if finish_position(horse.get("finish")) not in (1, 2, 3, 4, 5)
                    else "profile_fetch_failed"
                ),
            })
        tracked.append({
            "race_url": reference["url"],
            "race_summary": reference["race_summary"],
            "race_date": reference["race_date"],
            "race_metrics": reference.get("race_metrics", {}),
            "appearances_in_target_field": reference["appearances"],
            "field": field_rows,
            "top3_followup": tracked_top3,
            "relevant_4_5_followup": [
                row for row in field_rows if finish_position(row.get("finish")) in (4, 5)
            ],
        })

    cache_hits = sum(c.cache_hits for c in clients)
    network_requests = sum(c.network_requests for c in clients)
    elapsed = round(time.monotonic() - started, 2)
    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "JRA official website",
        "target_race_url": source["race"]["url"],
        "target_race_count": len(source["race"].get("races", [])) or 1,
        "target_runner_count": len(runners),
        "target_history_count": sum(len(x.get("recent_history", [])) for x in runners),
        "unique_reference_race_count": len(references),
        "reference_races_fetched": len(reference_results),
        "unique_reference_priority_horse_profiles": len(profile_jobs),
        "reused_target_runner_profiles": reused_target_profiles,
        "top3_entries": sum(len(x["top3"]) for x in reference_results),
        "top3_entries_with_next_start": next_start_counts["found"],
        "top3_entries_without_later_start_in_profile_history": next_start_counts["no_later_start_in_profile_history"],
        "top3_entries_with_profile_error": next_start_counts["profile_fetch_failed"],
        "relevant_4_5_entries": sum(
            1 for race in reference_results for horse in race["runners"]
            if finish_position(horse.get("finish")) in (4, 5)
        ),
        "relevant_4_5_entries_with_later_start": sum(
            1 for race in tracked for horse in race["relevant_4_5_followup"]
            if horse.get("career_tracking_status") == "found"
        ),
        "next_start_records": sum(len(h["next_starts"]) for r in tracked for h in r["top3_followup"]),
        "cache_hits": cache_hits,
        "network_requests": network_requests,
        "elapsed_seconds": elapsed,
        "failures": failures,
        "reference_races": tracked,
    }
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: output[k] for k in [
        "target_runner_count", "target_history_count", "unique_reference_race_count",
        "reference_races_fetched", "unique_reference_priority_horse_profiles", "top3_entries",
        "top3_entries_with_next_start", "top3_entries_without_later_start_in_profile_history",
        "top3_entries_with_profile_error", "relevant_4_5_entries",
        "relevant_4_5_entries_with_later_start", "next_start_records", "cache_hits",
        "network_requests", "elapsed_seconds"
    ]} | {"failures": len(failures), "output": args.output}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
