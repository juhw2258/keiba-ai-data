import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import new_oakes_ai


class NewOakesPipelineTests(unittest.TestCase):
    def setUp(self):
        self.race = {
            "date": "20261227", "venue": "中山", "race_number": 9,
            "race_title": "3歳以上1勝クラス",
            "conditions": {"surface": "芝", "distance_m": 1600, "direction": "右", "course_variant": "外"},
            "pace_forecast": {"scenario": "ミドルペース想定", "coverage": 1.0, "notes": "先行2頭"},
            "opponent_level_coverage": 1.0,
            "ranking": [
                {"horse_number": 1, "horse_name": "テストホースA", "provisional_score": 88.0,
                 "rank": 1, "condition_fit_score": 88, "draw_fit_score": 82,
                 "past_run_average": 85, "past_run_peak": 91, "opponent_level_average": 82,
                 "opponent_level_peak": 87, "running_style": "先行", "pace_fit_score": 78,
                 "workout_score": 90, "workout_confidence": 0.9,
                 "past_runs": [{"score": 91, "evidence": {"missing_evidence": []}}]},
                {"horse_number": 2, "horse_name": "テストホースB", "provisional_score": 84.0,
                 "rank": 2, "condition_fit_score": 78, "draw_fit_score": 72,
                 "past_run_average": 82, "past_run_peak": 88, "opponent_level_average": 80,
                 "opponent_level_peak": 85, "running_style": "差し", "pace_fit_score": 82,
                 "workout_score": 80, "workout_confidence": 0.8,
                 "past_runs": [{"score": 88, "evidence": {"missing_evidence": []}}]},
                {"horse_number": 3, "horse_name": "テストホースC", "provisional_score": 78.0,
                 "rank": 3, "condition_fit_score": 76, "draw_fit_score": 70,
                 "past_run_average": 76, "past_run_peak": 83, "opponent_level_average": 75,
                 "opponent_level_peak": 81, "running_style": "追込", "pace_fit_score": 74,
                 "workout_score": 75, "workout_confidence": 0.7,
                 "past_runs": [{"score": 83, "evidence": {"missing_evidence": []}}]},
            ],
        }
        self.data = {
            "market": {"horses": {"1": {"win_odds": 2.4}, "2": {"win_odds": 4.8}, "3": {"win_odds": 12.0}}},
            "workouts": {"horses": {}}, "workout_videos": {"horses": {}},
            "bias": {"races": {"20261227|中山|9": {"bias": {"front": 1.5, "closer": -0.5}, "note": "当日確認"}}},
            "track_conditions": {"venues": {}}, "calibration": {}, "source_date": "20261227",
        }

    def build(self):
        return new_oakes_ai.build_new_oakes_race(self.race, self.data)

    def test_runs_only_stages_2_to_12_and_preserves_stage1_exactly(self):
        result = self.build()
        self.assertEqual(result["stage_count"], 12)
        self.assertEqual([x["stage"] for x in result["stage_status"]], list(range(2, 13)))
        self.assertFalse(result["stage1"]["recalculated"])
        scores = {str(h["horse_number"]): h["final_score"] for h in result["ranking"]}
        ranks = {str(h["horse_number"]): h["stage1_rank"] for h in result["ranking"]}
        self.assertEqual(scores, {"1": 88.0, "2": 84.0, "3": 78.0})
        self.assertEqual(ranks, {"1": 1, "2": 2, "3": 3})
        self.assertTrue(all(h["stage1_score_preserved"] for h in result["ranking"]))

    def test_final_purchase_order_contains_every_runner_once(self):
        result = self.build()
        order = [str(x["horse_number"]) for x in result["purchase_order"]]
        self.assertEqual(set(order), {"1", "2", "3"})
        self.assertEqual(len(order), 3)
        self.assertTrue(result["stage12"]["all_runners_included"])
        self.assertEqual(result["stage12"]["buy_cutoff_after"], 3)

    def test_opponent_and_workout_reports_are_not_double_counted(self):
        result = self.build()
        stages = {x["stage"]: x for x in result["stage_status"]}
        self.assertFalse(stages[8]["score_added_again"])
        self.assertFalse(stages[9]["score_added_to_ability_again"])
        self.assertEqual(len(stages[8]["ranking"]), 3)
        self.assertEqual(len(stages[9]["ranking"]), 3)

    def test_uncalibrated_probabilities_do_not_create_ev_or_hole_s(self):
        result = self.build()
        self.assertFalse(result["probability_calibrated"])
        self.assertIsNone(result["roles"]["expected_value_s"])
        self.assertIsNone(result["roles"]["hole_s"])
        self.assertIsNone(result["roles"]["win_bet"])

    def test_missing_evidence_is_retained_in_rankings_not_dropped(self):
        self.race["ranking"][2]["workout_score"] = None
        self.race["ranking"][2]["opponent_level_average"] = None
        result = self.build()
        stage8 = next(x for x in result["stage_status"] if x["stage"] == 8)
        stage9 = next(x for x in result["stage_status"] if x["stage"] == 9)
        self.assertEqual(len(stage8["ranking"]), 3)
        self.assertEqual(len(stage9["ranking"]), 3)
        self.assertEqual(stage8["ranking"][-1]["evidence_status"], "not_available")
        self.assertEqual(stage9["ranking"][-1]["evidence_status"], "not_available")

    def test_duplicate_runner_numbers_fail_closed(self):
        self.race["ranking"][2]["horse_number"] = 2
        with self.assertRaises(ValueError):
            self.build()

    def test_markdown_has_required_final_section_and_all_horses(self):
        result = self.build()
        report = new_oakes_ai.render_markdown(result)
        self.assertIn("12 最終印（実際の購入順）", report)
        self.assertIn("テストホースA", report)
        self.assertIn("テストホースB", report)
        self.assertIn("テストホースC", report)


if __name__ == "__main__":
    unittest.main()
