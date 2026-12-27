import unittest
from datetime import date

from jra_opponent_tracker import build_reference_index, build_reference_profile_jobs, resolved_reference_race_summary, enrich_horse_runs_with_official_results, horse_profile_key, latest_history_rows, match_followup_runner, needs_followup_enrichment, parse_target_date, profile_contains_reference_race, reference_race_key, reference_target_cutoff, split_reference_horse_history, trim_prior_history_to_actual_starts


class OpponentTrackerTopFiveTests(unittest.TestCase):
    def test_top_five_followup_contains_all_first_five_once_in_finish_order(self):
        from jra_opponent_tracker import build_top_five_followup
        field = [
            {"finish": "6", "horse_name": "sixth"},
            {"finish": "3", "horse_name": "third"},
            {"finish": "1", "horse_name": "first"},
            {"finish": "5", "horse_name": "fifth"},
            {"finish": "2", "horse_name": "second"},
            {"finish": "4", "horse_name": "fourth"},
            {"finish": "中止", "horse_name": "dnf"},
        ]
        rows = build_top_five_followup(field)
        self.assertEqual([row["finish"] for row in rows], ["1", "2", "3", "4", "5"])
        self.assertEqual([row["horse_name"] for row in rows],
                         ["first", "second", "third", "fourth", "fifth"])
        self.assertIs(rows[0], field[2])


class OpponentTrackerProfileTests(unittest.TestCase):
    def test_reference_summary_fallback_uses_its_own_reference_not_another_race(self):
        first = {"race_summary": "2026年9月1日 阪神 2歳未勝利"}
        second = {"race_summary": "2026年9月8日 中京 2歳新馬"}
        self.assertEqual(resolved_reference_race_summary(first, {}), first["race_summary"])
        self.assertEqual(resolved_reference_race_summary(second, {}), second["race_summary"])
        self.assertEqual(resolved_reference_race_summary(first, {"race_summary": "official"}), "official")

    def test_missing_later_start_requires_reference_race_in_profile_window(self):
        history = [{"race_result_url": "https://jra.test/reference"}]
        self.assertTrue(profile_contains_reference_race(history, "https://jra.test/reference"))
        self.assertFalse(profile_contains_reference_race(history, "https://jra.test/not-in-window"))
        self.assertFalse(profile_contains_reference_race([], "https://jra.test/reference"))

    def test_followup_result_matching_normalizes_unicode_and_rejects_ambiguous_names(self):
        from jra_opponent_tracker import match_followup_runner
        matched = match_followup_runner(
            [{"horse_name": "ＡＢＣ 　ホース", "finish": "1"}], "ABC ホース"
        )
        self.assertEqual(matched["finish"], "1")
        self.assertIsNone(match_followup_runner(
            [{"horse_name": "同名"}, {"horse_name": "同名"}], "同名"
        ))

class OpponentTrackerDateCutoffTests(unittest.TestCase):
    def test_followup_page_fetch_is_limited_to_unreadable_profile_evidence(self):
        self.assertFalse(needs_followup_enrichment({
            "race_summary": "2026年12月5日 阪神 2歳未勝利 芝1200",
            "result_summary": "5着 1:09.6",
        }))
        self.assertTrue(needs_followup_enrichment({
            "race_summary": "2026年12月5日 阪神 さざんか賞 芝1200",
            "result_summary": "5着 1:09.6",
        }))
        self.assertFalse(needs_followup_enrichment({
            "race_summary": "2026年12月5日 阪神 2歳未勝利 芝1200",
            "result_summary": "中止",
        }))

    def test_multi_date_run_uses_earliest_target_date_for_shared_reference(self):
        reference = {
            "appearances": [
                {"horse_name": "A", "target_date": "20261220"},
                {"horse_name": "B", "target_date": "20261219"},
                {"horse_name": "C", "target_date": None},
            ]
        }
        self.assertEqual(
            reference_target_cutoff(reference, None),
            date(2026, 12, 19),
        )

    def test_reference_index_excludes_target_day_and_deduplicates_shared_races(self):
        runners = [
            {
                "horse_name":"A","horse_number":1,"race_date":"20261220",
                "recent_history":[
                    {"race_summary":"2026年12月19日 中山1R","race_result_url":"https://jra.test/race19"},
                    {"race_summary":"2026年12月20日 中山1R","race_result_url":"https://jra.test/race20"},
                    {"race_summary":"2026年12月21日 中山1R","race_result_url":"https://jra.test/race21"},
                ],
            },
            {
                "horse_name":"B","horse_number":2,"race_date":"20261221",
                "recent_history":[
                    {"race_summary":"2026年12月19日 中山1R","race_result_url":"https://jra.test/race19"},
                    {"race_summary":"2026年12月20日 中山1R","race_result_url":"https://jra.test/race20"},
                ],
            },
        ]
        refs = build_reference_index(runners,None)
        self.assertEqual(set(refs),{"https://jra.test/race19","https://jra.test/race20"})
        self.assertEqual(len(refs["https://jra.test/race19"]["appearances"]),2)
        self.assertEqual(len(refs["https://jra.test/race20"]["appearances"]),1)
        self.assertEqual(reference_target_cutoff(refs["https://jra.test/race19"],None),date(2026,12,20))
        self.assertEqual(reference_target_cutoff(refs["https://jra.test/race20"],None),date(2026,12,21))

    def test_explicit_target_date_overrides_appearance_dates(self):
        reference = {"appearances": [{"target_date": "20261219"}]}
        self.assertEqual(
            reference_target_cutoff(reference, date(2026, 12, 20)),
            date(2026, 12, 20),
        )

    def test_configured_four_run_reference_window_is_supported(self):
        runners = [{
            "horse_name": "A", "horse_number": "1", "race_date": "20261220",
            "recent_history": [
                {"race_summary": f"2026年12月{day}日 中山1R", "race_result_url": f"race{day}"}
                for day in ("19", "12", "05", "01", "前")
            ],
        }]
        # The tracker main path slices to --history-limit=4 before indexing.
        four_runs = [{**runners[0], "recent_history": runners[0]["recent_history"][:4]}]
        index = build_reference_index(four_runs, None)
        self.assertEqual(set(index), {"race19", "race12", "race05", "race01"})

    def test_date_wide_index_excludes_target_race_from_its_own_history(self):
        runners = [{
            "horse_name": "A", "horse_number": "1", "race_date": "20261219",
            "recent_history": [
                {"race_summary": "前走 1着 2026年12月19日 中山 1勝クラス", "race_result_url": "target"},
                {"race_summary": "前走 2着 2026年12月6日 中山 未勝利", "race_result_url": "past"},
            ],
        }]
        index = build_reference_index(runners, None)
        self.assertEqual(set(index), {"past"})
        self.assertEqual(index["past"]["appearances"][0]["target_date"], "2026-12-19")

    def test_latest_history_window_excludes_target_day_before_limiting(self):
        history = [
            {"race_summary": "2026年12月20日 中山1R", "race_result_url": "target"},
            {"race_summary": "2026年12月19日 中山1R", "race_result_url": "run1"},
            {"race_summary": "2026年12月18日 中山1R", "result_summary": "除外", "race_result_url": "excluded"},
            {"race_summary": "2026年12月12日 中山1R", "race_result_url": "run2"},
            {"race_summary": "2026年12月5日 中山1R", "race_result_url": "run3"},
            {"race_summary": "2026年11月28日 中山1R", "race_result_url": "run4"},
        ]
        selected = latest_history_rows(history, 4, date(2026, 12, 20))
        self.assertEqual(
            [row["race_result_url"] for row in selected],
            ["run1", "run2", "run3", "run4"],
        )

    def test_profile_variants_resolve_to_same_stable_horse_id(self):
        a = "https://app.jra.jp/JRADB/accessU.html?CNAME=sj01ude002022105849/C9"
        b = "https://app.jra.jp/JRADB/accessU.html?CNAME=sj01ude102022105849/B0"
        self.assertEqual(horse_profile_key(a), "2022105849")
        self.assertEqual(horse_profile_key(a), horse_profile_key(b))

    def test_missing_target_date_does_not_allow_future_followups(self):
        self.assertIsNone(reference_target_cutoff({"appearances": []}, None))
        self.assertEqual(parse_target_date("20261227"), date(2026, 12, 27))


    def test_latest_history_rows_sorts_newest_first_before_limiting(self):
        history = [
            {"race_summary": "2026年11月1日 中山1R", "race_result_url": "old"},
            {"race_summary": "2026年12月19日 中山1R", "race_result_url": "new"},
            {"race_summary": "2026年12月5日 中山1R", "race_result_url": "mid"},
            {"race_summary": "2026年10月1日 中山1R", "race_result_url": "oldest"},
        ]
        selected = latest_history_rows(history, 3)
        self.assertEqual(
            [x["race_result_url"] for x in selected],
            ["new", "mid", "old"],
        )



    def test_prior_history_rows_are_enriched_with_official_race_class_and_finish(self):
        horses = [{
            "horse_name": "ABC ホース",
            "prior_races": [{
                "race_summary": "2026年9月20日 阪神",
                "result_summary": "阪神",
                "race_result_url": "https://jra.test/prior",
            }],
        }]
        pages = {
            "https://jra.test/prior": {
                "race_summary": "2026年9月20日 阪神 2歳未勝利 ダート1200m",
                "title": "JRA レース結果",
                "runners": [{
                    "horse_name": "ＡＢＣ 　ホース",
                    "finish": "1",
                    "result_detail": "1:12.0 / 36.5",
                }],
            }
        }
        verified = enrich_horse_runs_with_official_results(horses, "prior_races", pages)
        self.assertEqual(verified, 1)
        run = horses[0]["prior_races"][0]
        self.assertIn("2歳未勝利", run["race_summary"])
        self.assertTrue(run["result_summary"].startswith("1着"))
        self.assertTrue(run["official_result_verified"])
        self.assertEqual(run["official_result_status"], "verified")

    def test_prior_history_enrichment_does_not_guess_when_result_is_missing_or_ambiguous(self):
        horses = [{
            "horse_name": "同名ホース",
            "prior_races": [
                {"race_result_url": "https://jra.test/missing"},
                {"race_result_url": "https://jra.test/ambiguous"},
            ],
        }]
        pages = {
            "https://jra.test/ambiguous": {
                "race_summary": "2026年9月20日 阪神 2歳未勝利",
                "runners": [
                    {"horse_name": "同名ホース", "finish": "1", "result_detail": "1:12.0"},
                    {"horse_name": "同名ホース", "finish": "2", "result_detail": "1:12.1"},
                ],
            }
        }
        verified = enrich_horse_runs_with_official_results(horses, "prior_races", pages)
        self.assertEqual(verified, 0)
        self.assertNotIn("official_result_verified", horses[0]["prior_races"][0])
        self.assertEqual(horses[0]["prior_races"][1]["official_result_status"], "horse_not_matched")


    def test_reference_field_profile_uses_deep_history_before_reference_and_cuts_off_future_leakage(self):
        history = [
            {"race_summary": "2026年12月1日 阪神 2歳未勝利", "result_summary": "1着", "race_result_url": "target"},
            {"race_summary": "2026年11月20日 京都 2歳未勝利", "result_summary": "2着", "race_result_url": "after1"},
            {"race_summary": "2026年10月18日 京都 2歳未勝利", "result_summary": "3着", "race_result_url": "reference"},
            {"race_summary": "2026年10月4日 京都 2歳未勝利", "result_summary": "1着", "race_result_url": "prior1"},
            {"race_summary": "2026年9月20日 阪神 2歳新馬", "result_summary": "4着", "race_result_url": "prior2"},
            {"race_summary": "2026年9月6日 中京 2歳新馬", "result_summary": "5着", "race_result_url": "prior3"},
            {"race_summary": "2026年8月23日 新潟 2歳新馬", "result_summary": "2着", "race_result_url": "prior4"},
            {"race_summary": "2026年8月9日 新潟 2歳新馬", "result_summary": "1着", "race_result_url": "prior5"},
        ]
        prior, subsequent = split_reference_horse_history(
            history, date(2026, 10, 18), date(2026, 12, 20)
        )
        self.assertEqual(
            [row["race_result_url"] for row in prior],
            ["prior1", "prior2", "prior3", "prior4", "prior5"],
        )
        self.assertEqual(
            [row["race_result_url"] for row in subsequent],
            ["after1", "target"],
        )


    def test_officially_verified_cancellation_does_not_consume_one_of_four_prior_start_slots(self):
        horses = [{
            "horse_name": "Horse A",
            "prior_races": [
                {"date": "2026-10-18", "result_summary": "1着"},
                {"date": "2026-10-11", "result_summary": "取消"},
                {"date": "2026-10-04", "result_summary": "2着"},
                {"date": "2026-09-27", "result_summary": "3着"},
                {"date": "2026-09-20", "result_summary": "4着"},
            ],
        }]
        removed = trim_prior_history_to_actual_starts(horses, 4)
        self.assertEqual(removed, 1)
        self.assertEqual(
            [run["date"] for run in horses[0]["prior_races"]],
            ["2026-10-18", "2026-10-04", "2026-09-27", "2026-09-20"],
        )
        self.assertEqual(len(horses[0]["prior_non_start_records"]), 1)


    def test_profile_jobs_cover_every_reference_field_runner_and_deduplicate_profiles(self):
        runners = [
            {"horse_name": f"Horse{i}", "horse_profile_url": f"https://jra.test/horse/{i}"}
            for i in range(1, 17)
        ]
        jobs = build_reference_profile_jobs([
            {"runners": runners},
            {"runners": [runners[0], {"horse_name": "No profile"}]},
        ])
        self.assertEqual(len(jobs), 16)
        self.assertEqual(jobs["https://jra.test/horse/1"][1], "Horse1")


    def test_reference_followup_keeps_all_actual_starts_without_eight_start_cap(self):
        history = [
            {"race_summary": "2026年10月18日 京都 2歳未勝利", "result_summary": "1着", "race_result_url": "reference"},
            {"race_summary": "2026年10月25日 京都 2歳未勝利", "result_summary": "取消", "race_result_url": "scratch"},
        ]
        from datetime import timedelta
        expected = []
        for index in range(10):
            run_date = date(2026, 10, 25) + timedelta(days=index * 5)
            history.append({
                "race_summary": f"{run_date.year}年{run_date.month}月{run_date.day}日 京都 2歳未勝利",
                "result_summary": f"{(index % 5) + 1}着",
                "race_result_url": f"next{index + 1}",
            })
            expected.append(f"next{index + 1}")
        prior, subsequent = split_reference_horse_history(
            history, date(2026, 10, 18), date(2026, 12, 20)
        )
        self.assertEqual([row["race_result_url"] for row in subsequent], expected)
        self.assertEqual(len(subsequent), 10)
        self.assertTrue(all(row.get("jra_profile_history_verified") is True for row in subsequent))



    def test_reference_identity_uses_cname_across_jra_host_variants(self):
        cname = "pw01sde1009202604070420260921/4C"
        history = [{
            "race_result_url": f"https://app.jra.jp/JRADB/accessS.html?CNAME={cname}"
        }]
        target = f"https://www.jra.go.jp/JRADB/accessS.html?CNAME={cname}"
        different = "https://www.jra.go.jp/JRADB/accessS.html?CNAME=other"
        self.assertTrue(profile_contains_reference_race(history, target))
        self.assertNotEqual(reference_race_key(target), reference_race_key(different))

    def test_reference_index_deduplicates_same_cname_across_host_variants(self):
        cname = "pw01sde1009202604070420260921/4C"
        runners = [
            {
                "horse_name": "A", "horse_number": 1, "race_date": "20261220",
                "recent_history": [{
                    "race_summary": "2026年9月21日 阪神 2歳未勝利",
                    "race_result_url": f"https://www.jra.go.jp/JRADB/accessS.html?CNAME={cname}",
                }],
            },
            {
                "horse_name": "B", "horse_number": 2, "race_date": "20261220",
                "recent_history": [{
                    "race_summary": "2026年9月21日 阪神 2歳未勝利",
                    "race_result_url": f"https://app.jra.jp/JRADB/accessS.html?CNAME={cname}",
                }],
            },
        ]
        refs = build_reference_index(runners, date(2026, 12, 20))
        self.assertEqual(len(refs), 1)
        only = next(iter(refs.values()))
        self.assertEqual(len(only["appearances"]), 2)


    def test_reference_index_deduplicates_duplicate_rows_for_same_horse(self):
        runner = {
            "horse_name": "A", "horse_number": 1, "race_date": "20261220",
            "recent_history": [
                {"race_summary": "2026年9月21日 阪神 2歳未勝利", "race_result_url": "raceA"},
                {"race_summary": "2026年9月21日 阪神 2歳未勝利", "race_result_url": "raceA"},
            ],
        }
        refs = build_reference_index([runner], date(2026, 12, 20))
        self.assertEqual(len(refs), 1)
        self.assertEqual(len(next(iter(refs.values()))["appearances"]), 1)


class TopFiveEvidenceAuditTests(unittest.TestCase):
    @staticmethod
    def reference_fixture():
        from jra_opponent_tracker import audit_top_five_followups
        field = []
        for position in range(1, 7):
            field.append({
                "finish": str(position),
                "horse_name": f"Horse{position}",
                "career_tracking_status": (
                    "found" if position <= 3 else "no_later_start_in_profile_history"
                ),
                "reference_race_verified_in_profile": True,
                "next_starts": (
                    [{
                        "date": "2026-02-01",
                        "race_summary": "2026年2月1日 東京 2勝クラス",
                        "result_summary": "2着",
                        "race_result_url": f"https://jra.test/followup/{position}/1",
                        "jra_profile_history_verified": True,
                    }]
                    if position <= 3 else []
                ),
            })
        return {
            "race_summary": "2026年1月1日 中山 1勝クラス",
            "race_date": "2026-01-01",
            "target_date_cutoff": "2026-12-01",
            "field": field,
            "top5_followup": [dict(row) for row in field[:5]],
        }

    def test_complete_top_five_and_confirmed_no_later_starts_pass(self):
        from jra_opponent_tracker import audit_top_five_followups
        audit = audit_top_five_followups([self.reference_fixture()])
        self.assertEqual(audit["expected_entries"], 5)
        self.assertEqual(audit["entries"], 5)
        self.assertEqual(audit["entries_with_later_starts"], 3)
        self.assertEqual(audit["later_start_records"], 3)
        self.assertEqual(audit["status_counts"]["found"], 3)
        self.assertEqual(audit["status_counts"]["no_later_start_in_profile_history"], 2)
        self.assertEqual(audit["errors"], [])

    def test_each_top_five_followup_requires_result_enrichment_when_profile_data_is_unscoreable(self):
        from jra_opponent_tracker import audit_top_five_followups
        for position in range(1, 6):
            with self.subTest(position=position):
                reference = self.reference_fixture()
                row = reference["top5_followup"][position - 1]
                row["career_tracking_status"] = "found"
                row["next_starts"] = [{
                    "date": "2026-02-01",
                    "race_summary": "2026年2月1日 東京",
                    "result_summary": "2着",
                    "race_result_url": f"https://jra.test/unscored/{position}",
                    "jra_profile_history_verified": True,
                }]
                audit = audit_top_five_followups([reference])
                self.assertIn(
                    "followup_result_enrichment_incomplete",
                    [row["error"] for row in audit["errors"]],
                )
    def test_each_of_the_five_finishing_positions_is_required(self):
        from jra_opponent_tracker import audit_top_five_followups
        for position in range(1, 6):
            with self.subTest(missing_position=position):
                reference = self.reference_fixture()
                reference["top5_followup"] = [
                    row for row in reference["top5_followup"]
                    if row["finish"] != str(position)
                ]
                audit = audit_top_five_followups([reference])
                self.assertIn("top5_roster_mismatch", [x["error"] for x in audit["errors"]])

    def test_each_of_the_five_positions_requires_a_verified_profile_reference(self):
        from jra_opponent_tracker import audit_top_five_followups
        for position in range(1, 6):
            with self.subTest(position=position):
                reference = self.reference_fixture()
                reference["top5_followup"][position - 1]["reference_race_verified_in_profile"] = False
                audit = audit_top_five_followups([reference])
                self.assertIn(
                    "reference_race_not_verified_in_profile",
                    [x["error"] for x in audit["errors"]],
                )

    def test_each_of_the_five_positions_rejects_incomplete_profile_status(self):
        from jra_opponent_tracker import audit_top_five_followups
        for position in range(1, 6):
            with self.subTest(position=position):
                reference = self.reference_fixture()
                reference["top5_followup"][position - 1]["career_tracking_status"] = "profile_fetch_failed"
                audit = audit_top_five_followups([reference])
                self.assertIn(
                    "followup_profile_status_incomplete",
                    [x["error"] for x in audit["errors"]],
                )

    def test_found_status_must_have_at_least_one_later_start(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        reference["top5_followup"][0]["next_starts"] = []
        audit = audit_top_five_followups([reference])
        self.assertIn("found_status_without_later_starts", [x["error"] for x in audit["errors"]])

    def test_confirmed_no_later_start_must_not_contain_followup_records(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        reference["top5_followup"][3]["next_starts"] = [{
            "date": "2026-02-01",
            "race_result_url": "https://jra.test/followup/4/1",
            "jra_profile_history_verified": True,
        }]
        audit = audit_top_five_followups([reference])
        self.assertIn("no_later_start_status_has_records", [x["error"] for x in audit["errors"]])

    def test_every_followup_record_requires_verified_jra_profile_source(self):
        from jra_opponent_tracker import audit_top_five_followups
        for position in range(1, 4):
            with self.subTest(position=position):
                reference = self.reference_fixture()
                reference["top5_followup"][position - 1]["next_starts"][0]["jra_profile_history_verified"] = False
                audit = audit_top_five_followups([reference])
                self.assertIn(
                    "followup_source_not_jra_profile_verified",
                    [x["error"] for x in audit["errors"]],
                )

    def test_followup_records_before_reference_or_on_reference_day_are_rejected(self):
        from jra_opponent_tracker import audit_top_five_followups
        for value in ("2025-12-31", "2026-01-01"):
            with self.subTest(date=value):
                reference = self.reference_fixture()
                reference["top5_followup"][0]["next_starts"][0]["date"] = value
                audit = audit_top_five_followups([reference])
                self.assertIn(
                    "followup_date_outside_allowed_window",
                    [x["error"] for x in audit["errors"]],
                )

    def test_followup_records_on_or_after_target_cutoff_are_rejected(self):
        from jra_opponent_tracker import audit_top_five_followups
        for value in ("2026-12-01", "2026-12-02"):
            with self.subTest(date=value):
                reference = self.reference_fixture()
                reference["top5_followup"][0]["next_starts"][0]["date"] = value
                audit = audit_top_five_followups([reference])
                self.assertIn(
                    "followup_date_outside_allowed_window",
                    [x["error"] for x in audit["errors"]],
                )

    def test_duplicate_followup_race_is_rejected(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        duplicate = dict(reference["top5_followup"][0]["next_starts"][0])
        reference["top5_followup"][0]["next_starts"].append(duplicate)
        audit = audit_top_five_followups([reference])
        self.assertIn("duplicate_followup_race", [x["error"] for x in audit["errors"]])

    def test_followup_records_must_be_in_chronological_order(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        starts = reference["top5_followup"][0]["next_starts"]
        starts.extend([
            {
                "date": "2026-04-01",
                "race_result_url": "https://jra.test/followup/later",
                "jra_profile_history_verified": True,
            },
            {
                "date": "2026-03-01",
                "race_result_url": "https://jra.test/followup/earlier",
                "jra_profile_history_verified": True,
            },
        ])
        audit = audit_top_five_followups([reference])
        self.assertIn("followup_dates_not_ascending", [x["error"] for x in audit["errors"]])

    def test_top_five_list_cannot_include_sixth_place_as_a_top_five_finisher(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        reference["top5_followup"].append(dict(reference["field"][5]))
        audit = audit_top_five_followups([reference])
        self.assertIn("top5_roster_mismatch", [x["error"] for x in audit["errors"]])

    def test_additional_relevant_midpack_is_not_counted_as_a_top_five_finisher(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        reference["relevant_4_5_followup"] = [dict(reference["field"][5])]
        audit = audit_top_five_followups([reference])
        self.assertEqual(audit["expected_entries"], 5)
        self.assertEqual(audit["entries"], 5)
        self.assertEqual(audit["errors"], [])

    def test_duplicate_top_five_identity_is_rejected(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        reference["top5_followup"][4]["horse_name"] = "Horse4"
        audit = audit_top_five_followups([reference])
        self.assertIn("top5_roster_mismatch", [x["error"] for x in audit["errors"]])

    def test_multiple_reference_races_are_audited_and_aggregated(self):
        from jra_opponent_tracker import audit_top_five_followups
        first = self.reference_fixture()
        second = self.reference_fixture()
        second["race_summary"] = "2026年1月8日 中山 2勝クラス"
        second["race_date"] = "2026-01-08"
        second["target_date_cutoff"] = "2026-12-08"
        audit = audit_top_five_followups([first, second])
        self.assertEqual(audit["expected_entries"], 10)
        self.assertEqual(audit["entries"], 10)
        self.assertEqual(audit["later_start_records"], 6)
        self.assertEqual(audit["errors"], [])


    def test_top_five_audit_stress_matrix_runs_50_valid_and_50_invalid_cases(self):
        import random
        from jra_opponent_tracker import audit_top_five_followups

        rng = random.Random(20261228)
        valid_cases = 0
        invalid_cases = 0
        for case in range(50):
            field = []
            top5 = []
            for position in range(1, 6):
                starts = []
                status = "no_later_start_in_profile_history"
                if (case + position) % 2:
                    status = "found"
                    starts = [{
                        "date": f"2026-02-{(case % 20) + 1:02d}",
                        "race_summary": f"2026年2月{(case % 20) + 1}日 東京 2勝クラス",
                        "result_summary": "2着",
                        "race_result_url": f"https://jra.test/stress/{case}/{position}",
                        "jra_profile_history_verified": True,
                    }]
                row = {
                    "finish": str(position),
                    "horse_name": f"Case{case}Horse{position}",
                    "career_tracking_status": status,
                    "reference_race_verified_in_profile": True,
                    "next_starts": starts,
                }
                field.append(row)
                top5.append(dict(row))
            field.append({
                "finish": "6",
                "horse_name": f"Case{case}Horse6",
                "career_tracking_status": "not_priority",
                "reference_race_verified_in_profile": True,
                "next_starts": [],
            })
            rng.shuffle(field)
            rng.shuffle(top5)
            reference = {
                "race_summary": f"2026年1月1日 中山 Case{case}",
                "race_date": "2026-01-01",
                "target_date_cutoff": "2026-12-01",
                "field": field,
                "top5_followup": top5,
            }
            audit = audit_top_five_followups([reference])
            self.assertEqual(audit["errors"], [], f"valid case {case}: {audit['errors']}")
            valid_cases += 1

            broken = {
                **reference,
                "field": [dict(row) for row in field],
                "top5_followup": [dict(row) for row in top5],
            }
            victim = broken["top5_followup"][case % 5]
            victim["career_tracking_status"] = "profile_fetch_failed"
            bad_audit = audit_top_five_followups([broken])
            self.assertIn(
                "followup_profile_status_incomplete",
                [row["error"] for row in bad_audit["errors"]],
                f"invalid case {case} was not rejected",
            )
            invalid_cases += 1

        self.assertEqual(valid_cases, 50)
        self.assertEqual(invalid_cases, 50)



if __name__ == "__main__":
    unittest.main()
(self):
        from jra_opponent_tracker import audit_top_five_followups
        for position in range(1, 6):
            with self.subTest(missing_position=position):
                reference = self.reference_fixture()
                reference["top5_followup"] = [
                    row for row in reference["top5_followup"]
                    if row["finish"] != str(position)
                ]
                audit = audit_top_five_followups([reference])
                self.assertIn("top5_roster_mismatch", [x["error"] for x in audit["errors"]])

    def test_each_of_the_five_positions_requires_a_verified_profile_reference(self):
        from jra_opponent_tracker import audit_top_five_followups
        for position in range(1, 6):
            with self.subTest(position=position):
                reference = self.reference_fixture()
                reference["top5_followup"][position - 1]["reference_race_verified_in_profile"] = False
                audit = audit_top_five_followups([reference])
                self.assertIn(
                    "reference_race_not_verified_in_profile",
                    [x["error"] for x in audit["errors"]],
                )

    def test_each_of_the_five_positions_rejects_incomplete_profile_status(self):
        from jra_opponent_tracker import audit_top_five_followups
        for position in range(1, 6):
            with self.subTest(position=position):
                reference = self.reference_fixture()
                reference["top5_followup"][position - 1]["career_tracking_status"] = "profile_fetch_failed"
                audit = audit_top_five_followups([reference])
                self.assertIn(
                    "followup_profile_status_incomplete",
                    [x["error"] for x in audit["errors"]],
                )

    def test_found_status_must_have_at_least_one_later_start(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        reference["top5_followup"][0]["next_starts"] = []
        audit = audit_top_five_followups([reference])
        self.assertIn("found_status_without_later_starts", [x["error"] for x in audit["errors"]])

    def test_confirmed_no_later_start_must_not_contain_followup_records(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        reference["top5_followup"][3]["next_starts"] = [{
            "date": "2026-02-01",
            "race_result_url": "https://jra.test/followup/4/1",
            "jra_profile_history_verified": True,
        }]
        audit = audit_top_five_followups([reference])
        self.assertIn("no_later_start_status_has_records", [x["error"] for x in audit["errors"]])

    def test_every_followup_record_requires_verified_jra_profile_source(self):
        from jra_opponent_tracker import audit_top_five_followups
        for position in range(1, 4):
            with self.subTest(position=position):
                reference = self.reference_fixture()
                reference["top5_followup"][position - 1]["next_starts"][0]["jra_profile_history_verified"] = False
                audit = audit_top_five_followups([reference])
                self.assertIn(
                    "followup_source_not_jra_profile_verified",
                    [x["error"] for x in audit["errors"]],
                )

    def test_followup_records_before_reference_or_on_reference_day_are_rejected(self):
        from jra_opponent_tracker import audit_top_five_followups
        for value in ("2025-12-31", "2026-01-01"):
            with self.subTest(date=value):
                reference = self.reference_fixture()
                reference["top5_followup"][0]["next_starts"][0]["date"] = value
                audit = audit_top_five_followups([reference])
                self.assertIn(
                    "followup_date_outside_allowed_window",
                    [x["error"] for x in audit["errors"]],
                )

    def test_followup_records_on_or_after_target_cutoff_are_rejected(self):
        from jra_opponent_tracker import audit_top_five_followups
        for value in ("2026-12-01", "2026-12-02"):
            with self.subTest(date=value):
                reference = self.reference_fixture()
                reference["top5_followup"][0]["next_starts"][0]["date"] = value
                audit = audit_top_five_followups([reference])
                self.assertIn(
                    "followup_date_outside_allowed_window",
                    [x["error"] for x in audit["errors"]],
                )

    def test_duplicate_followup_race_is_rejected(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        duplicate = dict(reference["top5_followup"][0]["next_starts"][0])
        reference["top5_followup"][0]["next_starts"].append(duplicate)
        audit = audit_top_five_followups([reference])
        self.assertIn("duplicate_followup_race", [x["error"] for x in audit["errors"]])

    def test_followup_records_must_be_in_chronological_order(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        starts = reference["top5_followup"][0]["next_starts"]
        starts.extend([
            {
                "date": "2026-04-01",
                "race_result_url": "https://jra.test/followup/later",
                "jra_profile_history_verified": True,
            },
            {
                "date": "2026-03-01",
                "race_result_url": "https://jra.test/followup/earlier",
                "jra_profile_history_verified": True,
            },
        ])
        audit = audit_top_five_followups([reference])
        self.assertIn("followup_dates_not_ascending", [x["error"] for x in audit["errors"]])

    def test_top_five_list_cannot_include_sixth_place_as_a_top_five_finisher(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        reference["top5_followup"].append(dict(reference["field"][5]))
        audit = audit_top_five_followups([reference])
        self.assertIn("top5_roster_mismatch", [x["error"] for x in audit["errors"]])

    def test_additional_relevant_midpack_is_not_counted_as_a_top_five_finisher(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        reference["relevant_4_5_followup"] = [dict(reference["field"][5])]
        audit = audit_top_five_followups([reference])
        self.assertEqual(audit["expected_entries"], 5)
        self.assertEqual(audit["entries"], 5)
        self.assertEqual(audit["errors"], [])

    def test_duplicate_top_five_identity_is_rejected(self):
        from jra_opponent_tracker import audit_top_five_followups
        reference = self.reference_fixture()
        reference["top5_followup"][4]["horse_name"] = "Horse4"
        audit = audit_top_five_followups([reference])
        self.assertIn("top5_roster_mismatch", [x["error"] for x in audit["errors"]])

    def test_multiple_reference_races_are_audited_and_aggregated(self):
        from jra_opponent_tracker import audit_top_five_followups
        first = self.reference_fixture()
        second = self.reference_fixture()
        second["race_summary"] = "2026年1月8日 中山 2勝クラス"
        second["race_date"] = "2026-01-08"
        second["target_date_cutoff"] = "2026-12-08"
        audit = audit_top_five_followups([first, second])
        self.assertEqual(audit["expected_entries"], 10)
        self.assertEqual(audit["entries"], 10)
        self.assertEqual(audit["later_start_records"], 6)
        self.assertEqual(audit["errors"], [])


    def test_top_five_audit_stress_matrix_runs_50_valid_and_50_invalid_cases(self):
        import random
        from jra_opponent_tracker import audit_top_five_followups

        rng = random.Random(20261228)
        valid_cases = 0
        invalid_cases = 0
        for case in range(50):
            field = []
            top5 = []
            for position in range(1, 6):
                starts = []
                status = "no_later_start_in_profile_history"
                if (case + position) % 2:
                    status = "found"
                    starts = [{
                        "date": f"2026-02-{(case % 20) + 1:02d}",
                        "race_summary": f"2026年2月{(case % 20) + 1}日 東京 2勝クラス",
                        "result_summary": "2着",
                        "race_result_url": f"https://jra.test/stress/{case}/{position}",
                        "jra_profile_history_verified": True,
                    }]
                row = {
                    "finish": str(position),
                    "horse_name": f"Case{case}Horse{position}",
                    "career_tracking_status": status,
                    "reference_race_verified_in_profile": True,
                    "next_starts": starts,
                }
                field.append(row)
                top5.append(dict(row))
            field.append({
                "finish": "6",
                "horse_name": f"Case{case}Horse6",
                "career_tracking_status": "not_priority",
                "reference_race_verified_in_profile": True,
                "next_starts": [],
            })
            rng.shuffle(field)
            rng.shuffle(top5)
            reference = {
                "race_summary": f"2026年1月1日 中山 Case{case}",
                "race_date": "2026-01-01",
                "target_date_cutoff": "2026-12-01",
                "field": field,
                "top5_followup": top5,
            }
            audit = audit_top_five_followups([reference])
            self.assertEqual(audit["errors"], [], f"valid case {case}: {audit['errors']}")
            valid_cases += 1

            broken = {
                **reference,
                "field": [dict(row) for row in field],
                "top5_followup": [dict(row) for row in top5],
            }
            victim = broken["top5_followup"][case % 5]
            victim["career_tracking_status"] = "profile_fetch_failed"
            bad_audit = audit_top_five_followups([broken])
            self.assertIn(
                "followup_profile_status_incomplete",
                [row["error"] for row in bad_audit["errors"]],
                f"invalid case {case} was not rejected",
            )
            invalid_cases += 1

        self.assertEqual(valid_cases, 50)
        self.assertEqual(invalid_cases, 50)



if __name__ == "__main__":
    unittest.main()
