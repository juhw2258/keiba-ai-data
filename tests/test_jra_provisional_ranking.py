import sys
import unittest
import json
import subprocess
import tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import jra_provisional_ranking as ranking
import jra_week_collector as collector
import jra_opponent_scoring as opponent
import jra_opponent_tracker as tracker
from jra_client import parse_race_events

class ProvisionalRankingTests(unittest.TestCase):

    def test_condition_fit_uses_official_result_metadata_not_date_only_profile_history(self):
        history = [{
            "race_summary": "2026年11月29日",
            "result_summary": "東京",
            "race_result_url": "official-result-url",
        }]
        raw_refs = {
            "official-result-url": {
                "race_summary": (
                    "2026年11月29日 東京 天候 晴 芝 重 "
                    "2歳新馬 コース：1,600メートル（芝・左）"
                ),
                "race_title": "メイクデビュー東京",
            }
        }
        enriched = ranking.enrich_condition_history(history, raw_refs)
        self.assertIn("芝 重", enriched[0]["race_summary"])
        score, evidence = ranking.score_condition_fit(
            enriched,
            {"surface": "芝", "distance_m": 1600, "going": "重"},
            "東京",
        )
        self.assertEqual(score, 90.0)
        self.assertEqual(evidence["status"], "scored")
        self.assertTrue(evidence["run_evidence"][0]["same_going"])

    def test_agreed_opponent_weights_by_past_race_class(self):
        self.assertEqual(ranking.opponent_weight_for_race("2025年 2歳新馬"), 0.40)
        self.assertEqual(ranking.opponent_weight_for_race("2025年 2歳1勝クラス"), 0.40)
        self.assertEqual(ranking.opponent_weight_for_race("2025年 3歳未勝利"), 0.30)
        self.assertEqual(ranking.opponent_weight_for_race("2025年 3歳1勝クラス"), 0.30)
        self.assertEqual(ranking.opponent_weight_for_race("2025年 3歳以上1勝クラス"), 0.30)
        self.assertEqual(ranking.opponent_weight_for_race("2025年 2勝クラス"), 0.25)
        self.assertEqual(ranking.opponent_weight_for_race("2025年 3勝クラス"), 0.25)
        self.assertEqual(ranking.opponent_weight_for_race("2025年 G2"), 0.25)

    def test_class_experience_rewards_higher_class_good_results_for_first_time_promotee(self):
        score, evidence = ranking.class_experience_score(
            [
                {"race_summary": "2026年 9月 阪神 G2 芝1800", "result_summary": "3着"},
                {"race_summary": "2026年 3月 中山 G3 芝1800", "result_summary": "3着"},
                {"race_summary": "2026年 5月 東京 1勝クラス 芝1800", "result_summary": "1着"},
            ],
            "3歳以上2勝クラス 芝1800",
        )
        self.assertEqual(evidence["status"], "scored")
        self.assertGreaterEqual(score, 85.0)

    def test_class_experience_does_not_reward_grade_participation_without_good_finish(self):
        score, evidence = ranking.class_experience_score(
            [{"race_summary": "2026年 9月 阪神 G2 芝1800", "result_summary": "12着"}],
            "3歳以上2勝クラス 芝1800",
        )
        self.assertLess(score, 60.0)

    def test_missing_class_history_remains_unknown_not_neutral_fifty(self):
        score, evidence = ranking.class_experience_score([], "3歳以上1勝クラス")
        self.assertIsNone(score)
        self.assertEqual(evidence["status"], "no_verified_class_result")

    def test_workout_score_never_changes_ability_score(self):
        base = ranking.combine_ability_score(80.0, None, None)
        strong_workout = ranking.combine_ability_score(80.0, None, 100.0, True, 1.0)
        weak_workout = ranking.combine_ability_score(80.0, None, 20.0, False, 1.0)
        self.assertEqual(base, (80.0, 0.0))
        self.assertEqual(strong_workout, base)
        self.assertEqual(weak_workout, base)

    def test_past_result_matching_prefers_horse_identity_over_current_race_number(self):
        field = [
            {"horse_number": 10, "horse_name": "別の馬", "finish": "8"},
            {"horse_number": 3, "horse_name": "クルビデンス", "finish": "1"},
        ]
        matched = ranking.match_runner_result(
            field, {"horse_number": 10, "horse_name": "クルビデンス"}
        )
        self.assertEqual(matched["finish"], "1")
        self.assertEqual(matched["horse_number"], 3)

    def test_past_result_matching_does_not_use_current_number_if_named_horse_is_absent(self):
        field = [{"horse_number": 10, "horse_name": "別の馬", "finish": "8"}]
        matched = ranking.match_runner_result(
            field, {"horse_number": 10, "horse_name": "クルビデンス"}
        )
        self.assertIsNone(matched)

    def test_past_result_matching_uses_number_only_when_name_is_missing(self):
        field = [{"horse_number": 10, "horse_name": "別の馬", "finish": "8"}]
        matched = ranking.match_runner_result(field, {"horse_number": 10})
        self.assertEqual(matched["finish"], "8")

    def test_past_result_matching_falls_back_to_normalized_unique_name(self):
        field = [{"horse_name": "ＡＢＣ 　ホース", "finish": "1"}]
        matched = ranking.match_runner_result(
            field, {"horse_name": "ABC ホース"}
        )
        self.assertEqual(matched["finish"], "1")

    def test_past_result_matching_rejects_ambiguous_name_fallback(self):
        field = [{"horse_name": "同名"}, {"horse_name": "同名"}]
        self.assertIsNone(ranking.match_runner_result(field, {"horse_name": "同名"}))

    def test_two_year_old_new_and_maiden_detection_normalizes_full_width_digits(self):
        self.assertTrue(ranking.is_two_year_old_new_or_maiden({
            "race_title": "２歳未勝利"
        }))
        self.assertTrue(ranking.is_two_year_old_new_or_maiden({
            "conditions": {"age_class": "２歳", "race_class": "新馬"}
        }))
        self.assertFalse(ranking.is_two_year_old_new_or_maiden({
            "race_title": "３歳未勝利"
        }))
        self.assertFalse(ranking.is_two_year_old_new_or_maiden({
            "race_title": "２歳１勝クラス"
        }))

    def test_all_two_year_old_categories_use_the_same_target_race_detection(self):
        self.assertTrue(ranking.is_two_year_old_race({"race_title": "2歳新馬"}))
        self.assertTrue(ranking.is_two_year_old_race({"race_title": "2歳未勝利"}))
        self.assertTrue(ranking.is_two_year_old_race({"race_title": "2歳1勝クラス"}))
        self.assertTrue(ranking.is_two_year_old_race({"conditions": {"age_class": "２歳"}}))
        self.assertFalse(ranking.is_two_year_old_race({"race_title": "3歳未勝利"}))

    def test_two_year_old_ability_is_strict_60_40_and_requires_both_components(self):
        self.assertEqual(ranking.combine_two_year_old_ability_score(80.0, 90.0), 84.0)
        self.assertIsNone(ranking.combine_two_year_old_ability_score(80.0, None))
        self.assertIsNone(ranking.combine_two_year_old_ability_score(None, 90.0))

    def test_two_year_old_past_run_scoring_keeps_opponent_level_separate(self):
        race = {
            "race_summary": "2026年 2歳未勝利",
            "race_events_checked": True,
            "race_events_status": "published_empty",
            "race_events": [],
            "race_metrics": {"lap_data_verified": True, "pace_shape": "平均"},
            "runners": [
                {"finish": "1", "result_detail": "1:34.0 / 34.0"},
                {"finish": "2", "result_detail": "1:34.2 (１) / 34.2"},
                {"finish": "3", "result_detail": "1:34.5 (１ 1/2) / 34.5"},
            ],
        }
        score, evidence = ranking.score_past_run(
            {"finish": "1", "horse_name": "対象馬", "horse_number": 1,
             "result_detail": "1:34.0 / 34.0",
             "corner_positions": {"3": 1, "4": 1}, "final_3f": 34.0},
            race, race_level=95.0, race_level_coverage=1.0,
            separate_opponent_level=True,
        )
        self.assertIsNotNone(score)
        self.assertEqual(evidence["opponent_level_weight"], 0.0)
        self.assertTrue(evidence["opponent_level_separate_component"])
        self.assertEqual(score, evidence["own_performance_score"])

    def test_missing_historical_draw_comparison_does_not_block_condition_stage(self):
        self.assertFalse(ranking.condition_stage_requires_partial(1.0))
        self.assertFalse(ranking.condition_stage_requires_partial(1))

    def test_missing_target_going_keeps_condition_stage_partial(self):
        self.assertTrue(ranking.condition_stage_requires_partial(0.99))
        self.assertTrue(ranking.condition_stage_requires_partial(0.0))
        self.assertTrue(ranking.condition_stage_requires_partial(None))

    def test_race_specific_official_going_is_not_overwritten_by_daily_page(self):
        conditions = {"surface": "芝", "distance_m": 2000, "going": "良"}
        resolved, conflict = ranking.resolve_target_going(conditions, "稍重")
        self.assertEqual(resolved, "良")
        self.assertTrue(conflict)
        self.assertEqual(conditions["going"], "良")

    def test_daily_track_going_fills_only_missing_race_going(self):
        conditions = {"surface": "芝", "distance_m": 2000}
        resolved, conflict = ranking.resolve_target_going(conditions, "稍重")
        self.assertEqual(resolved, "稍重")
        self.assertFalse(conflict)
        self.assertEqual(conditions["going"], "稍重")


    def test_margin_parser_skips_non_margin_parentheses_before_race_time(self):
        detail = "モンシーク 2番人気 牡2 / 464kg(初出走) 松山弘平 (56.0) 2:00.5 (１ 1/2) / 34.0"
        self.assertAlmostEqual(ranking.gap_lengths(detail), 1.5)

    def test_beaten_margin_is_cumulative_from_winner(self):
        race = {"runners": [
            {"finish": "1", "horse_number": 1, "horse_name": "勝馬",
             "result_detail": "1:34.0 / 34.0"},
            {"finish": "2", "horse_number": 2, "horse_name": "2着馬",
             "result_detail": "1:34.1 (1/2) / 34.1"},
            {"finish": "3", "horse_number": 3, "horse_name": "3着馬",
             "result_detail": "1:34.2 (1) / 34.2"},
            {"finish": "4", "horse_number": 4, "horse_name": "4着馬",
             "result_detail": "1:34.5 (１ 1/2) / 34.5"},
        ]}
        self.assertAlmostEqual(
            ranking.beaten_lengths_from_winner(race["runners"][0], race), 0.5
        )
        self.assertAlmostEqual(
            ranking.beaten_lengths_from_winner(race["runners"][1], race), 0.5
        )
        self.assertAlmostEqual(
            ranking.beaten_lengths_from_winner(race["runners"][2], race), 1.5
        )
        self.assertAlmostEqual(
            ranking.beaten_lengths_from_winner(race["runners"][3], race), 3.0
        )

    def test_cumulative_margin_matches_exact_horse_name_when_field_numbers_are_missing(self):
        race = {"field": [
            {"finish": "1", "horse_name": "イクシード", "result_detail": "イクシード 2:00.2 / 33.4"},
            {"finish": "2", "horse_name": "モンシーク", "result_detail": "モンシーク 2:00.5 (１ 1/2) / 34.0"},
        ]}
        row = {"finish": "1", "horse_number": 12, "horse_name": "イクシード"}
        self.assertAlmostEqual(ranking.beaten_lengths_from_winner(row, race), 1.5)

    def test_cumulative_margin_counts_dead_heat_place_once(self):
        race = {"runners": [
            {"finish": "1", "horse_number": 1, "horse_name": "勝馬",
             "result_detail": "1:34.0 / 34.0"},
            {"finish": "2", "horse_number": 2, "horse_name": "2着同着A",
             "result_detail": "1:34.1 (ハナ) / 34.1"},
            {"finish": "2", "horse_number": 3, "horse_name": "2着同着B",
             "result_detail": "1:34.1 (同着) / 34.0"},
            {"finish": "4", "horse_number": 4, "horse_name": "4着馬",
             "result_detail": "1:34.2 (１／２) / 34.2"},
        ]}
        self.assertAlmostEqual(
            ranking.beaten_lengths_from_winner(race["runners"][3], race), 0.55
        )

    def test_dead_heat_for_first_has_zero_winner_margin(self):
        race = {"runners": [
            {"finish": "1", "horse_number": 1, "horse_name": "勝馬A",
             "result_detail": "1:34.0 / 34.0"},
            {"finish": "1", "horse_number": 2, "horse_name": "勝馬B",
             "result_detail": "1:34.0 (同着) / 34.0"},
            {"finish": "3", "horse_number": 3, "horse_name": "3着馬",
             "result_detail": "1:34.2 (１) / 34.2"},
        ]}
        self.assertEqual(
            ranking.beaten_lengths_from_winner(race["runners"][0], race), 0.0
        )
        self.assertAlmostEqual(
            ranking.beaten_lengths_from_winner(race["runners"][2], race), 1.0
        )

    def test_winner_margin_is_unknown_when_second_place_gap_is_missing(self):
        race = {"runners": [
            {"finish": "1", "horse_number": 1, "horse_name": "勝馬"},
            {"finish": "2", "horse_number": 2, "horse_name": "2着馬",
             "result_detail": "1:34.1 / 34.1"},
        ]}
        self.assertIsNone(
            ranking.beaten_lengths_from_winner(race["runners"][0], race)
        )

    def test_margin_parser_returns_actual_horse_lengths(self):
        self.assertAlmostEqual(ranking.gap_lengths("1:34.5 (１ 1/2) / 34.0"), 1.5)
        self.assertAlmostEqual(ranking.gap_lengths("1:34.5 (1/2) / 34.0"), 0.5)
        self.assertAlmostEqual(ranking.gap_lengths("1:34.5 (クビ) / 34.0"), 0.15)

    def test_stage_five_requires_complete_own_run_evidence(self):
        run = {"score": 80.0, "evidence": {
            "dimension_raw_scores": {
                "走破内容": 80, "着差": 75, "位置取り": 70, "ペース・展開": 65,
            },
            "effort_evidence": {"final_3f": 34.2},
            "trouble_evidence": {"status": "official_adverse_event_found", "official_incident_text": "接触"},
        }}
        self.assertTrue(ranking.past_run_self_analysis_complete(run))
        run["evidence"]["trouble_evidence"] = {"status": "official_section_checked_no_specific_adverse_record"}
        self.assertTrue(ranking.past_run_self_analysis_complete(run))
        run["evidence"]["trouble_evidence"] = {"status": "official_section_not_available"}
        self.assertFalse(ranking.past_run_self_analysis_complete(run))

    def test_stage_five_accepts_explicitly_reviewed_unavailable_margin(self):
        run = {"race_summary": "3歳以上1勝クラス ダ2100", "score": 36.6, "evidence": {
            "dimension_raw_scores": {
                "走破内容": 20.3, "着差": None, "位置取り": 58.3,
                "ペース・展開": 50.0,
            },
            "missing_evidence": ["着差", "不利・条件面"],
            "effort_evidence": {"final_3f": 42.1},
            "trouble_evidence": {
                "status": "official_section_checked_no_specific_adverse_record"
            },
        }}
        self.assertTrue(ranking.past_run_self_analysis_complete(run))
        run["evidence"]["missing_evidence"] = ["不利・条件面"]
        self.assertFalse(ranking.past_run_self_analysis_complete(run))

    def test_obstacle_run_does_not_require_flat_race_pace_or_final_3f(self):
        run = {"race_summary": "障害3歳以上未勝利", "score": 55.0, "evidence": {
            "dimension_raw_scores": {
                "走破内容": 70, "着差": 60, "位置取り": 55,
                "ペース・展開": None,
            },
            "effort_evidence": {},
            "trouble_evidence": {
                "status": "official_section_checked_no_specific_adverse_record"
            },
        }}
        self.assertTrue(ranking.past_run_self_analysis_complete(run))
        run["race_summary"] = "3歳以上1勝クラス ダ1800"
        self.assertFalse(ranking.past_run_self_analysis_complete(run))

    def test_stage_eight_accepts_weighted_score_when_adversity_is_unknown(self):
        run = {"score": 80.0, "evidence": {
            "scoring_status": "scored",
            "verified_weight": 85,
            "minimum_verified_weight": 40,
            "dimension_raw_scores": {
                "走破内容": 80, "着差": 75, "位置取り": 70, "ペース・展開": 65,
                "相手レベル・走りの質": 72, "不利・条件面": None,
            },
        }}
        self.assertTrue(ranking.past_run_six_dimension_complete(run))
        run["evidence"]["verified_weight"] = 39
        self.assertFalse(ranking.past_run_six_dimension_complete(run))
        run["evidence"]["verified_weight"] = 85
        run["evidence"]["scoring_status"] = "incomplete_run"
        self.assertFalse(ranking.past_run_six_dimension_complete(run))

    def test_stage_four_does_not_count_missing_pace_data_as_verified(self):
        run = {"evidence": {
            "pace_evidence": {},
            "position_evidence": {"3コーナー": 4},
            "missing_evidence": ["ペース・展開"],
        }}
        self.assertFalse(ranking.past_run_pace_analysis_complete(run))
        run["evidence"]["pace_evidence"] = {"pace_shape": "前傾"}
        run["evidence"]["missing_evidence"] = []
        self.assertFalse(ranking.past_run_pace_analysis_complete(run))
        run["evidence"]["position_evidence"]["4コーナー"] = 3
        self.assertTrue(ranking.past_run_pace_analysis_complete(run))

    def test_jra_official_race_event_section_is_parsed(self):
        parsed = parse_race_events(
            "結果 払戻金 競走中の出来事等 ・Ａ号は接触。 ・Ｂ号の騎手は斜行。（被害馬：１１番） 1R 2R 3R 4R"
        )
        self.assertTrue(parsed["checked"])
        self.assertEqual(len(parsed["items"]), 2)
        self.assertIn("被害馬：１１番", parsed["items"][1])
        missing = parse_race_events("結果 払戻金")
        self.assertFalse(missing["checked"])
        self.assertEqual(missing["status"], "not_available")
        absent = parse_race_events("完全なJRA結果ページ 着順 払戻金", result_page_valid=True)
        self.assertTrue(absent["checked"])
        self.assertEqual(absent["status"], "no_events_reported")

    def test_official_jra_event_identifies_the_victim_horse(self):
        race = {
            "race_summary": "2026年12月1日 2勝クラス",
            "race_events_checked": True,
            "race_events": ["加害馬号の騎手が斜行。（被害馬：１１番）"],
            "runners": [{"finish": "1"}, {"finish": "2"}, {"finish": "3"}, {"finish": "4"}],
        }
        row = {
            "finish": "4", "horse_name": "被害馬", "horse_number": 11,
            "result_detail": "1:34.5 (１) / 34.0",
        }
        _, evidence = ranking.score_past_run(row, race)
        self.assertEqual(evidence["trouble_evidence"]["status"], "official_adverse_event_found")
        self.assertEqual(evidence["dimension_raw_scores"]["不利・条件面"], 65.0)

    def test_checked_no_specific_adverse_record_remains_unknown(self):
        race = {
            "race_summary": "2026年12月1日 2勝クラス",
            "race_events_checked": True,
            "race_events_status": "published_empty",
            "race_events": [],
            "runners": [{"finish": "1"}, {"finish": "2"}, {"finish": "3"}],
        }
        _, evidence = ranking.score_past_run(
            {"finish": "1", "horse_name": "対象馬", "horse_number": 1,
             "result_detail": "1:34.5 (クビ) / 34.0"},
            race,
        )
        self.assertIsNone(evidence["dimension_raw_scores"]["不利・条件面"])
        self.assertEqual(
            evidence["trouble_evidence"]["status"],
            "official_section_checked_no_specific_adverse_record",
        )
        self.assertIn("不明", evidence["trouble_evidence"]["score_interpretation"])

    def test_valid_result_page_without_event_heading_keeps_adversity_unknown(self):
        race = {
            "race_summary": "2025年10月12日 2歳新馬",
            "race_events_checked": True,
            "race_events_status": "no_events_reported",
            "race_events": [],
            "runners": [{"finish": "1"}, {"finish": "2"}, {"finish": "3"}],
        }
        _, evidence = ranking.score_past_run(
            {"finish": "1", "horse_name": "対象馬", "horse_number": 1,
             "result_detail": "1:34.5 / 34.0"},
            race,
        )
        self.assertIsNone(evidence["dimension_raw_scores"]["不利・条件面"])
        self.assertEqual(
            evidence["trouble_evidence"]["status"],
            "official_section_checked_no_specific_adverse_record",
        )
        self.assertIn("不明", evidence["trouble_evidence"]["score_interpretation"])

    def test_unpublished_event_section_remains_unscored_for_adversity(self):
        race = {
            "race_summary": "2026年12月1日 2勝クラス",
            "race_events_checked": True,
            "race_events_status": "not_published",
            "race_events": [],
            "runners": [{"finish": "1"}, {"finish": "2"}, {"finish": "3"}],
        }
        _, evidence = ranking.score_past_run(
            {"finish": "1", "horse_name": "対象馬", "horse_number": 1,
             "result_detail": "1:34.5 (クビ) / 34.0"},
            race,
        )
        self.assertIsNone(evidence["dimension_raw_scores"]["不利・条件面"])
        self.assertIn("不利・条件面", evidence["missing_evidence"])

    def test_checked_official_event_section_is_distinct_from_unchecked(self):
        checked = {"score": 80.0, "evidence": {
            "dimension_raw_scores": {
                "走破内容": 80, "着差": 75, "位置取り": 70, "ペース・展開": 65,
            },
            "effort_evidence": {"final_3f": 34.2},
            "trouble_evidence": {"status": "official_section_not_published"},
        }}
        unchecked = {"score": 80.0, "evidence": {
            **checked["evidence"],
            "trouble_evidence": {"status": "official_section_not_available"},
        }}
        self.assertTrue(ranking.past_run_self_analysis_complete(checked))
        self.assertFalse(ranking.past_run_self_analysis_complete(unchecked))

    def test_relevant_midpack_followups_use_time_gap_or_top_three_closing_speed(self):
        field = [
            {"finish": "1", "race_time": "1:34.0", "final_3f": 34.8},
            {"finish": "2", "race_time": "1:34.1", "final_3f": 34.5},
            {"finish": "3", "race_time": "1:34.2", "final_3f": 34.4},
            {"finish": "4", "race_time": "1:34.3", "final_3f": 34.7},
            {"finish": "5", "race_time": "1:34.4", "final_3f": 34.9},
            {"finish": "6", "race_time": "1:34.6", "final_3f": 35.0},
            {"finish": "7", "race_time": "1:35.0", "final_3f": 34.0},
        ]
        self.assertTrue(tracker.is_relevant_followup_horse(field[5], field))
        self.assertTrue(tracker.is_relevant_followup_horse(field[6], field))
        self.assertEqual(tracker.result_time_seconds(field[5]), 94.6)

    def test_empty_history_requires_a_successfully_checked_official_profile(self):
        empty = {
            "past_runs": [],
            "coverage": {"required_past_runs": 0},
            "history_checked": True,
            "history_total_starts": 0,
            "history_source": "official_horse_profile",
        }
        self.assertTrue(ranking.history_retrieval_is_complete(empty, "2歳新馬"))
        self.assertTrue(ranking.history_retrieval_is_complete(
            empty, "3歳未勝利", {"class": "未勝利"}
        ))
        self.assertFalse(ranking.history_retrieval_is_complete(
            empty, "3歳以上1勝クラス", {"class": "1勝クラス"}
        ))
        empty["history_checked"] = False
        self.assertFalse(ranking.history_retrieval_is_complete(empty, "2歳新馬"))

    def test_stage_two_rejects_missing_official_result_rows(self):
        horse = {
            "history_checked": True, "history_total_starts": 1,
            "coverage": {"required_past_runs": 1},
            "past_runs": [{"status": "missing_runner_result"}],
        }
        self.assertFalse(ranking.history_retrieval_is_complete(horse, "2歳未勝利"))
        horse["past_runs"] = [{"race_url": "https://app.jra.jp/JRADB/accessS.html"}]
        self.assertTrue(ranking.history_retrieval_is_complete(horse, "2歳未勝利"))

    def test_stage_one_requires_verified_target_conditions_and_complete_field(self):
        source = {"source": "JRA official website", "status": "partial", "errors": [
            {"kind": "horse_profile", "error": "profile temporarily unavailable"}
        ], "manual_input": {
            "verified": True, "target": {"date": "20261227", "venue": "中山", "race_number": 11},
            "runner_count": 2,
        }}
        race = {
            "manual_input_verified": True,
            "date": "20261227", "venue": "中山", "race_number": 11,
            "conditions": {"surface": "芝", "distance_m": 2500, "going": "良"},
            "runner_count": 2,
            "runners": [{"horse_number": 1, "horse_name": "馬A"},
                        {"horse_number": 2, "horse_name": "馬B"}],
        }
        self.assertTrue(ranking.target_materials_complete(source, race))
        verified_flag = race.pop("manual_input_verified")
        runners = race.pop("runners")
        race["ranking"] = runners
        race["manual_input_verified"] = verified_flag
        self.assertTrue(ranking.target_materials_complete(source, race))
        race["runners"] = race.pop("ranking")
        race.pop("manual_input_verified")
        self.assertFalse(ranking.target_materials_complete(source, race))
        race["manual_input_verified"] = verified_flag
        race["conditions"]["going"] = None
        self.assertTrue(ranking.target_materials_complete(source, race))
        race["conditions"]["going"] = "良"
        race["runners"][1]["horse_number"] = 1
        self.assertFalse(ranking.target_materials_complete(source, race))
        race["runners"][1]["horse_number"] = 2
        race["date"] = "20261340"
        self.assertFalse(ranking.target_materials_complete(source, race))
        race["date"] = "20261227"
        race["venue"] = "架空競馬場"
        self.assertFalse(ranking.target_materials_complete(source, race))
        race["venue"] = "中山"
        race["runners"][0]["horse_number"] = 0
        self.assertFalse(ranking.target_materials_complete(source, race))

    def test_pre_race_target_materials_do_not_require_unpublished_going(self):
        source = {"source": "JRA official website"}
        race = {"date": "20261227", "venue": "中山", "race_number": 11,
                "conditions": {"surface": "芝", "distance_m": 2500},
                "runners": [{"horse_number": 1, "horse_name": "馬A"},
                            {"horse_number": 2, "horse_name": "馬B"}]}
        self.assertTrue(ranking.target_materials_complete(source, race))
        race["conditions"]["going"] = "不明"
        self.assertFalse(ranking.target_materials_complete(source, race))

    def test_stage_one_normalizes_all_whitespace_before_duplicate_name_check(self):
        source = {"source": "JRA official website"}
        race = {
            "date": "20261227", "venue": "中山", "race_number": 11,
            "conditions": {"surface": "芝", "distance_m": 2500, "going": "良"},
            "runners": [
                {"horse_number": 1, "horse_name": "馬 A"},
                {"horse_number": 2, "horse_name": "馬\tA"},
            ],
        }
        self.assertFalse(ranking.target_materials_complete(source, race))

    def test_history_dedup_normalizes_whitespace_in_summary(self):
        history = [
            {"race_summary": "2026年12月19日 中山 1R", "result_summary": "1着"},
            {"race_summary": "2026年12月19日 中山\t1R", "result_summary": "1着"},
        ]
        result = ranking.history_before_target_date(history, "20261220")
        self.assertEqual(len(result), 1)

    def test_failed_profile_lookup_is_not_treated_as_no_followup(self):
        self.assertTrue(ranking.followup_is_not_applicable({
            "followup_basis": "no_next_start",
            "evidence_status": "no_later_start_in_profile_history",
        }))
        self.assertFalse(ranking.followup_is_not_applicable({
            "followup_basis": "no_next_start",
            "evidence_status": "profile_fetch_failed",
        }))


    def test_past_run_ability_composite_is_average_75_peak_25(self):
        result = ranking.aggregate_past_run_scores([
            {"score": 80}, {"score": 60}, {"score": 70}, {"score": 90},
            {"score": 100},
        ])
        self.assertEqual(result["used"], 4)
        self.assertEqual(result["average"], 75.0)
        self.assertEqual(result["peak"], 90.0)
        self.assertEqual(result["composite"], 78.8)
        self.assertEqual(result["latest"], 80.0)
        self.assertEqual(result["trend"], -10.0)
        self.assertAlmostEqual(result["consistency"], 77.6, places=1)
        missing = ranking.aggregate_past_run_scores([{"score": None}])
        self.assertIsNone(missing["composite"])
        self.assertIsNone(missing["latest"])
        self.assertIsNone(missing["trend"])

    def test_two_year_old_aggregation_keeps_peak_but_uses_average_only(self):
        result = ranking.aggregate_past_run_scores(
            [{"score": 80}, {"score": 60}, {"score": 70}, {"score": 90}],
            use_peak_in_composite=False,
        )
        self.assertEqual(result["average"], 75.0)
        self.assertEqual(result["peak"], 90.0)
        self.assertEqual(result["composite"], 75.0)
        self.assertEqual(result["composite_method"], "average_only_peak_retained_separately")

    def test_weakly_evidenced_peak_is_discounted_in_composite(self):
        result = ranking.aggregate_past_run_scores([
            {"score": 70.0, "evidence": {"scoring_status": "scored", "verified_weight": 100}},
            {"score": 95.0, "evidence": {"scoring_status": "scored", "verified_weight": 40}},
            {"score": 65.0, "evidence": {"scoring_status": "scored", "verified_weight": 80}},
        ])
        self.assertEqual(result["peak"], 95.0)
        self.assertEqual(result["peak_evidence_confidence"], 0.4)
        self.assertEqual(result["evidence_coverage"], 73.3)
        # The raw 95-point peak remains visible, but its 60% unverified share
        # cannot receive the full peak bonus.
        self.assertLess(result["composite"], 80.0)

    def test_invalid_evidence_run_is_excluded_from_ability_average(self):
        result = ranking.aggregate_past_run_scores([
            {"score": 80.0, "evidence": {"scoring_status": "scored", "verified_weight": 80}},
            {"score": 100.0, "evidence": {"scoring_status": "insufficient_verified_evidence", "verified_weight": 20}},
        ])
        self.assertEqual(result["used"], 1)
        self.assertEqual(result["average"], 80.0)
        self.assertEqual(result["composite"], 80.0)

    def test_target_history_excludes_target_day_and_all_future_runs(self):
        history = [
            {"race_summary": "2026年12月19日 中山 1勝クラス"},
            {"race_summary": "2026年12月18日 中山 未勝利", "result_summary": "除外"},
            {"race_summary": "2026年12月20日 中山 2勝クラス"},
            {"race_summary": "2026年12月21日 中山 オープン"},
        ]
        eligible = ranking.history_before_target_date(history, "20261220")
        self.assertEqual(len(eligible), 1)
        self.assertIn("12月19日", eligible[0]["race_summary"])

    def test_missing_target_date_fails_closed_instead_of_using_unbounded_history(self):
        history = [{"race_summary": "2026年12月19日 中山 1勝クラス"}]
        self.assertEqual(ranking.history_before_target_date(history, ""), [])

    def test_draw_fit_uses_comparable_jra_race_fields(self):
        references = []
        frame_by_finish = {
            1: 1, 2: 2, 3: 3, 4: 3, 5: 4, 6: 4,
            7: 5, 8: 6, 9: 6, 10: 7, 11: 7, 12: 8,
        }
        for race_no in range(6):
            field = []
            for finish in range(1, 13):
                field.append({
                    "finish": str(finish),
                    "frame": str(frame_by_finish[finish]),
                })
            references.append({
                "race_summary": f"2026年{race_no + 1}月1日 中山 2勝クラス 芝2000 良 12頭",
                "field": field,
            })
        inside_score, inside_adjustment, inside_evidence = ranking.score_draw_fit(
            references, "中山", {"surface": "芝", "distance_m": 2000}, 1, 8
        )
        outside_score, outside_adjustment, _ = ranking.score_draw_fit(
            references, "中山", {"surface": "芝", "distance_m": 2000}, 8, 8
        )
        self.assertEqual(inside_evidence["status"], "scored")
        self.assertGreater(inside_score, 50)
        self.assertGreater(inside_adjustment, 0)
        self.assertLess(outside_score, 50)
        self.assertLess(outside_adjustment, 0)

    def test_draw_fit_stays_unscored_with_insufficient_history(self):
        score, adjustment, evidence = ranking.score_draw_fit(
            [{"race_summary": "2026年1月1日 中山 2勝クラス 芝2000",
              "field": [{"finish": "1", "frame": "1"}]}],
            "中山", {"surface": "芝", "distance_m": 2000}, 1, 8
        )
        self.assertIsNone(score)
        self.assertIsNone(adjustment)
        self.assertEqual(evidence["status"], "insufficient_comparable_frame_history")

    def test_known_track_bias_is_applied_to_final_ranking_score(self):
        self.assertEqual(ranking.apply_track_bias_adjustment(60.0, 1.5), 61.5)
        self.assertEqual(ranking.apply_track_bias_adjustment(60.0, -1.0), 59.0)
        self.assertEqual(ranking.apply_track_bias_adjustment(60.0, None), 60.0)
        self.assertIsNone(ranking.apply_track_bias_adjustment(None, 1.5))
        self.assertEqual(ranking.apply_track_bias_adjustment(99.5, 2.0), 100.0)

    def test_saved_track_bias_is_separate_and_venue_specific(self):
        front, note = ranking.track_bias_fit("中山", {"surface": "芝"}, "先行", "ミドルペース想定")
        closer, _ = ranking.track_bias_fit("中山", {"surface": "芝"}, "追込", "ミドルペース想定")
        self.assertGreater(front, closer)
        self.assertIn("内前有利", note)
        flat, _ = ranking.track_bias_fit("阪神", {"surface": "ダート"}, "差し", "ミドルペース想定")
        self.assertEqual(flat, 0.0)
        unknown, note = ranking.track_bias_fit("阪神", {"surface": "芝", "course_variant": None}, "差し", "ミドルペース想定")
        self.assertIsNone(unknown)
        self.assertIn("補正保留", note)

    def test_opponent_scoring_includes_selected_midpack_followup(self):
        race = {
            "race_summary": "3歳以上2勝クラス",
            "field": [
                {"horse_name": "1着馬", "finish": "1"},
                {"horse_name": "2着馬", "finish": "2"},
                {"horse_name": "3着馬", "finish": "3"},
                {"horse_name": "4着馬", "finish": "4"},
                {"horse_name": "5着馬", "finish": "5"},
                {"horse_name": "中団馬", "finish": "6", "followup_relevant": True,
                 "next_starts": [{"race_summary": "3歳以上1勝クラス", "result_summary": "1着"}]},
            ],
            "top3_followup": [],
        }
        scored = opponent.score_reference_race(race)
        lower = scored["relevant_4_5_career_evidence"]
        self.assertIn("中団馬", [row["horse_name"] for row in lower])
        self.assertTrue(next(row for row in lower if row["horse_name"] == "中団馬")["followup_relevant"])

    def test_top3_followup_uses_next_start_and_rewards_g1_win(self):
        race = {
            "race_summary": "ローズS",
            "field": [
                {"horse_name": "モンローウォーク", "finish": "1着"},
                {"horse_name": "2着馬", "finish": "2着"},
                {"horse_name": "3着馬", "finish": "3着"},
            ],
            "top3_followup": [
                {"horse_name": "モンローウォーク", "finish": "1着",
                 "next_starts": [
                     {"date": "2026-10-18", "race_summary": "GⅠ 秋華賞", "result_summary": "1着"},
                     {"date": "2026-11-15", "race_summary": "エリザベス女王杯 G1", "result_summary": "1着"},
                 ],
                 "subsequent_career_results": [
                     {"date": "2026-10-18", "race_summary": "秋華賞 G1", "result_summary": "1着"},
                     {"date": "2026-11-15", "race_summary": "エリザベス女王杯 G1", "result_summary": "1着"},
                 ]},
                {"horse_name": "2着馬", "finish": "2着", "next_starts": []},
                {"horse_name": "3着馬", "finish": "3着", "next_starts": []},
            ],
        }
        scored = opponent.score_reference_race(race)
        first = scored["top3_career_evidence"][0]
        self.assertEqual(first["followup_basis"], "next_start")
        self.assertEqual(first["followup_points"], 100.0)
        self.assertEqual(first["followup_class_tier"], "G1")
        self.assertEqual(first["followup_class_points"], 90.0)
        self.assertEqual(first["followup_placing_points"], 10.0)
        self.assertEqual(first["followup_result"]["race_summary"], "GⅠ 秋華賞")

    def test_later_career_peak_does_not_replace_valid_immediate_next_start(self):
        points, run, basis = opponent.next_start_performance([
            {"date": "2026-10-01", "race_summary": "1勝クラス", "result_summary": "2着"},
            {"date": "2026-11-01", "race_summary": "有馬記念 G1", "result_summary": "1着"},
        ])
        self.assertEqual(run["race_summary"], "1勝クラス")
        self.assertEqual(basis, "next_start")
        self.assertEqual(points, opponent.performance_points({
            "race_summary": "1勝クラス", "result_summary": "2着"
        }))

    def test_next_next_is_only_a_fallback_when_next_result_unreadable(self):
        points, run, basis = opponent.next_start_performance([
            {"date": "2026-10-01", "race_summary": "判定不能", "result_summary": "判定不能"},
            {"date": "2026-11-01", "race_summary": "GⅠ 秋華賞", "result_summary": "1着"},
            {"date": "2026-12-01", "race_summary": "有馬記念 G1", "result_summary": "1着"},
        ])
        self.assertEqual(points, 100.0)
        self.assertEqual(run["race_summary"], "GⅠ 秋華賞")
        self.assertEqual(basis, "next_next_fallback")

    def test_current_jra_course_format(self):
        soup = collector.BeautifulSoup(
            "<main><h2>2歳未勝利</h2><p>コース： 1,800メートル （ダート・右）</p></main>",
            "html.parser",
        )
        conditions = collector.parse_race_conditions(soup)
        self.assertEqual(conditions["distance_m"], 1800)
        self.assertEqual(conditions["surface"], "ダート")
        self.assertEqual(conditions["direction"], "右")
        mobile_soup = collector.BeautifulSoup(
            "<main><h3>1R 2歳未勝利</h3><p>コース 1800m ダート・左</p></main>",
            "html.parser",
        )
        mobile_conditions = collector.parse_race_conditions(mobile_soup)
        self.assertEqual(mobile_conditions["distance_m"], 1800)
        self.assertEqual(mobile_conditions["surface"], "ダート")
        self.assertEqual(mobile_conditions["direction"], "左")

    def test_jra_final_3f_parser_ignores_trailing_unrelated_field(self):
        self.assertEqual(collector.parse_final_3f("イクシード 1:45.2 (１ 1/2) / 34.1 / 105"), 34.1)
        self.assertEqual(collector.parse_final_3f("1:48.4 (ハナ) / 33.6 / 105"), 33.6)
        self.assertEqual(collector.parse_final_3f("1:45.8 (クビ) / 35.2 / 99"), 35.2)
        self.assertEqual(collector.parse_final_3f("1:46.4 (クビ) / 33.7"), 33.7)
        self.assertIsNone(collector.parse_final_3f("1:46.4 / 105"))

    def test_gap_parser(self):
        self.assertAlmostEqual(ranking.gap_lengths("1:34.5 (クビ) / 34.0"),0.15)
        self.assertAlmostEqual(ranking.gap_lengths("1:34.5 (１ 1/2) / 34.0"),1.5)
        self.assertIsNone(ranking.gap_lengths("1:34.5"))

    def test_run_score_uses_field_size_and_opponent_level(self):
        race={"race_summary":"ローズS GⅡ","race_metrics":{"lap_data_verified":True,"pace_shape":"前傾"},"runners":[
          {"finish":"1","result_detail":"1:46.0 / 34.0"},
          {"finish":"2","result_detail":"1:46.1 / 34.1"},
          {"finish":"3","result_detail":"1:46.3 / 34.3"},
          {"finish":"4","result_detail":"1:46.5 / 34.5"}]}
        winner={"finish":"1","result_detail":"1:46.0 / 34.0","corner_positions":{"3":1,"4":1}}
        fourth={"finish":"4","result_detail":"1:46.5 / 34.5","corner_positions":{"3":4,"4":4}}
        win_score,_=ranking.score_past_run(winner,race,72.0)
        fourth_score,_=ranking.score_past_run(fourth,race,72.0)
        self.assertGreater(win_score,fourth_score)

    def test_abbreviated_exclusion_is_not_scored(self):
        score, evidence = ranking.score_past_run(
            {"finish": "除", "result_detail": "除 440kg"},
            {"race_summary": "2026年12月1日 中山 芝2000m", "runners": []},
        )
        self.assertIsNone(score)
        self.assertEqual(evidence["scoring_status"], "not_started")

    def test_non_starters_are_not_scored_as_past_performances(self):
        race = {
            "race_summary": "GⅡ",
            "runners": [{"finish": "1"}, {"finish": "2"}, {"finish": "3"}],
        }
        excluded, excluded_evidence = ranking.score_past_run(
            {"finish": "除外"}, race, 90.0
        )
        self.assertIsNone(excluded)
        self.assertEqual(excluded_evidence["scoring_status"], "not_started")
        retired, retired_evidence = ranking.score_past_run(
            {"finish": "中止"}, race, 90.0
        )
        self.assertIsNone(retired)
        self.assertEqual(retired_evidence["scoring_status"], "incomplete_run")

    def test_dnf_is_not_ability_scored_but_remains_stage_four_auditable(self):
        race = {
            "race_summary": "2026年12月1日 中山 芝2000m",
            "race_metrics": {"lap_data_verified": True, "pace_shape": "前傾"},
            "runners": [{"finish": "1"}, {"finish": "2"}, {"finish": "3"}],
        }
        row = {
            "finish": "中止",
            "corner_positions": {"3": 3, "4": 2},
        }
        score, evidence = ranking.score_past_run(row, race)
        self.assertIsNone(score)
        self.assertEqual(evidence["scoring_status"], "incomplete_run")
        self.assertEqual(evidence["position_evidence"]["位置上昇"], 1)
        self.assertEqual(evidence["pace_evidence"]["pace_shape"], "前傾")
        self.assertTrue(ranking.past_run_pace_analysis_complete({"evidence": evidence}))

    def test_position_score_rewards_front_runner_holding_position(self):
        race = {
            "race_summary": "2勝クラス",
            "runners": [{"finish": str(i)} for i in range(1, 11)],
        }
        leader = {"finish": "1", "corner_positions": {"3": 1, "4": 1}}
        closer = {"finish": "1", "corner_positions": {"3": 9, "4": 3}}
        _, leader_evidence = ranking.score_past_run(leader, race)
        _, closer_evidence = ranking.score_past_run(closer, race)
        self.assertGreaterEqual(leader_evidence["dimension_raw_scores"]["位置取り"], 80)
        self.assertGreater(
            closer_evidence["dimension_raw_scores"]["位置取り"],
            leader_evidence["dimension_raw_scores"]["位置取り"],
        )

    def test_verified_corner_and_closing_speed_evidence_is_used(self):
        field = [
            {"finish": str(i), "final_3f": 36.0 + i * 0.2}
            for i in range(1, 9)
        ]
        race = {
            "race_summary": "2026年12月20日 中山 2歳未勝利",
            "runners": field,
            "race_metrics": {"pace_shape": "前傾", "lap_data_verified": True},
        }
        row = {
            "finish": "2",
            "result_detail": "1:12.2 (４) / 37.8",
            "final_3f": 37.8,
            "corner_positions": {"3": 6, "4": 3},
        }
        score, evidence = ranking.score_past_run(row, race, 70.0)
        self.assertGreaterEqual(score, 0)
        self.assertLessEqual(score, 100)
        self.assertNotIn("位置取り", evidence["missing_evidence"])
        self.assertNotIn("ペース・展開", evidence["missing_evidence"])
        self.assertNotIn("走りの質・余力", evidence["missing_evidence"])
        self.assertEqual(evidence["position_evidence"]["位置上昇"], 3)
        fast_row = {**row, "final_3f": 36.0, "result_detail": "1:11.8 / 36.0"}
        fast_score, fast_evidence = ranking.score_past_run(fast_row, race, 70.0)
        self.assertGreater(fast_evidence["dimension_raw_scores"]["走りの質・余力"],
                           evidence["dimension_raw_scores"]["走りの質・余力"])
        self.assertGreater(fast_score, score)

    def test_unverified_dimensions_are_not_filled_with_neutral_50(self):
        race = {"race_summary":"条件不明","runners":[{"finish":"1"},{"finish":"2"}]}
        score,evidence = ranking.score_past_run(
            {"finish":"1","result_detail":"1:34.0"}, race, None
        )
        self.assertIsNone(score)
        self.assertIsNone(evidence["dimension_raw_scores"]["位置取り"])
        self.assertIsNone(evidence["dimension_raw_scores"]["不利・条件面"])
        self.assertEqual(evidence["verified_weight"],20)

    def test_opponent_level_adjustment_is_scaled_by_evidence_coverage(self):
        race = {"race_summary":"2026年12月20日 中山 GⅡ", "race_metrics":{"lap_data_verified":True,"pace_shape":"平均"}, "runners":[
            {"finish":"1","result_detail":"1:34.0"},
            {"finish":"2","result_detail":"1:34.1 (クビ)"},
            {"finish":"3","result_detail":"1:34.3"},
            {"finish":"4","result_detail":"1:34.6"}]}
        row = {"finish":"1", "result_detail":"1:34.0", "corner_positions":{"3":2,"4":1}}
        full, full_evidence = ranking.score_past_run(row, race, 90.0, race_level_coverage=1.0)
        partial, partial_evidence = ranking.score_past_run(row, race, 90.0, race_level_coverage=0.25)
        self.assertGreater(full, partial)
        self.assertEqual(full_evidence["race_level_confidence_scale"],1.0)
        self.assertEqual(partial_evidence["race_level_confidence_scale"],0.5)

    def test_opponent_race_strength_is_a_real_15_point_dimension(self):
        race = {"race_summary":"2026年12月20日 中山 GⅡ", "race_metrics":{"lap_data_verified":True,"pace_shape":"平均"}, "runners":[
            {"finish":"1","result_detail":"1:34.0"},
            {"finish":"2","result_detail":"1:34.1 (クビ)"},
            {"finish":"3","result_detail":"1:34.3"},
            {"finish":"4","result_detail":"1:34.6"}]}
        row = {"finish":"1", "result_detail":"1:34.0", "corner_positions":{"3":2,"4":1}}
        strong, strong_evidence = ranking.score_past_run(
            row, race, 90.0, race_level_coverage=1.0
        )
        neutral, neutral_evidence = ranking.score_past_run(
            row, race, 50.0, race_level_coverage=1.0
        )
        self.assertGreater(strong-neutral, 5.0)
        self.assertEqual(strong_evidence["opponent_level_weight"],0.25)
        self.assertEqual(strong_evidence["confidence_adjusted_race_level"],90.0)
        self.assertEqual(neutral_evidence["confidence_adjusted_race_level"],50.0)

    def test_opponent_weight_is_class_specific_and_all_two_year_old_classes_match(self):
        self.assertEqual(ranking.opponent_weight_for_race("2歳新馬"),0.40)
        self.assertEqual(ranking.opponent_weight_for_race("2歳未勝利"),0.40)
        self.assertEqual(ranking.opponent_weight_for_race("2歳1勝クラス"),0.40)
        self.assertEqual(ranking.opponent_weight_for_race("2歳GⅡ"),0.40)
        self.assertEqual(ranking.opponent_weight_for_race("3歳未勝利"),0.30)
        self.assertEqual(ranking.opponent_weight_for_race("3歳1勝クラス"),0.30)
        self.assertEqual(ranking.opponent_weight_for_race("3歳以上1勝クラス"),0.30)
        self.assertEqual(ranking.opponent_weight_for_race("2勝クラス"),0.25)
        self.assertEqual(ranking.opponent_weight_for_race("3勝クラス"),0.25)
        self.assertEqual(ranking.opponent_weight_for_race("GⅡ"),0.25)

    def test_class_experience_rewards_proven_higher_class_form_before_promotion(self):
        history = [
            {"race_summary":"2026年9月13日 阪神 ローズS GⅡ", "result_summary":"3着 1:45.2"},
            {"race_summary":"2026年5月23日 東京 牝1勝クラス", "result_summary":"1着 1:46.4"},
            {"race_summary":"2026年3月21日 中山 フラワーC GⅢ", "result_summary":"3着 1:48.4"},
        ]
        score,evidence = ranking.class_experience_score(history,"2勝クラス")
        self.assertIsNotNone(score)
        self.assertGreaterEqual(score,85.0)
        self.assertEqual(evidence["status"],"scored")
        self.assertEqual(ranking.class_experience_score([],"2勝クラス")[0],None)

    def test_running_style_and_target_pace_use_verified_corner_history(self):
        rows=[]
        for i in range(3):
            rows.append({"past_runs":[
                {"evidence":{"position_evidence":{"3コーナー":1},"field_size":10}},
                {"evidence":{"position_evidence":{"3コーナー":2},"field_size":10}},
            ]})
        for i in range(5):
            rows.append({"past_runs":[
                {"evidence":{"position_evidence":{"3コーナー":7},"field_size":10}},
                {"evidence":{"position_evidence":{"3コーナー":8},"field_size":10}},
            ]})
        pace=ranking.forecast_pace(rows)
        self.assertEqual(pace["scenario"],"ハイペース想定")
        self.assertEqual(rows[0]["running_style"],"逃げ")
        self.assertEqual(rows[-1]["running_style"],"追込")
        self.assertEqual(rows[0]["pace_fit_score"],50)
        self.assertEqual(rows[-1]["pace_fit_score"],90)

    def test_pace_forecast_can_identify_a_slow_scenario(self):
        rows=[]
        ratios=[0.1,0.3,0.7,0.8,0.9,0.85]
        for ratio in ratios:
            pos=round(1+ratio*9)
            rows.append({"past_runs":[
                {"evidence":{"position_evidence":{"3コーナー":pos},"field_size":10}},
            ]})
        pace=ranking.forecast_pace(rows)
        self.assertEqual(pace["scenario"],"スローペース想定")

    def test_condition_fit_is_scored_separately_from_ability(self):
        history = [{
            "race_summary": "2026年12月5日 中山 2歳未勝利 ダート1800 良 12頭",
            "result_summary": "3着 1:56.0 38.0",
        }]
        score, evidence = ranking.score_condition_fit(
            history,
            {"surface": "ダート", "distance_m": 1800, "going": "良"},
            "中山",
        )
        self.assertEqual(score, 90.0)
        self.assertEqual(evidence["status"], "scored")

    def test_track_surface_key_maps_jra_turf_and_dirt(self):
        self.assertEqual(ranking.track_surface_key("芝"), "turf")
        self.assertEqual(ranking.track_surface_key("ダート"), "dirt")
        self.assertEqual(ranking.track_surface_key("ダ"), "dirt")
        self.assertIsNone(ranking.track_surface_key("障害"))

    def test_condition_fit_rewards_matching_direction_and_outer_course(self):
        history = [{
            "race_summary": (
                "2026年9月20日 中山 芝1600 重 "
                "2歳新馬 コース：1,600メートル（芝・右 外）"
            ),
            "result_summary": "3着",
        }]
        score, evidence = ranking.score_condition_fit(
            history,
            {
                "surface": "芝", "distance_m": 1600, "going": "重",
                "direction": "右", "course_variant": "外",
            },
            "中山",
        )
        self.assertEqual(score, 100.0)
        self.assertTrue(evidence["run_evidence"][0]["same_course_configuration"])

    def test_condition_fit_does_not_treat_slightly_heavy_as_heavy(self):
        history = [{
            "race_summary": "2026年12月5日 中山 芝1600 稍重 2歳未勝利",
            "result_summary": "3着",
        }]
        score, evidence = ranking.score_condition_fit(
            history,
            {"surface": "芝", "distance_m": 1600, "going": "重"},
            "中山",
        )
        self.assertEqual(score, 80.0)
        self.assertFalse(evidence["run_evidence"][0]["same_going"])

    def test_condition_fit_parses_jra_abbreviated_dirt_notation(self):
        history = [{
            "race_summary": "2026年12月5日 中山 2歳未勝利 ダ1800 良 12頭",
            "result_summary": "3着 1:56.0 38.0",
        }]
        score, evidence = ranking.score_condition_fit(
            history, {"surface": "ダート", "distance_m": 1800, "going": "良"}, "中山"
        )
        self.assertEqual(score, 90.0)
        self.assertEqual(evidence["run_evidence"][0]["surface"], "ダート")

    def test_missing_data_is_explicit(self):
        race={"race_summary":"1勝クラス","runners":[{"finish":"1"},{"finish":"2"}]}
        score,evidence=ranking.score_past_run({"finish":"1","result_detail":"1:34.0"},race,None)
        self.assertTrue(evidence["missing_evidence"])
        self.assertIsNone(score)
        self.assertEqual(evidence["verified_weight"],20)
        self.assertEqual(evidence["scoring_status"],"insufficient_verified_evidence")



    def test_datewide_collection_ranks_each_race_not_one_combined_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            races = [
                {"date":"20261220","venue":"中山","race_number":1,"race_title":"1R テスト",
                 "conditions":{"distance_m":1200,"surface":"ダート"},
                 "runners":[{"horse_number":1,"horse_name":"中山馬","recent_history":[]}]},
                {"date":"20261220","venue":"阪神","race_number":2,"race_title":"2R テスト",
                 "conditions":{"distance_m":1800,"surface":"芝"},
                 "runners":[{"horse_number":1,"horse_name":"阪神馬","recent_history":[]}]},
            ]
            source = {"requested_date":"20261220","race":{"races":races,"runners":[
                horse for race in races for horse in race["runners"]
            ]}}
            tracked = {"reference_races":[]}
            scored = {"horses":[]}
            for name, data in [("source.json",source),("tracked.json",tracked),("scored.json",scored)]:
                (root/name).write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")
            subprocess.run([
                sys.executable,
                str(Path(__file__).resolve().parents[1]/"scripts"/"jra_provisional_ranking.py"),
                "--source",str(root/"source.json"),
                "--opponent-data",str(root/"tracked.json"),
                "--opponents",str(root/"scored.json"),
                "--output",str(root/"out.json")
            ],check=True,capture_output=True,text=True)
            result=json.loads((root/"out.json").read_text(encoding="utf-8"))
            self.assertEqual(len(result["races"]),2)
            self.assertEqual(
                [(x["venue"],x["race_number"],x["runner_count"]) for x in result["races"]],
                [("中山",1,1),("阪神",2,1)]
            )

    def test_opponent_level_rank_is_local_to_each_race(self):
        rows = [
            {"horse_name": "A", "opponent_level_average": 70.0,
             "opponent_level_peak": 95.0, "opponent_level_global_rank": 120},
            {"horse_name": "B", "opponent_level_average": 80.0,
             "opponent_level_peak": 85.0, "opponent_level_global_rank": 340},
            {"horse_name": "C", "opponent_level_average": None,
             "opponent_level_peak": None, "opponent_level_global_rank": None},
        ]
        ranked = ranking.rank_opponent_levels(rows)
        self.assertEqual([x["horse_name"] for x in ranked], ["B", "A"])
        self.assertEqual(rows[1]["opponent_level_rank"], 1)
        self.assertEqual(rows[0]["opponent_level_rank"], 2)
        self.assertIsNone(rows[2]["opponent_level_rank"])
        self.assertEqual(rows[1]["opponent_level_global_rank"], 340)


    def test_opponent_level_ties_preserve_input_order_not_peak_or_head_to_head(self):
        rows = [
            {"horse_name": "A", "opponent_level_average": 47.2,
             "opponent_level_peak": 47.2, "direct_head_to_head_score": 10.0},
            {"horse_name": "B", "opponent_level_average": 47.2,
             "opponent_level_peak": 60.0, "direct_head_to_head_score": 99.0},
            {"horse_name": "C", "opponent_level_average": 48.0,
             "opponent_level_peak": 48.0, "direct_head_to_head_score": 0.0},
        ]
        ranked = ranking.rank_opponent_levels(rows)
        self.assertEqual([x["horse_name"] for x in ranked], ["C", "A", "B"])
        self.assertEqual([x["opponent_level_rank"] for x in ranked], [2, 3, 1])

    def test_pipeline_joins_tracked_reference_race_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source={"generated_at":"2026-12-22T00:00:00Z","requested_date":"20261222",
              "races":[{"date":"20261222","venue":"中山","race_number":1,"race_title":"3歳以上1勝クラス","conditions":{"surface":"芝","distance_m":1800,"going":"良"},
                "runners":[{"horse_number":1,"horse_name":"テスト馬","recent_history":[
                  {"race_summary":"2026年12月1日 中山 芝1800 良 ローズS","race_result_url":"https://sp.jra.jp/test"}
                ]}]}]}
            tracked={"reference_races":[{"race_url":"https://sp.jra.jp/test","race_summary":"2026年12月1日 ローズS",
              "race_metrics":{"lap_data_verified":True,"pace_shape":"平均"},
              "field":[{"horse_name":"テスト馬","finish":"2","result_detail":"1:46.0 (クビ)","corner_positions":{"3":1,"4":1}}]}]}
            scored={"horses":[{"horse_number":1,"horse_name":"テスト馬","rank":1,
              "opponent_level_average":78.0,"opponent_level_peak":82.0,
              "opponent_level_coverage":1.0,"reference_race_count":4,
              "scored_reference_race_count":4,
              "reference_races":[{"race_url":"https://sp.jra.jp/test","race_strength_score":78.0}]}]}
            track_conditions={"target_date":"2026-12-22","venues":{"中山":{
              "meeting_date":"2026-12-22","matches_target_date":True,
              "declared_going":{"turf":"稍重"},"course_usage_text":"Aコース"}}}
            for name,data in [("source.json",source),("tracked.json",tracked),("scored.json",scored),("track.json",track_conditions)]:
                (root/name).write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")
            run=subprocess.run([sys.executable,str(Path(__file__).resolve().parents[1]/"scripts"/"jra_provisional_ranking.py"),
              "--source",str(root/"source.json"),"--opponent-data",str(root/"tracked.json"),
              "--opponents",str(root/"scored.json"),"--track-conditions",str(root/"track.json"),
              "--output",str(root/"out.json")],check=False,capture_output=True,text=True)
            self.assertEqual(run.returncode,0,run.stderr)
            result=json.loads((root/"out.json").read_text(encoding="utf-8"))
            horse=result["races"][0]["ranking"][0]
            self.assertEqual(horse["horse_name"],"テスト馬")
            self.assertIsNotNone(horse["past_runs"][0]["score"])
            self.assertEqual(horse["opponent_level_rank"],1)
            self.assertEqual(horse["opponent_level_average"],78.0)
            self.assertEqual(horse["opponent_level_coverage"],1.0)
            self.assertEqual(horse["opponent_reference_race_count"],4)
            self.assertEqual(horse["opponent_scored_reference_race_count"],4)
            self.assertEqual(result["official_track_condition_coverage"],0.0)
            self.assertEqual(result["races"][0]["track_condition_status"],"race_condition_conflict")
            self.assertEqual(result["races"][0]["conditions"]["going"],"良")
            self.assertEqual(result["races"][0]["entry_card_conditions"]["going"],"良")
            self.assertEqual(horse["condition_fit_evidence"]["target"]["going"],"良")
            self.assertTrue(horse["condition_fit_evidence"]["official_track_condition"]["going_conflict"])


    def test_two_year_old_debut_maiden_workout_is_stronger(self):
        race = {"race_title": "2歳新馬"}
        self.assertTrue(ranking.is_two_year_old_new_or_maiden(race))
        strong, strong_weight = ranking.combine_ability_score(70, 80, 100, True)
        normal, normal_weight = ranking.combine_ability_score(70, 80, 100, False)
        self.assertEqual(strong_weight, 0.0)
        self.assertEqual(normal_weight, 0.0)
        self.assertEqual(strong, normal)

    def test_workout_only_debut_score_is_shrunk_by_evidence_coverage(self):
        score, weight = ranking.combine_ability_score(None, None, 90, True, 0.45)
        self.assertIsNone(score)
        self.assertEqual(weight, 0.0)

    def test_partial_jvlink_workout_evidence_reduces_its_ability_weight(self):
        score, weight = ranking.combine_ability_score(70, None, 90, True, 0.45)
        self.assertEqual(weight, 0.0)
        self.assertEqual(score, 70.0)

    def test_current_condition_fit_is_a_small_final_ranking_modifier(self):
        score, weight = ranking.combine_ability_score(70, 90, None, False)
        self.assertEqual(score, 71.0)
        self.assertEqual(weight, 0.0)

    def test_workout_is_supporting_only_in_ordinary_races(self):
        self.assertFalse(ranking.is_two_year_old_new_or_maiden({"race_title": "3歳1勝クラス"}))
        score, weight = ranking.combine_ability_score(80, None, 100, False)
        self.assertEqual(weight, 0.0)
        self.assertEqual(score, 80.0)

    def test_target_history_excludes_abbreviated_jra_non_starts(self):
        history = [
            {"race_summary": "2026年12月19日 中山 2勝クラス", "result_summary": "2着"},
            {"race_summary": "2026年12月18日 中山 2勝クラス", "result_summary": "除 440kg"},
            {"race_summary": "2026年12月17日 中山 2勝クラス", "result_summary": "取 460kg"},
            {"race_summary": "2026年12月16日 中山 2勝クラス", "result_summary": "3着"},
        ]
        eligible = ranking.history_before_target_date(history, "20261220")
        self.assertEqual(len(eligible), 2)
        self.assertIn("12月19日", eligible[0]["race_summary"])
        self.assertIn("12月16日", eligible[1]["race_summary"])

    def test_target_history_is_sorted_newest_first(self):
        history = [
            {"race_summary": "2026年10月1日 中山 1勝クラス"},
            {"race_summary": "2026年12月19日 中山 2勝クラス"},
            {"race_summary": "2026年11月7日 東京 未勝利"},
        ]
        eligible = ranking.history_before_target_date(history, "20261220")
        self.assertIn("12月19日", eligible[0]["race_summary"])
        self.assertIn("11月7日", eligible[1]["race_summary"])
        self.assertIn("10月1日", eligible[2]["race_summary"])

    def test_verified_zero_jra_history_is_complete_for_transferred_horse(self):
        horse = {
            "past_runs": [],
            "coverage": {"required_past_runs": 0},
            "history_checked": True,
            "history_total_starts": 0,
            "history_source": "official_horse_profile",
            "history_scope": "JRA_official_only",
        }
        self.assertTrue(ranking.history_retrieval_is_complete(
            horse, "3歳以上1勝クラス", {"class": "3歳以上1勝クラス"}
        ))
        horse["history_scope"] = None
        self.assertFalse(ranking.history_retrieval_is_complete(
            horse, "3歳以上1勝クラス", {"class": "3歳以上1勝クラス"}
        ))


    def test_cached_base_ranking_matches_full_workout_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            race_url="https://sp.jra.jp/cached-base-test"
            source={"requested_date":"20261222","races":[{
                "date":"20261222","venue":"中山","race_number":1,"race_title":"3歳以上1勝クラス",
                "conditions":{"surface":"芝","distance_m":1800,"going":"良"},
                "runners":[{"horse_number":1,"horse_name":"テスト馬","gate_number":1,
                    "recent_history":[{"race_summary":"2026年12月1日 中山 芝1800 良 1勝クラス","race_result_url":race_url}]}]
            }]}
            tracked={"reference_races":[{"race_url":race_url,"race_summary":"2026年12月1日 中山 1勝クラス",
                "race_metrics":{"lap_data_verified":True,"pace_shape":"平均"},
                "runners":[{"horse_number":1,"horse_name":"テスト馬","finish":"2",
                    "result_detail":"1:46.0 (クビ) / 34.0","corner_positions":{"3":3,"4":2},
                    "final_3f":34.0}]}]}
            scored={"horses":[{"horse_number":1,"horse_name":"テスト馬","rank":1,
                "opponent_level_average":78.0,"opponent_level_peak":82.0,
                "opponent_level_coverage":1.0,"reference_race_count":1,
                "scored_reference_race_count":1,
                "reference_races":[{"race_url":race_url,"race_strength_score":78.0,
                    "race_strength_coverage":1.0}]}],"reference_races":[
                {"race_url":race_url,"race_strength_score":78.0,"race_strength_coverage":1.0}]}
            track={"target_date":"2026-12-22","venues":{}}
            workouts={"horses":{"1":{"score":90,"confidence":0.8,"status":"scored",
                "verified_sessions":2,"evidence":["時計照合"]}}}
            for name,data in [("source.json",source),("tracked.json",tracked),
                              ("scored.json",scored),("track.json",track),("workouts.json",workouts)]:
                (root/name).write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")
            script=str(Path(__file__).resolve().parents[1]/"scripts"/"jra_provisional_ranking.py")
            common=["--source",str(root/"source.json"),"--opponent-data",str(root/"tracked.json"),
                    "--opponents",str(root/"scored.json"),"--track-conditions",str(root/"track.json")]
            subprocess.run([sys.executable,script,*common,"--output",str(root/"base.json")],
                           check=True,capture_output=True,text=True)
            cached_run=subprocess.run([sys.executable,script,*common,"--workouts",str(root/"workouts.json"),
                            "--base-ranking",str(root/"base.json"),"--output",str(root/"cached.json")],
                           check=False,capture_output=True,text=True)
            self.assertEqual(cached_run.returncode,0,cached_run.stderr)
            subprocess.run([sys.executable,script,*common,"--workouts",str(root/"workouts.json"),
                            "--output",str(root/"fresh.json")],
                           check=True,capture_output=True,text=True)
            cached=json.loads((root/"cached.json").read_text(encoding="utf-8"))["races"][0]["ranking"][0]
            fresh=json.loads((root/"fresh.json").read_text(encoding="utf-8"))["races"][0]["ranking"][0]
            for key in ("past_runs","past_run_peak","past_run_average","past_run_composite",
                        "opponent_level_average","condition_fit_score","condition_fit_evidence",
                        "draw_fit_score","draw_bias_adjustment","draw_fit_evidence",
                        "track_bias_adjustment","combined_condition_adjustment",
                        "workout_score","workout_confidence","workout_weight_applied",
                        "base_provisional_score","condition_adjusted_score","provisional_score","rank"):
                self.assertEqual(cached.get(key),fresh.get(key),key)

    def test_manual_workflow_always_builds_and_reuses_base_ranking(self):
        workflow_path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "jra-manual-ranking.yml"
        workflow = workflow_path.read_text(encoding="utf-8")
        step_name = "      - name: Build reusable base ability ranking before workout finalization"
        self.assertIn(step_name, workflow)
        step_start = workflow.index(step_name)
        next_step = workflow.find("\n      - name:", step_start + len(step_name))
        base_step = workflow[step_start: next_step if next_step >= 0 else len(workflow)]
        self.assertNotIn("\n        if:", base_step)
        self.assertIn("jra_base_provisional_ranking.json", base_step)
        final_start = workflow.index("      - name: Build final provisional ability ranking")
        final_end = workflow.find("\n      - name:", final_start + 1)
        final_step = workflow[final_start: final_end if final_end >= 0 else len(workflow)]
        self.assertIn("BASE_ARGS+=(--base-ranking jra_base_provisional_ranking.json)", final_step)
        self.assertIn(chr(34) + "${BASE_ARGS[@]}" + chr(34), final_step)

    def test_two_year_old_opponent_confidence_preserves_one_start_peak(self):
        horse_strength = {
            "reference_race_count": 1,
            "scored_reference_race_count": 0,
            "opponent_level_coverage": 0.0,
            "reference_races": [],
        }
        confidence = ranking.opponent_evidence_confidence(horse_strength, 1)
        self.assertEqual(confidence["reliability"], 0.25)
        self.assertEqual(
            ranking.combine_two_year_old_ability_score(78.0, 58.0, confidence["reliability"]),
            76.0,
        )

    def test_two_year_old_opponent_confidence_one_start_with_some_evidence(self):
        horse_strength = {
            "reference_race_count": 1,
            "scored_reference_race_count": 1,
            "opponent_level_coverage": 0.8,
            "reference_races": [{
                "race_strength_score": 58.0,
                "race_strength_confidence": "中",
                "race_strength_coverage": 0.6,
            }],
        }
        confidence = ranking.opponent_evidence_confidence(horse_strength, 1)
        self.assertEqual(confidence["reliability"], 0.50)
        self.assertEqual(
            ranking.combine_two_year_old_ability_score(78.0, 58.0, confidence["reliability"]),
            74.0,
        )

    def test_two_year_old_opponent_confidence_multi_start_complete_evidence(self):
        horse_strength = {
            "reference_race_count": 3,
            "scored_reference_race_count": 3,
            "opponent_level_coverage": 1.0,
            "reference_races": [
                {"race_strength_score": 60.0, "race_strength_confidence": "高", "race_strength_coverage": 0.8},
                {"race_strength_score": 70.0, "race_strength_confidence": "高", "race_strength_coverage": 0.9},
                {"race_strength_score": 80.0, "race_strength_confidence": "中", "race_strength_coverage": 0.7},
            ],
        }
        confidence = ranking.opponent_evidence_confidence(horse_strength, 3)
        self.assertEqual(confidence["reliability"], 1.0)
        self.assertEqual(
            ranking.combine_two_year_old_ability_score(78.0, 58.0, confidence["reliability"]),
            70.0,
        )

    def test_two_year_old_confidence_weights_match_all_four_tiers(self):
        expected = {0.25: 76.0, 0.50: 74.0, 0.75: 72.0, 1.00: 70.0}
        for reliability, score in expected.items():
            with self.subTest(reliability=reliability):
                self.assertEqual(
                    ranking.combine_two_year_old_ability_score(78.0, 58.0, reliability),
                    score,
                )

    def test_multi_start_partial_coverage_requires_verified_components(self):
        horse_strength = {
            "reference_race_count": 4,
            "scored_reference_race_count": 3,
            "opponent_level_coverage": 0.75,
            "reference_races": [
                {"race_strength_score": 60.0, "race_strength_confidence": "高", "race_strength_coverage": 0.2},
                {"race_strength_score": 65.0, "race_strength_confidence": "高", "race_strength_coverage": 0.2},
                {"race_strength_score": 70.0, "race_strength_confidence": "高", "race_strength_coverage": 0.2},
            ],
        }
        confidence = ranking.opponent_evidence_confidence(horse_strength, 4)
        self.assertEqual(confidence["reliability"], 0.50)

    def test_multi_start_partial_coverage_with_verified_components_is_075(self):
        horse_strength = {
            "reference_race_count": 4,
            "scored_reference_race_count": 3,
            "opponent_level_coverage": 0.75,
            "reference_races": [
                {"race_strength_score": 60.0, "race_strength_confidence": "高", "race_strength_coverage": 0.7},
                {"race_strength_score": 65.0, "race_strength_confidence": "高", "race_strength_coverage": 0.8},
                {"race_strength_score": 70.0, "race_strength_confidence": "高", "race_strength_coverage": 0.9},
            ],
        }
        confidence = ranking.opponent_evidence_confidence(horse_strength, 4)
        self.assertEqual(confidence["reliability"], 0.75)

    def test_low_opponent_score_is_not_itself_treated_as_missing_evidence(self):
        horse_strength = {
            "reference_race_count": 1,
            "scored_reference_race_count": 1,
            "opponent_level_coverage": 1.0,
            "reference_races": [{
                "race_strength_score": 35.0,
                "race_strength_confidence": "高",
                "race_strength_coverage": 0.8,
            }],
        }
        confidence = ranking.opponent_evidence_confidence(horse_strength, 1)
        self.assertEqual(confidence["reliability"], 0.75)
        self.assertEqual(
            ranking.combine_two_year_old_ability_score(85.0, 35.0, confidence["reliability"]),
            70.0,
        )

    def test_complete_field_ranking_assigns_system_position_without_fabricating_missing_score(self):
        rows = [
            {"horse_number": 1, "horse_name": "未採点A", "provisional_score": None},
            {"horse_number": 2, "horse_name": "採点B", "provisional_score": 75.0,
             "past_run_average": 72.0, "past_run_peak": 80.0},
            {"horse_number": 3, "horse_name": "採点C", "provisional_score": 82.0,
             "past_run_average": 70.0, "past_run_peak": 90.0},
            {"horse_number": 4, "horse_name": "未採点D", "provisional_score": None},
        ]
        result = ranking.rank_complete_field(rows)
        self.assertEqual([row["horse_number"] for row in result], [3, 2, 1, 4])
        self.assertEqual([row["rank"] for row in result], [1, 2, 3, 4])
        self.assertEqual([row["ranking_score_status"] for row in result],
                         ["scored", "scored",
                          "unscored_no_verified_ability_score",
                          "unscored_no_verified_ability_score"])
        self.assertIsNone(result[2]["provisional_score"])
        self.assertIsNone(result[3]["provisional_score"])

if __name__=="__main__": unittest.main()
