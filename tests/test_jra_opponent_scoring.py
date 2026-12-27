import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_opponent_scoring as scoring


class OpponentScoringTests(unittest.TestCase):
    def test_direct_head_to_head_counts_only_verified_shared_races(self):
        races = [{
            "race_url": "jra-result-1", "race_summary": "1勝クラス",
            "race_date": "2026-10-01",
            "appearances_in_target_field": [
                {"horse_name": "A", "horse_number": 1},
                {"horse_name": "B", "horse_number": 2},
                {"horse_name": "C", "horse_number": 3},
            ],
            "field": [
                {"horse_name": "A", "finish": "1"},
                {"horse_name": "B", "finish": "3"},
                {"horse_name": "C", "finish": "2"},
            ],
        }, {
            "race_url": "jra-result-2", "race_summary": "G3",
            "race_date": "2026-11-01",
            "appearances_in_target_field": [
                {"horse_name": "A", "horse_number": 1},
                {"horse_name": "B", "horse_number": 2},
            ],
            "field": [
                {"horse_name": "A", "finish": "4"},
                {"horse_name": "B", "finish": "2"},
            ],
        }]
        result = scoring.direct_head_to_head(races)
        a = result[("1", "A")]
        b = result[("2", "B")]
        self.assertEqual(a["direct_head_to_head_count"], 3)
        self.assertEqual(a["direct_head_to_head_wins"], 2)
        self.assertEqual(a["direct_head_to_head_losses"], 1)
        self.assertAlmostEqual(a["direct_head_to_head_score"], 66.7, places=1)
        self.assertEqual(b["direct_head_to_head_wins"], 1)
        self.assertEqual(b["direct_head_to_head_losses"], 2)
        self.assertAlmostEqual(b["direct_head_to_head_score"], 33.3, places=1)
        self.assertEqual(a["direct_opponent_count"], 2)

    def test_unique_name_join_normalizes_unicode_and_rejects_ambiguous_rows(self):
        matched = scoring.unique_name_match(
            [{"horse_name": "ＡＢＣ 　ホース", "finish": "1"}], "ABC ホース"
        )
        self.assertEqual(matched["finish"], "1")
        self.assertIsNone(scoring.unique_name_match(
            [{"horse_name": "同名"}, {"horse_name": "同名"}], "同名"
        ))

    def test_direct_head_to_head_matches_normalized_official_horse_names(self):
        result = scoring.direct_head_to_head([{
            "race_url": "jra-result-normalized",
            "appearances_in_target_field": [
                {"horse_name": "ABC ホース", "horse_number": 1},
                {"horse_name": "ＢＢＢ号", "horse_number": 2},
            ],
            "field": [
                {"horse_name": "ＡＢＣ 　ホース", "finish": "1"},
                {"horse_name": "ＢＢＢ号", "finish": "2"},
            ],
        }])
        self.assertEqual(result[("1", "ABC ホース")]["direct_head_to_head_wins"], 1)
        self.assertEqual(result[("2", "ＢＢＢ号")]["direct_head_to_head_losses"], 1)

    def test_grade_parser(self):
        self.assertEqual(scoring.class_tier("2026年 ローズステークス GⅡ"), "G2")
        self.assertEqual(scoring.class_tier("秋華賞（GⅠ）"), "G1")
        self.assertEqual(scoring.class_tier("GⅢ"), "G3")
        self.assertEqual(scoring.class_tier("2026年9月13日 阪神 ローズS 芝1800"), "G2")
        self.assertEqual(scoring.class_tier("2026年10月 秋華賞 芝2000"), "G1")
        self.assertEqual(scoring.class_tier("2026年 2勝ク 芝1600"), "2WIN")
        self.assertEqual(scoring.class_tier("2026年12月20日 中山 チバテレ杯 芝2000"), "2WIN")
        self.assertEqual(scoring.class_tier("2026年8月30日 札幌 日高S 芝1500"), "3WIN")
        self.assertEqual(scoring.class_tier("3勝クラス"), "3WIN")

    def test_truncated_jra_race_names_keep_their_official_class(self):
        expected = {
            "ダイヤモンド": "G3",
            "小倉牝馬S": "G3",
            "クイーンS": "G3",
            "ラジNIK賞": "G3",
            "サウジRC": "G3",
            "フローラS": "G2",
            "アイルランド": "G2",
            "東スポ2歳S": "G2",
            "デイリー2S": "G2",
            "スイートピー": "LISTED",
            "まほろばS": "LISTED",
            "東風S": "LISTED",
            "アンドロメダ": "LISTED",
            "朱鷺S": "LISTED",
            "福島民友C": "LISTED",
            "コスモス賞": "OPEN",
            "昇竜S": "OPEN",
            "三河S": "3WIN",
            "ポプラS": "3WIN",
            "駒場特別": "2WIN",
        }
        for name, tier in expected.items():
            with self.subTest(name=name):
                self.assertEqual(scoring.class_tier(name), tier)

    def test_official_debut_race_page_metadata_and_times_are_enough_to_score_reference_race(self):
        # Regression: profile history supplied only a date, while the official
        # result page had the debut class and all top-three times. Those fields
        # must survive collection so a 2yo opponent score is not dropped.
        race = {
            "race_summary": (
                "2026年11月29日 東京6レース メイクデビュー東京 "
                "2歳 新馬 コース1600メートル 芝・左"
            ),
            "field": [
                {"finish": "1", "horse_name": "A", "result_detail": "1:34.7 () / 33.9"},
                {"finish": "2", "horse_name": "B", "result_detail": "1:35.3 (３ 1/2) / 34.1"},
                {"finish": "3", "horse_name": "C", "result_detail": "1:36.0 (４) / 35.0"},
                {"finish": "4", "horse_name": "D", "result_detail": "1:36.2 (１ 1/2) / 34.4"},
            ],
            "top3_followup": [
                {"finish": "1", "horse_name": "A", "next_starts": []},
                {"finish": "2", "horse_name": "B", "next_starts": []},
                {"finish": "3", "horse_name": "C", "next_starts": []},
            ],
        }
        scored = scoring.score_reference_race(race)
        self.assertEqual(scored["grade_tier"], "DEBUT")
        self.assertEqual(scored["component_raw_scores"]["race_grade"], 42.0)
        self.assertEqual(scored["component_raw_scores"]["race_content"], 40.0)
        self.assertIsNotNone(scored["strength_score"])
        self.assertEqual(scored["evidence_coverage"]["weighted_component_coverage"], 0.25)
        # Missing 20% field-pre-race evidence is omitted; verified components are re-normalized.
        self.assertEqual(scored["strength_score"], 41.2)

    def test_later_g1_win_is_major_evidence(self):
        win = {"race_summary": "秋華賞 GⅠ", "result_summary": "1着"}
        fourth = {"race_summary": "秋華賞 GⅠ", "result_summary": "4着"}
        self.assertEqual(scoring.performance_points(win), 100.0)
        self.assertEqual(scoring.performance_points(fourth), 91.0)
        self.assertGreater(scoring.performance_points(win), scoring.performance_points(fourth))


    def test_grade_token_after_japanese_race_name_is_recognized(self):
        self.assertEqual(scoring.class_tier("秋華賞 G1"), "G1")
        self.assertEqual(
            scoring.performance_points({"race_summary":"秋華賞 G1","result_summary":"1着"}),
            100.0,
        )

    def test_official_followup_race_header_supplies_class_for_next_start(self):
        points = scoring.performance_points({
            "race_summary": "2026年12月5日(土曜) 5回阪神1日 8R さざんか賞 2歳 1勝クラス コース1200m 芝・右",
            "result_summary": "5着 1:09.6 / 34.4",
        })
        self.assertEqual(points, 41.0)

    def test_verified_nonfinish_is_not_treated_as_unreadable_fallback(self):
        points, chosen, basis = scoring.next_start_performance([
            {"date": "2026-08-15", "race_summary": "2歳オープン",
             "result_summary": "中止着 ウインワーグナー"},
            {"date": "2026-09-12", "race_summary": "2歳未勝利",
             "result_summary": "1着 1:35.0"},
        ])
        self.assertIsNone(points)
        self.assertEqual(chosen["date"], "2026-08-15")
        self.assertEqual(basis, "next_start_nonfinish")

    def test_verified_nonfinish_is_kept_when_next_next_is_fallback(self):
        points, chosen, basis = scoring.next_start_performance([
            {"date": "2026-08-15", "race_summary": "unknown class",
             "result_summary": "3着 1:35.0"},
            {"date": "2026-09-12", "race_summary": "2歳未勝利",
             "result_summary": "中止着"},
        ])
        self.assertIsNone(points)
        self.assertEqual(chosen["date"], "2026-09-12")
        self.assertEqual(basis, "next_next_nonfinish_fallback")

    def test_excluded_next_record_is_skipped_as_not_a_start(self):
        points, chosen, basis = scoring.next_start_performance([
            {"date": "2026-08-15", "race_summary": "2歳未勝利",
             "result_summary": "除外"},
            {"date": "2026-09-12", "race_summary": "2歳未勝利",
             "result_summary": "1着 1:35.0"},
        ])
        self.assertIsNotNone(points)
        self.assertEqual(chosen["date"], "2026-09-12")
        self.assertEqual(basis, "next_start")

    def test_next_start_is_prioritized_and_next_next_is_fallback_only(self):
        immediate = {
            "date": "2026-10-01",
            "race_summary": "1勝クラス",
            "result_summary": "5着",
        }
        next_next = {
            "date": "2026-10-15",
            "race_summary": "GⅠ 秋華賞",
            "result_summary": "1着",
        }
        points, used, basis = scoring.next_start_performance([next_next, immediate])
        self.assertEqual(basis, "next_start")
        self.assertEqual(used, immediate)
        self.assertEqual(points, scoring.performance_points(immediate))

        unreadable = {
            "date": "2026-10-01",
            "race_summary": "地方交流競走",
            "result_summary": "1着",
        }
        points, used, basis = scoring.next_start_performance([unreadable, next_next])
        self.assertEqual(basis, "next_next_fallback")
        self.assertEqual(used, next_next)
        self.assertEqual(points, 100.0)


    def test_immediate_next_start_changes_race_score(self):
        base = {
            "race_summary": "ローズステークス GⅡ",
            "field": [
                {"finish": "1", "horse_name": "A", "prior_races": [
                    {"race_summary": "GⅢ", "result_summary": "2着"}],
                 "result_detail": "A 1:34.0 / 34.0"},
                {"finish": "2", "horse_name": "B", "prior_races": [
                    {"race_summary": "GⅢ", "result_summary": "2着"}],
                 "result_detail": "B 1:34.1 / 34.0"},
                {"finish": "3", "horse_name": "C", "prior_races": [
                    {"race_summary": "GⅢ", "result_summary": "2着"}],
                 "result_detail": "C 1:34.3 / 34.1"},
                {"finish": "4", "horse_name": "D", "prior_races": [
                    {"race_summary": "GⅢ", "result_summary": "2着"}]},
            ],
            "top3_followup": [
                {"finish": "1", "horse_name": "A", "next_starts": [
                    {"date": "2026-10-18", "race_summary": "秋華賞 GⅠ", "result_summary": "1着"}]},
                {"finish": "2", "horse_name": "B", "next_starts": []},
                {"finish": "3", "horse_name": "C", "next_starts": []},
            ],
        }
        with_star = scoring.score_reference_race(base)
        base["top3_followup"][0]["next_starts"] = []
        without_star = scoring.score_reference_race(base)
        self.assertGreater(with_star["strength_score"], without_star["strength_score"])

    def test_single_top_finisher_g1_win_is_counted_with_low_coverage(self):
        race = {
            "race_summary": "ローズS GⅡ",
            "field": [
                {"finish":"1","horse_name":"モンローウォーク","prior_races":[]},
                {"finish":"2","horse_name":"2着馬","prior_races":[]},
                {"finish":"3","horse_name":"3着馬","prior_races":[]},
            ],
            "top3_followup": [
                {"finish":"1","horse_name":"モンローウォーク","next_starts":[
                    {"date":"2026-10-18","race_summary":"秋華賞 GⅠ","result_summary":"1着"}]},
                {"finish":"2","horse_name":"2着馬","next_starts":[]},
                {"finish":"3","horse_name":"3着馬","next_starts":[]},
            ],
        }
        result = scoring.score_reference_race(race)
        self.assertAlmostEqual(result["strength_score"],95.5)
        self.assertEqual(result["score_confidence"],"低")
        self.assertAlmostEqual(result["evidence_coverage"]["top3_career"],1/3,places=2)
        self.assertEqual(result["top3_career_evidence"][0]["followup_result"]["race_summary"],"秋華賞 GⅠ")

    def test_relevant_fourth_and_fifth_later_success_affects_race_score(self):
        race = {
            "race_summary": "1勝クラス",
            "field": [
                {"finish": "1", "horse_name": "A", "prior_races": []},
                {"finish": "2", "horse_name": "B", "prior_races": []},
                {"finish": "3", "horse_name": "C", "prior_races": []},
                {"finish": "4", "horse_name": "D", "prior_races": [],
                 "next_starts": [
                     {"race_summary": "GⅡ", "result_summary": "1着"}]},
                {"finish": "5", "horse_name": "E", "prior_races": [],
                 "subsequent_career_results": [
                     {"race_summary": "GⅢ", "result_summary": "2着"}]},
            ],
            "top3_followup": [
                {"finish": "1", "horse_name": "A", "next_starts": []},
                {"finish": "2", "horse_name": "B", "next_starts": []},
                {"finish": "3", "horse_name": "C", "subsequent_career_results": []},
            ],
        }
        score = scoring.score_reference_race(race)
        self.assertGreater(score["component_raw_scores"]["relevant_4_5_later_achievements"], 50)

    def test_grade_is_not_an_automatic_winner(self):
        g1 = {
            "race_summary": "GⅠ",
            "field": [{"finish": str(i), "horse_name": str(i), "prior_races": []}
                      for i in range(1, 9)],
            "top3_followup": [{"finish": str(i), "horse_name": str(i),
                              "next_starts": []} for i in range(1, 4)],
        }
        quality_conditions = {
            "race_summary": "3勝クラス",
            "field": [{"finish": str(i), "horse_name": str(i),
                       "prior_races": [{"race_summary": "GⅠ", "result_summary": "2着"}]}
                      for i in range(1, 9)],
            "top3_followup": [{"finish": str(i), "horse_name": str(i),
                              "next_starts": [
                                  {"race_summary": "GⅠ", "result_summary": "1着"}]}
                              for i in range(1, 4)],
        }
        self.assertIsNone(scoring.score_reference_race(g1)["strength_score"])
        self.assertAlmostEqual(scoring.score_reference_race(quality_conditions)["strength_score"], 91.4)


    def test_result_time_spread_is_used_for_race_content(self):
        race = {
            "race_summary": "1勝クラス",
            "field": [
                {"finish": "1", "horse_name": "A", "result_detail": "A 1:34.0 / 34.0"},
                {"finish": "2", "horse_name": "B", "result_detail": "B 1:34.1 (クビ) / 34.0"},
                {"finish": "3", "horse_name": "C", "result_detail": "C 1:34.3 (１ 1/4) / 34.1"},
            ],
            "top3_followup": [],
        }
        points, evidence = scoring.race_content_points(race)
        self.assertGreater(points, 50)
        self.assertEqual(evidence[0]["kind"], "top3_time_spread_seconds")
        race["field"][2]["result_detail"] = "C 1:34.7 (１ 1/4) / 34.1"
        points_at_boundary, _ = scoring.race_content_points(race)
        self.assertEqual(points_at_boundary, 55.0)


    def test_field_pre_race_ability_uses_latest_four_average_with_peak_support(self):
        race = {
            "race_summary": "1勝クラス",
            "field": [{
                "finish": "1",
                "horse_name": "A",
                "prior_races": [
                    {"race_summary": "GⅠ", "result_summary": "1着"},
                    {"race_summary": "1勝クラス", "result_summary": "10着"},
                    {"race_summary": "1勝クラス", "result_summary": "9着"},
                    {"race_summary": "1勝クラス", "result_summary": "8着"},
                    {"race_summary": "GⅠ", "result_summary": "1着"},
                ],
            }],
            "top3_followup": [],
        }
        result = scoring.score_reference_race(race)
        evidence = result["field_pre_race_evidence"][0]
        self.assertEqual(evidence["prior_form_races_used"], 4)
        self.assertEqual(evidence["prior_form_peak_points"], 100.0)
        self.assertLess(
            evidence["prior_form_composite_points"],
            evidence["prior_form_peak_points"],
        )
        self.assertEqual(evidence["prior_race_count"], 4)



    def test_verified_no_prior_starts_are_not_applicable_not_missing_field_evidence(self):
        race = {
            "race_summary": "2026年9月6日 中京 2歳新馬",
            "field": [
                {"finish": "1", "horse_name": "A", "prior_races": [],
                 "reference_race_verified_in_profile": True},
                {"finish": "2", "horse_name": "B", "prior_races": [],
                 "reference_race_verified_in_profile": True},
            ],
            "top3_followup": [],
        }
        result = scoring.score_reference_race(race)
        self.assertEqual(result["field_pre_race_history_status"], "not_applicable_no_prior_starts")
        self.assertEqual(result["not_applicable_component_weight"], 0.4)
        self.assertEqual(
            result["verified_component_weight"],
            result["available_component_weight"],
        )



    def test_verified_no_later_start_counts_as_complete_followup_coverage(self):
        valid_first = {
            "race_summary": "2026年11月1日 京都 2歳未勝利",
            "result_summary": "1着 1:12.0",
        }
        valid_second = {
            "race_summary": "2026年11月8日 京都 2歳未勝利",
            "result_summary": "2着 1:12.1",
        }
        race = {
            "race_summary": "2026年10月18日 京都 2歳未勝利",
            "field": [
                {"finish": "1", "horse_name": "A", "prior_races": [],
                 "reference_race_verified_in_profile": True},
                {"finish": "2", "horse_name": "B", "prior_races": [],
                 "reference_race_verified_in_profile": True},
                {"finish": "3", "horse_name": "C", "prior_races": [],
                 "reference_race_verified_in_profile": True},
                {"finish": "4", "horse_name": "D", "prior_races": [],
                 "reference_race_verified_in_profile": True,
                 "followup_relevant": True,
                 "career_tracking_status": "no_later_start_in_profile_history",
                 "next_starts": []},
                {"finish": "5", "horse_name": "E", "prior_races": [],
                 "reference_race_verified_in_profile": True,
                 "followup_relevant": True,
                 "career_tracking_status": "no_later_start_in_profile_history",
                 "next_starts": []},
            ],
            "top3_followup": [
                {"finish": "1", "horse_name": "A", "next_start_status": "found",
                 "next_starts": [valid_first]},
                {"finish": "2", "horse_name": "B",
                 "next_start_status": "no_later_start_in_profile_history",
                 "next_starts": []},
                {"finish": "3", "horse_name": "C", "next_start_status": "found",
                 "next_starts": [valid_second]},
            ],
        }
        result = scoring.score_reference_race(race)
        self.assertEqual(result["evidence_coverage"]["top3_career"], 1.0)
        self.assertEqual(result["evidence_coverage"]["top3_career_status"], "complete")
        self.assertEqual(result["evidence_coverage"]["relevant_4_5_career"], 1.0)
        self.assertEqual(result["evidence_coverage"]["relevant_4_5_career_status"], "complete")
        self.assertEqual(result["not_applicable_component_weight"], 0.4)



    def test_all_verified_unscorable_top3_followups_are_not_applicable(self):
        race = {
            "race_summary": "2026年11月22日 京都 2歳未勝利",
            "field": [
                {"finish": "1", "horse_name": "A", "prior_races": [],
                 "reference_race_verified_in_profile": True},
                {"finish": "2", "horse_name": "B", "prior_races": [],
                 "reference_race_verified_in_profile": True},
                {"finish": "3", "horse_name": "C", "prior_races": [],
                 "reference_race_verified_in_profile": True},
                {"finish": "4", "horse_name": "D", "prior_races": [],
                 "reference_race_verified_in_profile": True,
                 "followup_relevant": True,
                 "career_tracking_status": "no_later_start_in_profile_history",
                 "next_starts": []},
                {"finish": "5", "horse_name": "E", "prior_races": [],
                 "reference_race_verified_in_profile": True,
                 "followup_relevant": True,
                 "career_tracking_status": "no_later_start_in_profile_history",
                 "next_starts": []},
            ],
            "top3_followup": [
                {"finish": "1", "horse_name": "A",
                 "next_start_status": "no_later_start_in_profile_history",
                 "next_starts": []},
                {"finish": "2", "horse_name": "B", "next_start_status": "found",
                 "next_starts": [{
                     "race_summary": "2026年11月29日 京都 2歳未勝利",
                     "result_summary": "競走中止",
                 }]},
                {"finish": "3", "horse_name": "C",
                 "next_start_status": "no_later_start_in_profile_history",
                 "next_starts": []},
            ],
        }
        result = scoring.score_reference_race(race)
        self.assertIsNone(result["component_raw_scores"]["top3_later_achievements"])
        self.assertEqual(result["evidence_coverage"]["top3_career"], 1.0)
        self.assertEqual(result["evidence_coverage"]["top3_career_status"], "complete")
        self.assertGreaterEqual(result["not_applicable_component_weight"], 0.55)


    def test_field_pre_race_component_uses_officially_enriched_prior_results(self):
        race = {
            "race_summary": "2026年10月18日 京都 2歳未勝利",
            "field": [
                {
                    "finish": "1",
                    "horse_name": "A",
                    "prior_races": [
                        {
                            "race_summary": "2026年9月20日 阪神 2歳新馬",
                            "result_summary": "1着 1:12.0",
                        }
                    ],
                },
                {
                    "finish": "2",
                    "horse_name": "B",
                    "prior_races": [
                        {
                            "race_summary": "2026年9月21日 阪神 2歳未勝利",
                            "result_summary": "2着 1:12.1",
                        }
                    ],
                },
            ],
            "top3_followup": [],
        }
        result = scoring.score_reference_race(race)
        self.assertIsNotNone(result["component_raw_scores"]["field_pre_race_ability"])
        self.assertEqual(result["evidence_coverage"]["field_prior_history"], 1.0)
        self.assertEqual(len(result["field_pre_race_evidence"]), 2)


    def test_verified_no_prior_starts_are_not_misclassified_as_missing_field_history(self):
        race = {
            "race_summary": "2026年11月15日 東京 メイクデビュー東京 2歳 新馬",
            "field": [
                {"finish": "1", "horse_name": "A", "prior_races": [],
                 "reference_race_verified_in_profile": True},
                {"finish": "2", "horse_name": "B", "prior_races": [],
                 "reference_race_verified_in_profile": True},
            ],
            "top3_followup": [],
        }
        result = scoring.score_reference_race(race)
        self.assertEqual(result["field_pre_race_history_status"], "not_applicable_no_prior_starts")
        self.assertEqual(result["field_pre_race_eligible_horse_count"], 0)
        self.assertEqual(result["field_pre_race_not_applicable_horse_count"], 2)
        self.assertEqual(result["component_coverage"]["field_pre_race_ability"], 0.0)

    def test_verified_no_start_horses_do_not_reduce_applicable_field_prior_coverage(self):
        race = {
            "race_summary": "2026年10月18日 京都 2歳未勝利",
            "field": [
                {"finish": "1", "horse_name": "A", "prior_races": [
                    {"race_summary": "2026年9月20日 阪神 2歳新馬", "result_summary": "1着"}]},
                {"finish": "2", "horse_name": "B", "prior_races": [],
                 "reference_race_verified_in_profile": True},
            ],
            "top3_followup": [],
        }
        result = scoring.score_reference_race(race)
        self.assertEqual(result["field_pre_race_history_status"], "complete")
        self.assertEqual(result["component_coverage"]["field_pre_race_ability"], 1.0)
        self.assertEqual(result["field_pre_race_not_applicable_horse_count"], 1)

    def test_opponent_ranking_uses_average_only_and_preserves_tie_order(self):
        horses = [
            {"horse_name": "A", "opponent_level_average": 47.2, "opponent_level_peak": 47.2},
            {"horse_name": "B", "opponent_level_average": 47.2, "opponent_level_peak": 55.0},
            {"horse_name": "C", "opponent_level_average": 45.0, "opponent_level_peak": 60.0},
        ]
        ranked = scoring.rank_horse_opponent_levels(horses)
        self.assertEqual([row["horse_name"] for row in ranked], ["A", "B", "C"])
        self.assertEqual([row["rank"] for row in ranked], [1, 2, 3])


    def test_expected_reference_denominator_keeps_failed_reference_fetches_visible(self):
        source = {
            "races": [{
                "runners": [{
                    "horse_name": "A",
                    "horse_number": 6,
                    "recent_history": [
                        {"race_result_url": "reference-1"},
                        {"race_result_url": "reference-2"},
                        {"race_result_url": "reference-1"},
                    ],
                }]
            }]
        }
        expected = scoring.expected_reference_urls_by_horse(source)
        self.assertEqual(len(expected[("A", 6)]), 2)
        # One successful scored reference out of two expected references must
        # remain 50% coverage; the failed URL cannot disappear from denominator.
        self.assertEqual(1 / len(expected[("A", 6)]), 0.5)


    def test_expected_reference_counts_deduplicate_jra_host_variants(self):
        cname = "pw01sde1009202604070420260921/4C"
        source = {
            "races": [{
                "runners": [{
                    "horse_name": "A", "horse_number": 1,
                    "recent_history": [
                        {"race_result_url": f"https://www.jra.go.jp/JRADB/accessS.html?CNAME={cname}"},
                        {"race_result_url": f"https://app.jra.jp/JRADB/accessS.html?CNAME={cname}"},
                    ],
                }]
            }]
        }
        expected = scoring.expected_reference_urls_by_horse(source)
        self.assertEqual(len(expected[("A", 1)]), 1)


    def test_best_career_performance_uses_later_peak_not_only_immediate_next_start(self):
        runs = [
            {"date": "2026-10-01", "race_summary": "2歳未勝利",
             "result_summary": "7着"},
            {"date": "2026-10-15", "race_summary": "2歳未勝利",
             "result_summary": "1着"},
            {"date": "2026-11-01", "race_summary": "1勝クラス",
             "result_summary": "2着"},
        ]
        points, run, basis = scoring.best_career_performance(runs)
        self.assertEqual(basis, "best_career_achievement")
        self.assertEqual(run["date"], "2026-11-01")
        self.assertEqual(points, scoring.stage2_performance_points(runs[2]))
        self.assertGreater(points, scoring.performance_points(runs[0]))

    def test_stage2_achievement_scale_recognizes_maiden_and_one_win_success(self):
        maiden_win = scoring.stage2_performance_points({
            "race_summary": "2歳未勝利", "result_summary": "1着"
        })
        one_win_win = scoring.stage2_performance_points({
            "race_summary": "2歳1勝クラス", "result_summary": "1着"
        })
        one_win_third = scoring.stage2_performance_points({
            "race_summary": "2歳1勝クラス", "result_summary": "3着"
        })
        self.assertEqual(maiden_win, 64.0)
        self.assertEqual(one_win_win, 72.0)
        self.assertEqual(one_win_third, 66.0)
        self.assertGreater(one_win_win, maiden_win)

    def test_unified_top_five_feed_all_positions_and_full_later_career_into_numeric_score(self):
        field = [
            {"finish": str(pos), "horse_name": f"Horse{pos}", "prior_races": []}
            for pos in range(1, 6)
        ]
        top5 = []
        for pos in range(1, 6):
            top5.append({
                "finish": str(pos),
                "horse_name": f"Horse{pos}",
                "next_starts": [
                    {"date": "2026-11-01", "race_summary": "GⅠ 秋華賞",
                     "result_summary": "2着"},
                ],
                "career_tracking_status": "found",
            })
        race = {
            "race_summary": "2026年9月 ローズステークス GⅡ",
            "field": field,
            "top5_followup": top5,
            # New-format data must work without either legacy split list.
        }
        result = scoring.score_reference_race(race)
        self.assertEqual(len(result["top3_career_evidence"]), 3)
        self.assertEqual(len(result["relevant_4_5_career_evidence"]), 2)
        self.assertEqual(
            [row["followup_result"]["date"] for row in result["top3_career_evidence"]],
            ["2026-11-01"] * 3,
        )
        self.assertEqual(
            [row["followup_result"]["date"] for row in result["relevant_4_5_career_evidence"]],
            ["2026-11-01"] * 2,
        )
        self.assertEqual(result["evidence_coverage"]["top3_career"], 1.0)
        self.assertEqual(result["evidence_coverage"]["relevant_4_5_career"], 1.0)

    def test_unified_top_five_history_is_merged_when_field_rows_lack_followups(self):
        race = {
            "race_summary": "1勝クラス",
            "field": [
                {"finish": str(pos), "horse_name": f"Horse{pos}", "prior_races": []}
                for pos in range(1, 6)
            ],
            "top5_followup": [{
                "finish": str(pos), "horse_name": f"Horse{pos}",
                "next_starts": [{
                    "date": "2026-11-01", "race_summary": "GⅢ",
                    "result_summary": "1着",
                }],
                "career_tracking_status": "found",
            } for pos in range(1, 6)],
        }
        result = scoring.score_reference_race(race)
        self.assertEqual(
            result["top3_career_evidence"][0]["followup_result"]["race_summary"], "GⅢ"
        )
        self.assertEqual(
            result["relevant_4_5_career_evidence"][0]["followup_result"]["race_summary"], "GⅢ"
        )

    def test_empty_unified_top_five_falls_back_to_legacy_top_three_scoring(self):
        race = {
            "race_summary": "ローズS GⅡ",
            "field": [
                {"finish": "1", "horse_name": "A", "prior_races": []},
                {"finish": "2", "horse_name": "B", "prior_races": []},
                {"finish": "3", "horse_name": "C", "prior_races": []},
            ],
            "top5_followup": [],
            "top3_followup": [{
                "finish": "1", "horse_name": "A",
                "next_starts": [{
                    "date": "2026-11-01", "race_summary": "GⅠ 秋華賞",
                    "result_summary": "1着",
                }],
            }],
        }
        result = scoring.score_reference_race(race)
        self.assertEqual(
            result["top3_career_evidence"][0]["followup_result"]["race_summary"],
            "GⅠ 秋華賞",
        )

    def test_top_three_verified_no_later_start_uses_tracker_career_status(self):
        race = {
            "race_summary": "2歳新馬",
            "field": [
                {"finish": str(pos), "horse_name": f"Horse{pos}", "prior_races": [],
                 "reference_race_verified_in_profile": True}
                for pos in range(1, 4)
            ],
            "top5_followup": [{
                "finish": str(pos), "horse_name": f"Horse{pos}", "next_starts": [],
                "career_tracking_status": "no_later_start_in_profile_history",
            } for pos in range(1, 4)],
        }
        result = scoring.score_reference_race(race)
        self.assertTrue(all(
            row["evidence_status"] == "no_later_start_in_profile_history"
            for row in result["top3_career_evidence"]
        ))
        self.assertEqual(result["evidence_coverage"]["top3_career"], 1.0)


if __name__ == "__main__":
    unittest.main()
