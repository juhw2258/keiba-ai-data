#!/usr/bin/env python3
"""Deduplicate JRA reference races and track the full field plus top-five career results.

Date-wide runs deduplicate reference races and checkpoint verified progress.

Requests are limited to JRA's official smartphone pages. Two workers are used
with an independent polite request interval per worker; up to eight concurrent workers. HTML is cached on disk.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import threading
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from jra_client import JRAClient
import jra_opponent_scoring as opponent


def finish_position(value) -> int | None:
    match = re.search(r"\d+", str(value or ""))
    return int(match.group(0)) if match else None


def normalized_horse_name(value: object) -> str:
    """Normalize official horse names for safe unique-name result matching."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def reference_race_key(url: str | None) -> str:
    """Canonicalize JRA result URLs by official CNAME, independent of host variant."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    cname = parse_qs(parsed.query).get("CNAME", [None])[0]
    if cname:
        return f"CNAME:{cname}"
    return raw



class ParsedRaceResultCache:
    """Persist parsed, immutable JRA race-result payloads to avoid reparsing HTML."""

    SCHEMA_VERSION = 1

    def __init__(self, cache_dir: str | Path, ttl_seconds: int = 30 * 24 * 60 * 60):
        self.root = Path(cache_dir) / "parsed-race-results-v1"
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def path_for_url(self, url: str) -> Path:
        canonical_key = reference_race_key(url) or str(url)
        digest = hashlib.sha256(canonical_key.encode("utf-8")).hexdigest()
        return self.root / f"{digest}.json"

    def get(self, url: str, loader):
        path = self.path_for_url(url)
        canonical_key = reference_race_key(url) or str(url)
        now = time.time()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            fetched_at = float(payload.get("fetched_at", 0))
            if (
                payload.get("schema_version") == self.SCHEMA_VERSION
                and payload.get("canonical_key") == canonical_key
                and now - fetched_at <= self.ttl_seconds
                and payload.get("result") is not None
            ):
                with self._lock:
                    self.hits += 1
                return payload["result"]
        except (OSError, ValueError, TypeError, AttributeError):
            pass

        with self._lock:
            self.misses += 1
        result = loader()
        if result is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                payload = {
                    "schema_version": self.SCHEMA_VERSION,
                    "canonical_key": canonical_key,
                    "fetched_at": time.time(),
                    "result": result,
                }
                temporary = path.with_suffix(f".{threading.get_ident()}.tmp")
                temporary.write_text(
                    json.dumps(payload, ensure_ascii=False),
                    encoding="utf-8",
                )
                temporary.replace(path)
            except (OSError, TypeError, ValueError):
                # The official result remains usable even if a local cache write fails.
                pass
        return result


def profile_contains_reference_race(history: list[dict], reference_url: str) -> bool:
    """A missing later start is conclusive only if the reference race is in the profile window."""
    target = reference_race_key(reference_url)
    return bool(target) and any(
        reference_race_key(row.get("race_result_url")) == target
        for row in history or []
    )


def match_followup_runner(result_runners: list[dict], horse_name: object) -> dict | None:
    target = normalized_horse_name(horse_name)
    if not target:
        return None
    matches = [row for row in result_runners or [] if normalized_horse_name(row.get("horse_name")) == target]
    return matches[0] if len(matches) == 1 else None


def result_time_seconds(row: dict) -> float | None:
    value = str(row.get("race_time") or row.get("result_detail") or "")
    match = re.search(r"(\d+):(\d{2}\.\d+)", value)
    return int(match.group(1)) * 60 + float(match.group(2)) if match else None


def is_relevant_followup_horse(horse: dict, field: list[dict]) -> bool:
    """Follow top five plus midpack runners close to third or with a top-three final 3F."""
    position = finish_position(horse.get("finish"))
    if position is None:
        return False
    if position <= 5:
        return True
    third = next((row for row in field if finish_position(row.get("finish")) == 3), None)
    horse_time = result_time_seconds(horse)
    third_time = result_time_seconds(third or {})
    close_to_third = (
        horse_time is not None and third_time is not None
        and abs(horse_time - third_time) <= 0.5
    )
    try:
        final_3f = float(horse.get("final_3f"))
    except (TypeError, ValueError):
        final_3f = None
    field_final_3fs = []
    for row in field:
        try:
            value = float(row.get("final_3f"))
        except (TypeError, ValueError):
            continue
        if 30.0 <= value <= 45.0:
            field_final_3fs.append(value)
    fast_closer = (
        final_3f is not None and 30.0 <= final_3f <= 45.0
        and len(field_final_3fs) >= 3
        and final_3f <= sorted(field_final_3fs)[2]
    )
    return close_to_third or fast_closer


def build_top_five_followup(field_rows: list[dict]) -> list[dict]:
    """Expose all 1st-5th finishers, in order, with their tracked later-start histories."""
    rows = [
        row for row in field_rows or []
        if finish_position(row.get("finish")) in (1, 2, 3, 4, 5)
    ]
    return sorted(rows, key=lambda row: finish_position(row.get("finish")))



def audit_top_five_followups(reference_results: list[dict]) -> dict:
    """Strictly audit complete, date-safe JRA profile evidence for every 1st-5th finisher."""
    errors = []
    expected_entries = 0
    entries = 0
    entries_with_later_starts = 0
    later_start_records = 0
    non_start_records = 0
    status_counts = Counter()

    def add_error(reference, horse, kind, **details):
        errors.append({
            "race": str(reference.get("race_summary") or reference.get("race_url") or ""),
            "horse": str((horse or {}).get("horse_name") or ""),
            "error": kind,
            **details,
        })

    for reference in reference_results or []:
        field = reference.get("field") or []
        expected = sorted(
            (position, normalized_horse_name(row.get("horse_name")))
            for row in field
            if (position := finish_position(row.get("finish"))) in (1, 2, 3, 4, 5)
        )
        top5 = reference.get("top5_followup")
        if not isinstance(top5, list):
            add_error(reference, None, "top5_followup_missing_or_not_list")
            continue
        actual = sorted(
            (position, normalized_horse_name(row.get("horse_name")))
            for row in top5
            if (position := finish_position(row.get("finish"))) in (1, 2, 3, 4, 5)
        )
        expected_entries += len(expected)
        entries += len(top5)
        if not expected:
            add_error(reference, None, "reference_race_has_no_classified_top_five")
        if len(top5) != len(actual) or actual != expected:
            add_error(
                reference, None, "top5_roster_mismatch",
                expected=expected, actual=actual, top5_row_count=len(top5),
            )

        race_date = parse_target_date(reference.get("race_date"))
        cutoff = parse_target_date(reference.get("target_date_cutoff"))
        for horse in top5:
            position = finish_position(horse.get("finish"))
            if position not in (1, 2, 3, 4, 5):
                add_error(reference, horse, "unexpected_finish_position", finish=horse.get("finish"))
            if horse.get("reference_race_verified_in_profile") is not True:
                add_error(reference, horse, "reference_race_not_verified_in_profile")
            status = str(horse.get("career_tracking_status") or "")
            status_counts[status or "missing"] += 1
            starts = horse.get("next_starts")
            if not isinstance(starts, list):
                add_error(reference, horse, "next_starts_not_list")
                continue
            if status not in {"found", "no_later_start_in_profile_history"}:
                add_error(reference, horse, "followup_profile_status_incomplete", status=status)
            if status == "found" and not starts:
                add_error(reference, horse, "found_status_without_later_starts")
            if status == "no_later_start_in_profile_history" and starts:
                add_error(reference, horse, "no_later_start_status_has_records")
            if starts:
                entries_with_later_starts += 1
            later_start_records += len(starts)
            non_starts = horse.get("non_start_next_start_records") or []
            if not isinstance(non_starts, list):
                add_error(reference, horse, "non_start_next_start_records_not_list")
                non_starts = []
            non_start_records += len(non_starts)
            for non_start in non_starts:
                if not is_non_start_result(non_start):
                    add_error(reference, horse, "non_start_audit_record_is_not_non_start")
                if non_start.get("jra_profile_history_verified") is not True:
                    add_error(reference, horse, "non_start_source_not_jra_profile_verified")
                non_start_date = (
                    parse_target_date(non_start.get("date"))
                    or parse_jra_date(non_start.get("race_summary", ""))
                )
                if race_date is None or cutoff is None:
                    add_error(reference, horse, "non_start_reference_or_target_cutoff_missing")
                elif non_start_date is None or not (race_date < non_start_date < cutoff):
                    add_error(reference, horse, "non_start_date_outside_allowed_window")
            seen = set()
            previous_date = None
            for start in starts:
                start_date = (
                    parse_target_date(start.get("date"))
                    or parse_jra_date(start.get("race_summary", ""))
                )
                url = start.get("race_result_url")
                key = reference_race_key(url)
                if start.get("jra_profile_history_verified") is not True:
                    add_error(reference, horse, "followup_source_not_jra_profile_verified")
                if needs_followup_enrichment(start) and start.get("official_result_verified") is not True:
                    add_error(
                        reference, horse, "followup_result_enrichment_incomplete",
                        race_url=url,
                    )
                if not key:
                    add_error(reference, horse, "followup_result_url_missing")
                elif key in seen:
                    add_error(reference, horse, "duplicate_followup_race", race_url=url)
                seen.add(key)
                if race_date is None or cutoff is None:
                    add_error(reference, horse, "reference_or_target_cutoff_missing")
                elif start_date is None or not (race_date < start_date < cutoff):
                    add_error(
                        reference, horse, "followup_date_outside_allowed_window",
                        race_date=race_date.isoformat(),
                        start_date=start_date.isoformat() if start_date else None,
                        target_date_cutoff=cutoff.isoformat(),
                    )
                if start_date is not None and previous_date is not None and start_date < previous_date:
                    add_error(reference, horse, "followup_dates_not_ascending")
                if start_date is not None:
                    previous_date = start_date

    return {
        "expected_entries": expected_entries,
        "entries": entries,
        "entries_with_later_starts": entries_with_later_starts,
        "later_start_records": later_start_records,
        "non_start_records": non_start_records,
        "status_counts": dict(status_counts),
        "errors": errors,
    }

def is_non_start_result(run: dict) -> bool:
    """Exclude only scratched/withdrawn runners; DNF and disqualification remain starts."""
    return bool(re.search(
        r"除外|取消|発走除外",
        str(run.get("race_summary", "")) + " " + str(run.get("result_summary", "")),
    ))


def trim_prior_history_to_actual_starts(horses: list[dict], limit: int = 4) -> int:
    """After official result enrichment, remove non-starts and retain the latest actual starts."""
    removed = 0
    for horse in horses or []:
        runs = sorted(
            horse.get("prior_races", []) or [],
            key=lambda item: str(item.get("date", "")),
            reverse=True,
        )
        non_starts = [run for run in runs if is_non_start_result(run)]
        actual_starts = [run for run in runs if not is_non_start_result(run)]
        horse["prior_non_start_records"] = non_starts
        horse["prior_races"] = actual_starts[:max(1, limit)]
        removed += len(non_starts)
    return removed


def trim_followup_history_to_actual_starts(
    horses: list[dict], run_key: str = "next_starts"
) -> int:
    """Remove scratches/cancellations after official enrichment, retaining them for audit."""
    removed = 0
    for horse in horses or []:
        runs = sorted(
            horse.get(run_key, []) or [],
            key=lambda item: str(item.get("date", "")),
        )
        non_starts = [run for run in runs if is_non_start_result(run)]
        actual_starts = [run for run in runs if not is_non_start_result(run)]
        horse["non_start_next_start_records"] = (
            list(horse.get("non_start_next_start_records") or []) + non_starts
        )
        horse[run_key] = actual_starts
        removed += len(non_starts)
        if not actual_starts and non_starts:
            if "career_tracking_status" in horse:
                horse["career_tracking_status"] = "no_later_start_in_profile_history"
            if "next_start_status" in horse:
                horse["next_start_status"] = "no_later_start_in_profile_history"
    return removed


def needs_followup_enrichment(run: dict) -> bool:
    """Fetch an official result page only when the JRA profile row lacks a scoreable class or placing."""
    result_text = str(run.get("result_summary", ""))
    if re.search(r"除外|取消|発走除外|中止|失格|競走中止", result_text):
        return False
    return opponent.performance_points(run) is None




def enrich_horse_runs_with_official_results(horses: list[dict], run_key: str, result_pages: dict) -> int:
    """Attach official class and placing to profile-history rows used in scoring."""
    verified = 0
    for horse_row in horses or []:
        horse_name = horse_row.get("horse_name")
        for run in horse_row.get(run_key, []) or []:
            if opponent.performance_points(run) is not None:
                continue
            url = run.get("race_result_url")
            result_page = result_pages.get(url) if url else None
            if not result_page:
                continue
            runner_result = match_followup_runner(result_page.get("runners", []), horse_name)
            if not runner_result:
                run["official_result_status"] = "horse_not_matched"
                continue
            run["race_summary"] = result_page.get("race_summary") or run.get("race_summary", "")
            finish_text = str(runner_result.get("finish", "")).strip()
            if re.fullmatch(r"\d+", finish_text):
                finish_text = f"{finish_text}着"
            run["result_summary"] = (
                f"{finish_text} {runner_result.get('result_detail', '')}"
            ).strip()
            run["official_result_verified"] = True
            run["official_result_status"] = "verified"
            run["official_race_title"] = result_page.get("title", "")
            run["official_race_name"] = result_page.get("race_name", "")
            verified += 1
    return verified


def parse_jra_date(value: str) -> date | None:
    match = re.search(r"(20\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日", value)
    if not match:
        return None
    try:
        return date(*(int(x) for x in match.groups()))
    except ValueError:
        return None



def split_reference_horse_history(
    history: list[dict], race_date: date | None, target_cutoff: date | None
) -> tuple[list[dict], list[dict]]:
    """Return extra pre-reference candidates for post-enrichment non-start filtering."""
    prior, subsequent = [], []
    if race_date is None:
        return prior, subsequent
    for run in history or []:
        run_date = parse_jra_date(run.get("race_summary", ""))
        if run_date is None:
            continue
        record = {
            "race_summary": run.get("race_summary", ""),
            "result_summary": run.get("result_summary", ""),
            "race_result_url": run.get("race_result_url"),
            "date": run_date.isoformat(),
            "jra_profile_history_verified": True,
        }
        if run_date < race_date and run.get("race_result_url"):
            if not is_non_start_result(record):
                prior.append(record)
        elif (
            run_date > race_date and target_cutoff is not None
            and run_date < target_cutoff and run.get("race_result_url")
        ):
            if not is_non_start_result(record):
                subsequent.append(record)
    prior.sort(key=lambda x: x["date"], reverse=True)
    subsequent.sort(key=lambda x: x["date"])
    # Stage 2's formal follow-up window is capped at eight actual starts.
    # Four prior starts are enough for the opponent's recent-form context and
    # avoid enriching an unnecessarily deep career history.
    return prior[:4], subsequent[:8]

def reference_target_cutoff(reference: dict, explicit_target_date: date | None) -> date | None:
    """Use the earliest target date among appearances to prevent future-result leakage."""
    if explicit_target_date is not None:
        return explicit_target_date
    dates = [
        parsed for item in reference.get("appearances", [])
        if (parsed := parse_target_date(item.get("target_date"))) is not None
    ]
    return min(dates) if dates else None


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


def horse_profile_key(url: str | None) -> str | None:
    """Normalize JRA accessU variants to the stable ten-digit horse ID."""
    if not url:
        return None
    match = re.search(r"sj01ude[01]0(\d{10})", str(url))
    return match.group(1) if match else str(url)


def latest_history_rows(
    history: list[dict] | None,
    limit: int = 4,
    target_date: date | None = None,
) -> list[dict]:
    """Return the latest date-verified starts strictly before the target date."""
    dated = []
    for row in history or []:
        summary = str(row.get("race_summary", ""))
        result = str(row.get("result_summary", ""))
        if re.search(r"除外|取消|発走除外", summary + " " + result):
            continue
        race_date = parse_jra_date(summary)
        if race_date is not None and (target_date is None or race_date < target_date):
            dated.append((race_date, row))
    return [
        row for _, row in sorted(dated, key=lambda item: item[0], reverse=True)
        [:max(1, limit)]
    ]


def build_reference_index(runners: list[dict], target_date: date | None) -> dict[str, dict]:
    """Deduplicate only verified past starts before each runner's target race."""
    references = {}
    for runner in runners:
        runner_target_date = parse_target_date(runner.get("race_date")) or target_date
        for past in runner.get("recent_history", []) or []:
            url = past.get("race_result_url") or past.get("url")
            reference_key = reference_race_key(url)
            if not reference_key:
                continue
            race_date = (
                parse_target_date(past.get("race_date"))
                or parse_jra_date(past.get("race_summary", ""))
            )
            if race_date is None or runner_target_date is None or race_date >= runner_target_date:
                continue
            item = references.setdefault(reference_key, {
                "url": url,
                "race_summary": past.get("race_summary", ""),
                "race_date": race_date.isoformat(),
                "appearances": [],
            })
            appearance = {
                "horse_name": runner.get("horse_name"),
                "horse_number": runner.get("horse_number"),
                "target_date": runner_target_date.isoformat(),
            }
            appearance_identity = (
                str(appearance.get("horse_number") or ""),
                normalized_horse_name(appearance.get("horse_name")),
            )
            existing_identities = {
                (
                    str(existing.get("horse_number") or ""),
                    normalized_horse_name(existing.get("horse_name")),
                )
                for existing in item["appearances"]
            }
            if appearance_identity not in existing_identities:
                item["appearances"].append(appearance)
    return references



def resolved_reference_race_summary(reference: dict, result: dict) -> str:
    """Use the matching race reference as fallback; never leak another race's title."""
    return result.get("race_summary") or reference.get("race_summary", "")


def build_reference_profile_jobs(reference_results: list[dict]) -> dict[str, tuple[str, str]]:
    """Fetch deep profiles only for mandatory top-five and specified supplementary runners.

    The previous all-field strategy fetched profiles for every horse in every
    reference race, although Stage 2's required follow-up evidence is the top
    five plus close-to-third / top-three-closing-speed supplementary runners.
    That multiplied JRA profile requests several-fold without adding required
    follow-up coverage.
    """
    jobs = {}
    for reference in reference_results or []:
        field = reference.get("runners", []) or []
        for horse in field:
            if not is_relevant_followup_horse(horse, field):
                continue
            profile_url = horse.get("horse_profile_url")
            profile_key = horse_profile_key(profile_url)
            if profile_key:
                jobs.setdefault(profile_key, (profile_url, horse.get("horse_name", "")))
    return jobs

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--output", default="jra_opponent_data.json")
    parser.add_argument("--history-limit", type=int, default=4)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--cache-dir", default=".cache/jra")
    args = parser.parse_args()
    started = time.monotonic()
    source = json.loads(Path(args.source).read_text(encoding="utf-8"))
    target_date = parse_target_date(source.get("requested_date"))
    runners = source.get("race", {}).get("runners", []) or []
    if not runners:
        raise SystemExit("ERROR: JRA source contains no target runners")
    # The provisional ranking baseline uses each target runner's latest four starts.
    # Keep the collector's fifth row available in cached profiles for next-start fallback,
    # but do not let it enter the target horse's reference-race index.
    reference_runners = []
    for runner in runners:
        runner_target_date = parse_target_date(runner.get("race_date")) or target_date
        reference_runners.append({
            **runner,
            "recent_history": latest_history_rows(
                runner.get("recent_history", []),
                args.history_limit,
                runner_target_date,
            ),
        })
    references = build_reference_index(reference_runners, target_date)
    if not references:
        raise SystemExit("ERROR: no date-verified past reference races were found")

    # Target-runner recent_history is intentionally limited to the latest
    # four starts for Stage 1. It cannot supply the starts BEFORE an older
    # reference race. Every reference-field horse therefore needs a deep
    # official profile history for Stage 8 prior-form and follow-up evidence.
    target_profile_keys = {
        horse_profile_key(runner.get("horse_profile_url"))
        for runner in runners if horse_profile_key(runner.get("horse_profile_url"))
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

    parsed_result_cache = ParsedRaceResultCache(args.cache_dir)

    def get_race_result(url):
        return parsed_result_cache.get(
            url, lambda: get_client().race_result(url)
        )

    def fetch_race(reference):
        url = reference["url"]
        try:
            result = get_race_result(url)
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
    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 8))) as pool:
        futures = [pool.submit(fetch_race, reference) for reference in references.values()]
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
    for row in race_rows:
        if row["error"]:
            failures.append({"kind": "reference_race", "url": row["reference"]["url"], "error": row["error"]})
            continue
        result = row["result"]
        reference_results.append({
            **row["reference"],
            "race_date": row["race_date"].isoformat() if row["race_date"] else None,
            "race_title": result.get("race_name") or result.get("title", ""),
            "race_summary": resolved_reference_race_summary(row["reference"], result),
            "race_metrics": result.get("race_metrics", {}),
            "race_events_checked": result.get("race_events_checked", False),
            "race_events_status": result.get("race_events_status", "not_available"),
            "race_events": result.get("race_events", []),
            "top3": result["top3"],
            "runners": result["runners"],
        })
    # Include every runner from every successfully fetched reference race.
    profile_jobs = build_reference_profile_jobs(reference_results)

    print(json.dumps({"stage": "reference_field_profiles", "reference_races_fetched": len(reference_results), "unique_reference_field_profiles": len(profile_jobs), "reference_failures": len(failures)}, ensure_ascii=False), flush=True)

    target_runner_profiles_scheduled = sum(1 for key in profile_jobs if key in target_profile_keys)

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
        "unique_reference_field_horse_profiles": len(profile_jobs),
        "reference_field_horses_without_profile_url": sum(1 for race in reference_results for horse in race["runners"] if not horse.get("horse_profile_url")),
        "reused_target_runner_profiles": 0,
        "target_runner_profiles_scheduled": target_runner_profiles_scheduled,
        "stage": "reference_races_complete_reference_field_profiles_pending",
        "failures": failures,
        "reference_races": reference_results,
    }
    Path(args.output).write_text(
        json.dumps(checkpoint, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({"stage": "checkpoint_saved", "output": args.output}, ensure_ascii=False), flush=True)

    def fetch_profile(item):
        profile_key, (profile_url, horse_name) = item
        # Always fetch a deep profile. A target entrant's four-run Stage 1
        # snapshot is not enough to reconstruct form BEFORE each reference race.
        try:
            return profile_key, get_client().horse_history(profile_url, limit=100), None
        except Exception as exc:
            return profile_key, {"history": []}, str(exc)

    profile_rows = []
    horse_profiles = {}
    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 8))) as pool:
        futures = [pool.submit(fetch_profile, item) for item in profile_jobs.items()]
        for completed, future in enumerate(as_completed(futures), 1):
            profile_key, profile, error = future.result()
            profile_rows.append((profile_key, profile, error))
            horse_profiles[profile_key] = profile
            if error:
                profile_url = profile_jobs[profile_key][0]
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
                    "unique_reference_field_horse_profiles": len(profile_jobs),
                    "profiles_completed": completed,
                    "profiles_pending": len(futures) - completed,
                    "stage": "reference_field_profiles_in_progress",
                    "failures": failures,
                    "reference_races": reference_results,
                    "horse_profiles": horse_profiles,
                }
                Path(args.output).write_text(
                    json.dumps(progress, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                print(json.dumps({"stage": "reference_field_profile_progress", "completed": completed, "total": len(futures), "checkpoint_saved": True}, ensure_ascii=False), flush=True)

    print(json.dumps({"stage": "profile_results", "profiles_fetched": len(profile_rows)}, ensure_ascii=False), flush=True)
    target_runner_profiles_deep_fetched = sum(
        1 for profile_key, _profile, error in profile_rows
        if profile_key in target_profile_keys and error is None
    )
    target_runner_profiles_deep_fetch_failed = sum(
        1 for profile_key, _profile, error in profile_rows
        if profile_key in target_profile_keys and error is not None
    )
    failed_profile_keys = {
        horse_profile_key(failure.get("url"))
        for failure in failures
        if failure.get("kind") == "horse_profile" and horse_profile_key(failure.get("url"))
    }

    tracked = []
    next_start_counts = Counter()
    for reference in reference_results:
        race_date = date.fromisoformat(reference["race_date"]) if reference["race_date"] else None
        reference_cutoff = reference_target_cutoff(reference, target_date)
        tracked_top3 = []
        for horse in reference["top3"]:
            profile_url = horse.get("horse_profile_url")
            profile = horse_profiles.get(horse_profile_key(profile_url))
            later_runs = []
            profile_history = profile.get("history", []) if profile else []
            reference_url = str(reference.get("url") or "").strip()
            reference_seen = profile_contains_reference_race(profile_history, reference_url)
            if profile:
                for run in profile_history:
                    if not run.get("race_result_url"):
                        continue
                    run_date = parse_jra_date(run.get("race_summary", ""))
                    if (
                        race_date and run_date and run_date > race_date
                        and reference_cutoff is not None and run_date < reference_cutoff
                    ):
                        later_runs.append({**run, "date": run_date.isoformat()})
            later_runs.sort(key=lambda x: x["date"])
            # Retain every verified later start before the target-date cutoff;
            # the opponent-level assessment must not silently truncate career evidence.
            next_starts = later_runs
            if profile is None or (profile_url and any(
                f.get("kind") == "horse_profile" and horse_profile_key(f.get("url")) == horse_profile_key(profile_url) for f in failures
            )):
                status = "profile_fetch_failed"
                next_start_counts["profile_fetch_failed"] += 1
            elif reference_cutoff is None:
                status = "target_date_cutoff_missing"
                next_start_counts["target_date_cutoff_missing"] += 1
            elif not reference_seen:
                # A profile page that does not contain the reference race cannot
                # prove that its later-start window is complete for this race.
                status = "reference_race_not_found_in_profile_history"
                next_start_counts["reference_race_not_found_in_profile_history"] += 1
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
                "next_start_status": status,
                "reference_race_verified_in_profile": reference_seen,
            })
        field_rows = []
        for horse in reference["runners"]:
            profile_url = horse.get("horse_profile_url")
            profile = horse_profiles.get(horse_profile_key(profile_url))
            prior, subsequent = split_reference_horse_history(
                profile.get("history", []) if profile else [],
                race_date,
                reference_cutoff,
            )
            followup_relevant = is_relevant_followup_horse(horse, reference["runners"])
            reference_seen = profile_contains_reference_race(
                profile.get("history", []) if profile else [], reference.get("url", "")
            )
            profile_key = horse_profile_key(profile_url)
            if not followup_relevant:
                career_status = "not_priority"
            elif not profile_url:
                career_status = "profile_url_missing"
            elif profile is None or profile_key in failed_profile_keys:
                career_status = "profile_fetch_failed"
            elif reference_cutoff is None:
                career_status = "target_date_cutoff_missing"
            elif not reference_seen:
                career_status = "reference_race_not_found_in_profile_history"
            elif subsequent:
                career_status = "found"
            else:
                career_status = "no_later_start_in_profile_history"
            field_rows.append({
                "finish": horse.get("finish"),
                "frame": horse.get("frame"),
                "horse_number": horse.get("horse_number"),
                "followup_relevant": followup_relevant,
                "horse_name": horse.get("horse_name"),
                "result_detail": horse.get("result_detail", ""),
                "corner_positions": horse.get("corner_positions", {}),
                "final_3f": horse.get("final_3f"),
                "race_time": horse.get("race_time"),
                "prior_races": prior,
                "next_starts": subsequent,
                "career_tracking_status": career_status,
                "reference_race_verified_in_profile": reference_seen,
            })
        tracked.append({
            "race_url": reference["url"],
            "race_summary": reference.get("race_summary") or reference["race_summary"],
            "race_title": reference.get("race_title", ""),
            "race_date": reference["race_date"],
            "target_date_cutoff": reference_cutoff.isoformat() if reference_cutoff else None,
            "race_metrics": reference.get("race_metrics", {}),
            "race_events_checked": reference.get("race_events_checked", False),
            "race_events_status": reference.get("race_events_status", "not_available"),
            "race_events": reference.get("race_events", []),
            "appearances_in_target_field": reference["appearances"],
            "field": field_rows,
            "top3_followup": tracked_top3,
            "top5_followup": build_top_five_followup(field_rows),
            "relevant_4_5_followup": [
                row for row in field_rows
                if row.get("followup_relevant") and finish_position(row.get("finish")) > 3
            ],
        })

    # Enrich both sides of each reference race with official result pages.
    # Profile history summaries often contain only a date/venue and omit the
    # race class and finish position. Without enrichment, the 20% field-pre-
    # race-ability component silently becomes unavailable for every race.
    prior_urls = {}
    followup_urls = {}
    for race_row in tracked:
        for horse_row in race_row.get("field", []):
            for run in horse_row.get("prior_races", []):
                url = run.get("race_result_url")
                if url and needs_followup_enrichment(run):
                    prior_urls[url] = url
        for horse_row in (
            list(race_row.get("top5_followup", []))
            + list(race_row.get("relevant_4_5_followup", []))
        ):
            for run in horse_row.get("next_starts", []):
                url = run.get("race_result_url")
                if url and needs_followup_enrichment(run):
                    followup_urls[url] = url

    # A page shared by prior-form and follow-up evidence is fetched only once.
    result_urls = {**prior_urls, **followup_urls}

    def fetch_result_page(url):
        try:
            return url, get_race_result(url), None
        except Exception as exc:
            return url, None, str(exc)

    result_pages = {}
    if result_urls:
        with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 8))) as pool:
            futures = [pool.submit(fetch_result_page, url) for url in result_urls]
            for completed, future in enumerate(as_completed(futures), 1):
                url, result, error = future.result()
                if result:
                    result_pages[url] = result
                if error:
                    kind = "prior_race_result" if url in prior_urls else "followup_race_result"
                    failures.append({"kind": kind, "url": url, "error": error})
                if completed % 50 == 0 or completed == len(futures):
                    print(json.dumps({
                        "stage": "official_result_enrichment",
                        "completed": completed,
                        "total": len(futures),
                        "parsed": len(result_pages),
                        "prior_pages": len(prior_urls),
                        "followup_pages": len(followup_urls),
                    }, ensure_ascii=False), flush=True)

    prior_records_verified = 0
    prior_non_start_records_removed = 0
    prior_candidate_record_count = sum(
        len(horse.get("prior_races", []))
        for race_row in tracked for horse in race_row.get("field", [])
    )
    for race_row in tracked:
        prior_records_verified += enrich_horse_runs_with_official_results(
            race_row.get("field", []), "prior_races", result_pages
        )
        prior_non_start_records_removed += trim_prior_history_to_actual_starts(
            race_row.get("field", []), args.history_limit
        )
        # All five leading finishers are enriched from official JRA result pages.
        # top5_followup rows reference the same dictionaries as race_row["field"].
        enrich_horse_runs_with_official_results(
            race_row.get("top5_followup", []), "next_starts", result_pages
        )
        # A cancelled/scratched race is not the horse's next actual start.
        # Keep it separately for audit, then use the first real start in Stage 2.
        trim_followup_history_to_actual_starts(
            race_row.get("top5_followup", []), "next_starts"
        )
        # Retain the legacy top-three view and additional midpack evidence.
        enrich_horse_runs_with_official_results(
            race_row.get("top3_followup", []), "next_starts", result_pages
        )
        trim_followup_history_to_actual_starts(
            race_row.get("top3_followup", []), "next_starts"
        )
        # These are references to the same field-row dictionaries, so the
        # enrichment and non-start filtering are reflected in race_row["field"].
        enrich_horse_runs_with_official_results(
            race_row.get("relevant_4_5_followup", []), "next_starts", result_pages
        )
        trim_followup_history_to_actual_starts(
            race_row.get("relevant_4_5_followup", []), "next_starts"
        )

    top5_followup_audit = audit_top_five_followups(tracked)

    prior_record_count = sum(
        len(horse.get("prior_races", []))
        for race_row in tracked for horse in race_row.get("field", [])
    )
    prior_records_scoreable = sum(
        1
        for race_row in tracked for horse in race_row.get("field", [])
        for run in horse.get("prior_races", [])
        if opponent.performance_points(run) is not None
    )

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
        "unique_reference_field_horse_profiles": len(profile_jobs),
        "reference_field_horses_without_profile_url": sum(
            1 for race in reference_results for horse in race["runners"]
            if not horse.get("horse_profile_url")
        ),
        "reused_target_runner_profiles": 0,
        "target_runner_profiles_scheduled": target_runner_profiles_scheduled,
        "target_runner_profiles_deep_fetched": target_runner_profiles_deep_fetched,
        "target_runner_profiles_deep_fetch_failed": target_runner_profiles_deep_fetch_failed,
        "reference_field_profiles_fetched": len(profile_rows),
        "reference_field_profiles_successfully_fetched": len(profile_rows) - sum(1 for failure in failures if failure.get("kind") == "horse_profile"),
        "horse_profile_failures": sum(1 for failure in failures if failure.get("kind") == "horse_profile"),
        "prior_candidate_record_count": prior_candidate_record_count,
        "prior_non_start_records_removed": prior_non_start_records_removed,
        "top5_followup_entries": sum(len(x.get("top5_followup", [])) for x in tracked),
        "top5_followup_entries_with_later_starts": sum(
            1 for race in tracked for horse in race.get("top5_followup", [])
            if horse.get("career_tracking_status") == "found"
        ),
        "top5_followup_later_start_records": sum(
            len(horse.get("next_starts", []))
            for race in tracked for horse in race.get("top5_followup", [])
        ),
        "top5_followup_non_start_records": sum(
            len(horse.get("non_start_next_start_records", []))
            for race in tracked for horse in race.get("top5_followup", [])
        ),
        "top5_followup_audit": top5_followup_audit,
        "top5_followup_audit_error_count": len(top5_followup_audit["errors"]),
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
        "relevant_4_5_next_start_records": sum(len(h["next_starts"]) for r in tracked for h in r["relevant_4_5_followup"]),
        "prior_race_records": prior_record_count,
        "prior_race_records_scoreable": prior_records_scoreable,
        "prior_race_records_officially_enriched": prior_records_verified,
        "prior_race_result_pages_requested": len(prior_urls),
        "followup_result_pages_requested": len(followup_urls),
        "official_result_pages_parsed": len(result_pages),
        "cache_hits": cache_hits,
        "parsed_result_cache_hits": parsed_result_cache.hits,
        "parsed_result_cache_misses": parsed_result_cache.misses,
        "network_requests": network_requests,
        "elapsed_seconds": elapsed,
        "failures": failures,
        "reference_races": tracked,
    }
    Path(args.output).write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: output[k] for k in [
        "target_runner_count", "target_history_count", "unique_reference_race_count",
        "reference_races_fetched", "unique_reference_field_horse_profiles", "reference_field_profiles_fetched", "reference_field_horses_without_profile_url", "target_runner_profiles_scheduled", "target_runner_profiles_deep_fetched", "target_runner_profiles_deep_fetch_failed", "top5_followup_entries", "top5_followup_entries_with_later_starts",
        "top5_followup_later_start_records", "top5_followup_non_start_records",
        "top5_followup_audit_error_count", "top3_entries",
        "top3_entries_with_next_start", "top3_entries_without_later_start_in_profile_history",
        "top3_entries_with_profile_error", "relevant_4_5_entries",
        "relevant_4_5_entries_with_later_start", "next_start_records", "relevant_4_5_next_start_records", "prior_race_records", "prior_race_records_scoreable", "prior_candidate_record_count", "prior_non_start_records_removed", "horse_profile_failures", "cache_hits",
        "parsed_result_cache_hits", "parsed_result_cache_misses",
        "network_requests", "elapsed_seconds"
    ]} | {"failures": len(failures), "output": args.output}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
