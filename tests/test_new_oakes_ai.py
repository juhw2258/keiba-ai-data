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
            "pace_forecast": {"scenario": "平均ペース", "coverage": 1.0, "notes": "先行2頭"},
            "opponent_level_coverage": 1.0,
            "ranking": [
                {"horse_number": 1, "horse_name": "テストホースA", "final_score": 88.0,
                 "classic_rank": 1, "condition_adjusted_score": 88.0, "past_run_average": 85,
                 "past_run_peak": 91, "opponent_level_average": 82, "opponent_level_peak": 87,
                 "running_style": "先行", "workout_score": 90, "workout_confidence": 0.9},
                {"horse_number": 2, "horse_name": "テストホースB", "final_score": 84.0,
                 "classic_rank": 2, "condition_adjusted_score": 84.0, "past_run_average": 82,
                 "past_run_peak": 88, "opponent_level_average": 80, "opponent_level_peak": 85,
                 "running_style": "差し", "workout_score": 80, "workout_confidence": 0.8},
                {"horse_number": 3, "horse_name": "テストホースC", "final_score": 78.0,
                 "classic_rank": 3, "condition_adjusted_score": 78.0, "past_run_average": 76,
                 "past_run_peak": 83, "opponent_level_average": 75, "opponent_level_peak": 81,
                 "running_style": "追込", "workout_score": 75, "workout_confidence": 0.7},
            ],
        }
        self.data = {
            "market": {"horses": {"1": {"win_odds": 2.4}, "2": {"win_odds": 4.8}, "3": {"win_odds": 12.0}}},
            "workouts": {"horses": {}}, "workout_videos": {"horses": {}},
            "bias": {"races": {"20261227|中山|9": {"bias": {"front": 1.5, "closer": -0.5}, "note": "当日確認"}}},
            "track_conditions": {"venues": {}}, "calibration": {}, "source_date": "20261227",
        }

    def test_runs_only_stages_2_to_12_and_keeps_stage1_scores(self):
        result = new_oakes_ai.build_new_oakes_race(self.race, self.data)
        self.assertEqual(result["stage_count"], 12)
        self.assertEqual([x["stage"] for x in result["stage_status"]], list(range(2, 13)))
        self.assertEqual(result["stage1"]["recalculated"], False)
        scores = {str(h["horse_number"]): h["final_score"] for h in result["ranking"]}
        self.assertEqual(scores, {"1": 88.0, "2": 84.0, "3": 78.0})

    def test_final_purchase_order_contains_every_runner_once(self):
        result = new_oakes_ai.build_new_oakes_race(self.race, self.data)
        order = [str(x["horse_number"]) for x in result["purchase_order"]]
        self.assertEqual(set(order), {"1", "2", "3"})
        self.assertEqual(len(order), 3)
        self.assertTrue(result["stage12"]["all_runners_included"])

    def test_opponent_and_workout_reports_are_not_double_counted(self):
        result = new_oakes_ai.build_new_oakes_race(self.race, self.data)
        stages = {x["stage"]: x for x in result["stage_status"]}
        self.assertFalse(stages[8]["score_added_again"])
        self.assertFalse(stages[9]["score_added_to_ability_again"])


if __name__ == "__main__":
    unittest.main()
