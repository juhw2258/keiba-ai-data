import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_classic_prediction as classic


class ClassicPredictionTests(unittest.TestCase):
    def test_plackett_luce_probabilities_sum_to_one(self):
        probs = classic.stable_softmax([90, 80, 70, 60])
        win, top3 = classic.simulated_top3(probs, 123, trials=4000)
        self.assertAlmostEqual(sum(win), 1.0, places=6)
        self.assertTrue(all(0 <= x <= 1 for x in top3))
        self.assertTrue(all(t >= w for t, w in zip(top3, win)))
        self.assertGreater(win[0], win[-1])

    def test_missing_market_does_not_invent_ev_or_roles(self):
        race = {
            "date": "2026-12-20", "venue": "中山", "race_number": 9,
            "conditions": {"surface": "芝", "distance_m": 1800},
            "pace_forecast": {"scenario": "ミドルペース想定"},
            "opponent_level_coverage": 1.0,
            "ranking": [
                {"horse_number": 1, "horse_name": "A", "provisional_score": 90,
                 "condition_adjusted_score": 90, "past_run_average": 85,
                 "past_run_peak": 92, "opponent_level_average": 80,
                 "opponent_level_peak": 90, "running_style": "先行"},
                {"horse_number": 2, "horse_name": "B", "provisional_score": 80,
                 "condition_adjusted_score": 80, "past_run_average": 78,
                 "past_run_peak": 82, "opponent_level_average": 70,
                 "opponent_level_peak": 82, "running_style": "差し"},
                {"horse_number": 3, "horse_name": "C", "provisional_score": 70,
                 "condition_adjusted_score": 70, "past_run_average": 69,
                 "past_run_peak": 73, "opponent_level_average": 68,
                 "opponent_level_peak": 74, "running_style": "追込"},
            ],
        }
        result = classic.build_race(race, 0, {}, {}, {}, {}, {}, {}, "2026-12-20")
        self.assertEqual(result["roles"]["expected_value_s"], None)
        self.assertEqual(result["roles"]["hole_s"], None)
        self.assertTrue(all(x["expected_value"] is None for x in result["ranking"]))
        self.assertLessEqual(len(result["buy_line"]), 5)
        self.assertFalse(result["complete"])
        self.assertFalse(result["execution_complete"])
        self.assertFalse(result["evidence_complete"])
        self.assertEqual(result["stage_status"][9]["name"], "勝率・3着以内率")
        self.assertEqual(result["stage_status"][9]["status"], "complete")
        self.assertEqual(result["stage_status"][10]["status"], "pending_assistant_judgment")
        self.assertEqual(result["assistant_judgment_status"], "pending")
        self.assertEqual(result["final_marks"], [])
        self.assertEqual(result["buy_line"], [])

    def test_assistant_cannot_certify_ev_or_hole_s_from_uncalibrated_probabilities(self):
        result = {
            "date": "2026-12-20", "venue": "中山", "race_number": 9,
            "probability_calibrated": False,
            "ranking": [
                {"horse_number": 1, "horse_name": "A", "win_odds": 12.0,
                 "win_probability": 0.20, "market_implied_probability": 1 / 12,
                 "expected_value": 2.4, "top3_probability": 0.35,
                 "opponent_level_average": 80},
                {"horse_number": 2, "horse_name": "B"},
            ],
            "stage_status": [{"stage": 10}, {"stage": 11}, {"stage": 12}, {"stage": 13}],
        }
        decision = {
            "race_key": "2026-12-20|中山|9",
            "stage11": {"integrated_assessment": "総合", "race_confidence_grade": "B", "race_shape": "平均"},
            "stage12": {"axis": ["1", "2"], "expected_value_s": "1", "win_bet": None,
                        "hole_s": None, "one_change_longshot": None, "pico": [], "secondary": []},
            "stage13": {"purchase_order": ["1", "2"], "buy_cutoff_after": 1,
                        "marks": {"1": "◎", "2": "△"}, "conclusion": "購入"},
        }
        with self.assertRaisesRegex(ValueError, "uncalibrated probabilities"):
            classic.finalize_with_assistant_decision(result, decision)

    def test_market_odds_required_for_expected_value_and_hole_roles(self):
        race = {
            "date": "2026-12-20", "venue": "中山", "race_number": 9,
            "conditions": {"surface": "芝", "distance_m": 1800},
            "pace_forecast": {"scenario": "ミドルペース想定"},
            "opponent_level_coverage": 1.0,
            "ranking": [
                {"horse_number": 1, "horse_name": "A", "provisional_score": 92,
                 "condition_adjusted_score": 92, "past_run_average": 88,
                 "past_run_peak": 95, "opponent_level_average": 85,
                 "opponent_level_peak": 92, "running_style": "先行"},
                {"horse_number": 2, "horse_name": "B", "provisional_score": 82,
                 "condition_adjusted_score": 82, "past_run_average": 80,
                 "past_run_peak": 84, "opponent_level_average": 75,
                 "opponent_level_peak": 86, "running_style": "差し"},
                {"horse_number": 3, "horse_name": "C", "provisional_score": 75,
                 "condition_adjusted_score": 75, "past_run_average": 74,
                 "past_run_peak": 80, "opponent_level_average": 74,
                 "opponent_level_peak": 82, "running_style": "追込"},
            ],
        }
        market = {"horses": {"1": {"win_odds": 2.0}, "2": {"win_odds": 9.0}, "3": {"win_odds": 30.0}}}
        result = classic.build_race(race, 0, market, {}, {}, {}, {}, {}, "2026-12-20")
        self.assertTrue(all(x["expected_value"] is not None for x in result["ranking"]))
        self.assertTrue(all(x["win_probability"] is not None for x in result["ranking"]))
        self.assertLessEqual(len(result["buy_line"]), 5)

    def test_official_track_condition_data_is_attached_only_for_matching_date(self):
        race = {
            "date": "2026-12-20", "venue": "中山", "race_number": 9,
            "conditions": {"surface": "芝", "distance_m": 1800, "direction": "右"},
            "pace_forecast": {"scenario": "ミドルペース想定"},
            "opponent_level_coverage": 1.0,
            "ranking": [
                {"horse_number": 1, "horse_name": "A", "provisional_score": 90,
                 "condition_adjusted_score": 90, "past_run_average": 85,
                 "past_run_peak": 92, "opponent_level_average": 80,
                 "opponent_level_peak": 90, "gate_number": 1, "carried_weight": 56.0},
                {"horse_number": 2, "horse_name": "B", "provisional_score": 80,
                 "condition_adjusted_score": 80, "past_run_average": 78,
                 "past_run_peak": 82, "opponent_level_average": 70,
                 "opponent_level_peak": 82, "gate_number": 2, "carried_weight": 56.0},
                {"horse_number": 3, "horse_name": "C", "provisional_score": 70,
                 "condition_adjusted_score": 70, "past_run_average": 69,
                 "past_run_peak": 73, "opponent_level_average": 68,
                 "opponent_level_peak": 74, "gate_number": 3, "carried_weight": 56.0},
            ],
        }
        conditions = {"venues": {"中山": {
            "meeting_date": "2026-12-20", "course_usage_code": "A",
            "cushion_value": 9.7, "turf_condition": "内柵沿いに傷みがあります。",
            "moisture": {"turf": {"goal": 11.1, "fourth_corner": 13.2}},
        }}}
        result = classic.build_race(race, 0, {}, {}, {}, {}, conditions, {}, "2026-12-20")
        self.assertEqual(result["coverage"]["official_track_conditions"], "matched")
        self.assertEqual(result["official_track_conditions"]["course_usage_code"], "A")
        self.assertTrue(result["stage_status"][3]["course_fields_present"])

    def test_entry_field_coverage_is_reported_from_jra_card_fields(self):
        race = {
            "date": "2026-12-20", "venue": "中山", "race_number": 9,
            "conditions": {"surface": "芝", "distance_m": 1800, "direction": "右", "course_variant": "A"},
            "pace_forecast": {"scenario": "ミドルペース想定"},
            "opponent_level_coverage": 1.0,
            "ranking": [
                {"horse_number": 1, "horse_name": "A", "provisional_score": 90,
                 "condition_adjusted_score": 90, "past_run_average": 85, "past_run_peak": 92,
                 "opponent_level_average": 80, "opponent_level_peak": 90, "gate_number": 1,
                 "carried_weight": 56.0, "jockey": "騎手A", "horse_weight": 480},
                {"horse_number": 2, "horse_name": "B", "provisional_score": 80,
                 "condition_adjusted_score": 80, "past_run_average": 78, "past_run_peak": 82,
                 "opponent_level_average": 70, "opponent_level_peak": 82, "gate_number": 2,
                 "carried_weight": 55.0, "jockey": "騎手B", "horse_weight": 460},
                {"horse_number": 3, "horse_name": "C", "provisional_score": 70,
                 "condition_adjusted_score": 70, "past_run_average": 69, "past_run_peak": 73,
                 "opponent_level_average": 68, "opponent_level_peak": 74, "gate_number": 3,
                 "carried_weight": 57.0, "jockey": "騎手C", "horse_weight": 500},
            ],
        }
        bias = {"surface_races": {"2026-12-20|中山|芝": {
            "bias": {"front": 1.5, "closer": -0.5}, "note": "当日確認"}}}
        result = classic.build_race(race, 0, {}, {}, {}, bias, {}, {}, "2026-12-20")
        stage4 = result["stage_status"][3]
        self.assertEqual(stage4["gate_coverage"], 1.0)
        self.assertEqual(stage4["carried_weight_coverage"], 1.0)
        self.assertEqual(stage4["jockey_coverage"], 1.0)
        self.assertEqual(stage4["horse_weight_coverage"], 1.0)
        self.assertTrue(stage4["course_fields_present"])

    def test_stage_eight_reports_verified_direct_matchups(self):
        race = {
            "date": "2026-12-20", "venue": "中山", "race_number": 9,
            "conditions": {"surface": "芝", "distance_m": 1800, "direction": "右", "course_variant": "A"},
            "pace_forecast": {"scenario": "ミドルペース想定"},
            "opponent_level_coverage": 1.0,
            "ranking": [
                {"horse_number": 1, "horse_name": "A", "provisional_score": 90,
                 "condition_adjusted_score": 90, "past_run_average": 85, "past_run_peak": 92,
                 "opponent_level_average": 80, "opponent_level_peak": 90,
                 "direct_head_to_head_count": 2, "direct_head_to_head_score": 75},
                {"horse_number": 2, "horse_name": "B", "provisional_score": 80,
                 "condition_adjusted_score": 80, "past_run_average": 78, "past_run_peak": 82,
                 "opponent_level_average": 70, "opponent_level_peak": 82,
                 "direct_head_to_head_count": 2, "direct_head_to_head_score": 25},
                {"horse_number": 3, "horse_name": "C", "provisional_score": 70,
                 "condition_adjusted_score": 70, "past_run_average": 69, "past_run_peak": 73,
                 "opponent_level_average": 68, "opponent_level_peak": 74},
            ],
        }
        result = classic.build_race(race, 0, {}, {}, {}, {}, {}, {}, "2026-12-20")
        stage8 = result["stage_status"][7]
        self.assertEqual(stage8["direct_head_to_head_horses"], 2)
        self.assertEqual(stage8["direct_head_to_head_comparisons"], 2)

    def test_hanshin_turf_inner_outer_bias_uses_jra_distance_classification(self):
        override = {"surface_races": {
            "2026-12-20|阪神|芝": {
                "bias": {"front": 0.0, "closer": 0.0},
                "note": "ユーザー確認：内回りイン前／外回り外差し",
            }
        }}
        inner = {"date": "20261220", "venue": "阪神", "race_number": 8,
                 "conditions": {"surface": "芝", "distance_m": 2000}}
        outer = {"date": "20261220", "venue": "阪神", "race_number": 11,
                 "conditions": {"surface": "芝", "distance_m": 1600}}
        ambiguous = {"date": "20261220", "venue": "阪神", "race_number": 9,
                     "conditions": {"surface": "芝", "distance_m": 1400}}
        ib, _, istatus = classic.track_bias_for_race(inner, override)
        ob, _, ostatus = classic.track_bias_for_race(outer, override)
        ab, _, astatus = classic.track_bias_for_race(ambiguous, override)
        self.assertEqual(classic.hanshin_turf_variant(inner), "inner")
        self.assertEqual(classic.hanshin_turf_variant(outer), "outer")
        self.assertIsNone(classic.hanshin_turf_variant(ambiguous))
        self.assertGreater(ib["front"], ib["closer"])
        self.assertGreater(ob["closer"], ob["front"])
        self.assertEqual(istatus, "verified_override")
        self.assertEqual(ostatus, "verified_override")
        self.assertEqual(astatus, "verified_override_variant_unresolved")
        self.assertEqual(ab, {"front": 0.0, "closer": 0.0})

    def test_reference_and_pace_stages_are_not_applicable_for_debutant_only_field(self):
        race = {
            "date": "2026-12-20", "venue": "中山", "race_number": 5,
            "race_title": "2歳新馬",
            "conditions": {"surface": "芝", "distance_m": 1600},
            "pace_forecast": {"scenario": "材料不足"},
            "opponent_level_coverage": 0.0,
            "ranking": [
                {"horse_number": i, "horse_name": f"Debut{i}",
                 "provisional_score": 70+i, "condition_adjusted_score": 70+i,
                 "past_run_average": None, "past_run_peak": None,
                 "opponent_level_average": None, "opponent_level_peak": None,
                 "workout_score": 80, "workout_confidence": 0.4}
                for i in range(1, 6)
            ],
        }
        result = classic.build_race(race, 0, {}, {}, {}, {}, {}, {}, "2026-12-20")
        stages = {x["stage"]: x["status"] for x in result["stage_status"]}
        for stage in (3, 5, 6, 8):
            self.assertEqual(stages[stage], "not_applicable_newcomers")

    def test_current_venue_bias_is_not_mislabeled_as_day_verified(self):
        race = {"venue": "阪神", "conditions": {"surface": "ダート"}}
        bias, note, status = classic.track_bias_for_race(race, {})
        self.assertEqual(status, "saved_baseline_not_day_verified")
        self.assertEqual(bias["front"], 0.0)

    def test_saved_hanshin_turf_baseline_respects_inner_and_outer_courses(self):
        inner = {"venue": "阪神", "conditions": {"surface": "芝", "distance_m": 2000}}
        outer = {"venue": "阪神", "conditions": {"surface": "芝", "distance_m": 1600}}
        inner_bias, _, inner_status = classic.track_bias_for_race(inner, {})
        outer_bias, _, outer_status = classic.track_bias_for_race(outer, {})
        self.assertGreater(inner_bias["front"], inner_bias["closer"])
        self.assertGreater(outer_bias["closer"], outer_bias["front"])
        self.assertEqual(inner_status, "saved_baseline_not_day_verified")
        self.assertEqual(outer_status, "saved_baseline_not_day_verified")

    def test_saved_chukyo_turf_baseline_keeps_style_neutral_and_records_lane_note(self):
        race = {"venue": "中京", "conditions": {"surface": "芝"}}
        bias, note, status = classic.track_bias_for_race(race, {})
        self.assertEqual({k: bias[k] for k in ("front", "closer")},
                         {"front": 0.0, "closer": 0.0})
        self.assertIn("真ん中〜外", note)
        self.assertEqual(status, "saved_baseline_not_day_verified")

    def test_date_and_surface_specific_bias_is_verified(self):
        race = {"date": "20261220", "venue": "中山",
                "conditions": {"surface": "芝"}}
        override = {"surface_races": {
            "2026-12-20|中山|芝": {
                "bias": {"front": 1.5, "closer": -0.5},
                "note": "当日確認",
            }
        }}
        bias, note, status = classic.track_bias_for_race(race, override)
        self.assertEqual(status, "verified_override")
        self.assertEqual(bias["front"], 1.5)
        self.assertEqual(bias["closer"], -0.5)

    def test_explicit_day_bias_overrides_saved_baseline(self):
        race = {"date": "2026-12-20", "venue": "中山", "race_number": 9,
                "conditions": {"surface": "芝"}}
        override = {"races": {"2026-12-20|中山|9": {"bias": {"front": 3, "closer": -2}, "note": "当日内前"} }}
        bias, note, status = classic.track_bias_for_race(race, override)
        self.assertEqual(status, "verified_override")
        self.assertEqual(bias["front"], 3)

    def test_uncalibrated_probabilities_do_not_certify_ev_or_hole_roles(self):
        rows = [
            {"horse_name": "A", "final_score": 90, "win_probability": 0.20,
             "top3_probability": 0.25, "win_odds": 8.0, "market_implied_probability": 0.125,
             "expected_value": 1.6, "opponent_level_average": 70},
            {"horse_name": "B", "final_score": 80, "win_probability": 0.10,
             "top3_probability": 0.20, "win_odds": 20.0, "market_implied_probability": 0.05,
             "expected_value": 2.0, "opponent_level_average": 65},
        ]
        provisional = classic.role_selection(rows, calibrated=False)
        self.assertIsNone(provisional["expected_value_s"])
        self.assertIsNone(provisional["hole_s"])
        self.assertEqual(provisional["expected_value_candidate"]["horse_name"], "B")
        self.assertEqual(provisional["hole_candidate"]["horse_name"], "B")
        certified = classic.role_selection(rows, calibrated=True)
        self.assertEqual(certified["expected_value_s"]["horse_name"], "B")
        self.assertEqual(certified["hole_s"]["horse_name"], "B")

    def test_past_run_peak_is_used_to_retain_secondary_candidate_without_changing_ability_score(self):
        rows = [
            {"horse_number": i, "horse_name": str(i), "final_score": 100-i,
             "past_run_average": 80-i, "past_run_peak": 82-i,
             "field_ability_average": 90, "opponent_level_peak": 80,
             "win_probability": 0.2, "top3_probability": 0.10}
            for i in range(1, 7)
        ]
        rows[-1]["past_run_peak"] = 99
        rows[-1]["top3_probability"] = 0.01
        roles = classic.role_selection(rows)
        self.assertIn(rows[-1], roles["secondary_candidates"])
        self.assertEqual(rows[-1]["final_score"], 94)

    def test_axis_and_buy_line_are_deduplicated_and_limited(self):
        rows = [
            {"horse_number": i, "horse_name": str(i), "final_score": 100-i,
             "past_run_average": 90-i, "past_run_peak": 95-i,
             "opponent_level_peak": 80, "win_probability": 0.2}
            for i in range(1, 9)
        ]
        roles = classic.role_selection(rows)
        self.assertLessEqual(len(roles["axis"]), 3)
        self.assertLessEqual(len(roles["pico"]), 5)

    def test_local_purchase_priority_uses_conditions_peak_and_independent_workout(self):
        race = {
            "race_key": "2026-12-20|中山|9",
            "race_confidence_grade": "B",
            "race_shape": "ミドルペース",
            "probability_calibrated": False,
            "ranking": [
                {"horse_number": 1, "horse_name": "AbilityTop", "final_score": 90,
                 "condition_adjusted_score": 90, "past_run_average": 89,
                 "past_run_peak": 90, "top3_probability": 0.10,
                 "workout_score": 50, "win_probability": 0.2},
                {"horse_number": 2, "horse_name": "ConditionFit", "final_score": 88,
                 "condition_adjusted_score": 88, "past_run_average": 86,
                 "past_run_peak": 95, "top3_probability": 0.70,
                 "workout_score": 100, "win_probability": 0.2},
            ],
        }
        decision = classic.build_local_decision(race)
        self.assertEqual(decision["stage13"]["purchase_order"][0], "2")
        self.assertEqual(decision["stage13"]["purchase_order"], ["2", "1"])
        self.assertEqual(decision["stage12"]["axis"], ["2", "1"])
        self.assertIsNone(decision["stage12"]["expected_value_s"])
        self.assertIsNone(decision["stage12"]["hole_s"])

    def test_two_year_old_debut_maiden_workout_is_stronger_only_for_roles(self):
        rows = [
            {"horse_number": 1, "horse_name": "Ability", "final_score": 90,
             "condition_adjusted_score": 90, "past_run_average": 90,
             "past_run_peak": 90, "top3_probability": 0.20,
             "workout_score": 0, "win_probability": 0.2},
            {"horse_number": 2, "horse_name": "Workout", "final_score": 85,
             "condition_adjusted_score": 85, "past_run_average": 85,
             "past_run_peak": 90, "top3_probability": 0.20,
             "workout_score": 100, "win_probability": 0.2},
        ]
        ordinary = classic.build_local_decision({
            "race_key": "2026-12-20|中山|9", "race_title": "3歳以上1勝クラス",
            "ranking": [dict(h) for h in rows],
        })
        young = classic.build_local_decision({
            "race_key": "2026-12-20|中山|5", "race_title": "2歳未勝利",
            "ranking": [dict(h) for h in rows],
        })
        self.assertEqual(ordinary["stage13"]["purchase_order"][0], "1")
        self.assertEqual(young["stage13"]["purchase_order"][0], "2")
        # The local role ordering changes; the source ability scores do not.
        self.assertEqual(rows[0]["final_score"], 90)
        self.assertEqual(rows[1]["final_score"], 85)

    def test_probability_is_stable_for_same_race_identity(self):
        p = classic.stable_softmax([80, 79, 75])
        self.assertEqual(classic.simulated_top3(p, 20261220), classic.simulated_top3(p, 20261220))


    def test_final_roles_and_marks_require_explicit_assistant_decision(self):
        race = {
            "date": "2026-12-20", "venue": "中山", "race_number": 9,
            "conditions": {"surface": "芝", "distance_m": 1800},
            "pace_forecast": {"scenario": "ミドルペース想定"},
            "opponent_level_coverage": 1.0,
            "ranking": [
                {"horse_number": i, "horse_name": f"H{i}", "provisional_score": 90-i,
                 "condition_adjusted_score": 90-i, "past_run_average": 85-i,
                 "past_run_peak": 92-i, "opponent_level_average": 80-i,
                 "opponent_level_peak": 90-i, "condition_fit_score": 80,
                 "running_style": "先行"}
                for i in range(1, 5)
            ],
        }
        market = {"horses": {"3": {"win_odds": 20.0}, "4": {"win_odds": 30.0}}}
        calibration = {"validated": True, "race_count": 100, "temperature": 5.5}
        result = classic.build_race(race, 0, market, {}, {}, {}, {}, calibration, "2026-12-20")
        self.assertTrue(result["probability_calibrated"])
        self.assertEqual(result["assistant_judgment_status"], "pending")
        self.assertEqual(result["final_marks"], [])
        self.assertIsNone(result["roles"]["expected_value_s"])
        decision = {
            "race_key": "2026-12-20|中山|9",
            "stage11": {"integrated_assessment": "能力上位と展開適性を総合", "race_confidence_grade": "B", "race_shape": "ミドル"},
            "stage12": {"axis": [1, 2], "expected_value_s": 3, "win_bet": None,
                        "hole_s": 4, "one_change_longshot": None, "pico": [4], "secondary": [3, 4]},
            "stage13": {"purchase_order": [1, 2, 4, 3], "buy_cutoff_after": 3,
                        "marks": {"1": "◎", "2": "○", "3": "△", "4": "☆"},
                        "conclusion": "軸2頭を中心に3頭まで購入"},
        }
        done = classic.finalize_with_assistant_decision(result, decision)
        self.assertEqual(done["assistant_judgment_status"], "complete")
        self.assertEqual(done["assistant_judgment"]["status"], "complete")
        self.assertTrue(done["execution_complete"])
        self.assertEqual(done["buy_line"], ["H1", "H2", "H4"])
        self.assertEqual([x["horse_name"] for x in done["final_marks"]], ["H1", "H2", "H4", "H3"])
        self.assertTrue(done["ranking"][3]["roles"]["hole_s"])
        self.assertTrue(all(x["status"] == "complete" for x in done["stage_status"][9:]))

    def test_assistant_decision_rejects_incomplete_purchase_order(self):
        race = {"date": "2026-12-20", "venue": "中山", "race_number": 9,
                "ranking": [{"horse_number": 1, "horse_name": "A", "provisional_score": 80,
                             "condition_adjusted_score": 80}]}
        result = classic.build_race(race, 0, {}, {}, {}, {}, {}, {}, "2026-12-20")
        decision = {
            "race_key": "2026-12-20|中山|9",
            "stage11": {}, "stage12": {"axis": [1]},
            "stage13": {"purchase_order": [], "buy_cutoff_after": 0, "marks": {"1": ""}},
        }
        with self.assertRaises(ValueError):
            classic.finalize_with_assistant_decision(result, decision)


    def test_integer_mark_keys_are_normalized(self):
        race = {"date": "2026-12-20", "venue": "中山", "race_number": 9,
                "ranking": [{"horse_number": 1, "horse_name": "A", "provisional_score": 80},
                            {"horse_number": 2, "horse_name": "B", "provisional_score": 70}]}
        result = classic.build_race(race, 0, {}, {}, {}, {}, {}, {}, "2026-12-20")
        decision = {
            "race_key": "2026-12-20|中山|9",
            "stage11": {"integrated_assessment": "統合評価", "race_confidence_grade": "C", "race_shape": "平均"},
            "stage12": {"axis": [1, 2]},
            "stage13": {"purchase_order": [1, 2], "buy_cutoff_after": 1,
                        "marks": {1: "◎", 2: "△"}, "conclusion": "1頭購入"},
        }
        done = classic.finalize_with_assistant_decision(result, decision)
        self.assertEqual([x["mark"] for x in done["final_marks"]], ["◎", "△"])
        self.assertEqual(done["buy_line"], ["A"])

    def test_assistant_decision_rejects_invalid_confidence_and_duplicate_axis(self):
        race = {"date": "2026-12-20", "venue": "中山", "race_number": 9,
                "ranking": [{"horse_number": 1, "horse_name": "A", "provisional_score": 80},
                            {"horse_number": 2, "horse_name": "B", "provisional_score": 70}]}
        result = classic.build_race(race, 0, {}, {}, {}, {}, {}, {}, "2026-12-20")
        decision = {
            "race_key": "2026-12-20|中山|9",
            "stage11": {"integrated_assessment": "統合評価", "race_confidence_grade": "S", "race_shape": "平均"},
            "stage12": {"axis": [1, 1]},
            "stage13": {"purchase_order": [1, 2], "buy_cutoff_after": 1,
                        "marks": {"1": "◎", "2": "△"}},
        }
        with self.assertRaises(ValueError):
            classic.finalize_with_assistant_decision(result, decision)

    def test_assistant_decision_rejects_unknown_race_identity(self):
        race = {"date": "2026-12-20", "venue": "中山", "race_number": 9,
                "ranking": [{"horse_number": 1, "horse_name": "A", "provisional_score": 80},
                            {"horse_number": 2, "horse_name": "B", "provisional_score": 70}]}
        result = classic.build_race(race, 0, {}, {}, {}, {}, {}, {}, "2026-12-20")
        decision = {
            "race_key": "2026-12-20|東京|9",
            "stage11": {"integrated_assessment": "統合評価", "race_confidence_grade": "B", "race_shape": "平均"},
            "stage12": {"axis": [1, 2]},
            "stage13": {"purchase_order": [1, 2], "buy_cutoff_after": 1,
                        "marks": {"1": "◎", "2": "△"}},
        }
        with self.assertRaises(ValueError):
            classic.finalize_with_assistant_decision(result, decision)


    def test_default_cli_uses_local_rules_without_api_key(self):
        race = {
            "date": "2026-12-20", "venue": "中山", "race_number": 9,
            "conditions": {"surface": "芝", "distance_m": 1800},
            "pace_forecast": {"scenario": "ミドルペース想定", "coverage": 1.0},
            "opponent_level_coverage": 1.0,
            "ranking": [
                {"horse_number": 1, "horse_name": "A", "provisional_score": 90,
                 "condition_adjusted_score": 90, "past_run_average": 85, "past_run_peak": 92,
                 "opponent_level_average": 80, "opponent_level_peak": 90},
                {"horse_number": 2, "horse_name": "B", "provisional_score": 80,
                 "condition_adjusted_score": 80, "past_run_average": 78, "past_run_peak": 82,
                 "opponent_level_average": 70, "opponent_level_peak": 82},
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            ranking_path = Path(directory) / "ranking.json"
            output_path = Path(directory) / "output.json"
            ranking_path.write_text(json.dumps({"races": [race]}), encoding="utf-8")
            argv = ["jra_classic_prediction.py", "--ranking", str(ranking_path),
                    "--output", str(output_path)]
            with patch.object(sys, "argv", argv), patch.dict(os.environ, {}, clear=True):
                classic.main()
            output = json.loads(output_path.read_text(encoding="utf-8"))
        final_race = output["races"][0]
        self.assertEqual(output["stage_count"], 13)
        self.assertEqual(output["decision_stages"], [11, 12, 13])
        self.assertEqual(output["decision_engine"], "local_rules_no_external_api")
        self.assertEqual(final_race["assistant_judgment"]["decision_source"], "local_rules")
        self.assertTrue(final_race["execution_complete"])
        self.assertEqual([x["status"] for x in final_race["stage_status"][9:]],
                         ["complete", "complete", "complete", "complete"])
        self.assertIsNone(final_race["conclusion"]["expected_value_s"])
        self.assertIsNone(final_race["conclusion"]["hole_s"])
        self.assertLessEqual(len(final_race["buy_line"]), 5)


if __name__ == "__main__":
    unittest.main()
