import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_workout_scoring as workout


class WorkoutScoringTests(unittest.TestCase):
    def test_component_weights_follow_user_priority(self):
        self.assertGreater(workout.WEIGHTS["chase"], workout.WEIGHTS["partner"])
        self.assertGreater(workout.WEIGHTS["partner"], workout.WEIGHTS["finish"])
        self.assertAlmostEqual(sum(workout.WEIGHTS.values()), 1.0)

    def test_missing_components_are_not_filled(self):
        score, evidence = workout.score_session({"chase_gain_lengths": 1.0})
        self.assertIsNone(score)
        self.assertEqual(evidence["status"], "insufficient_verified_evidence")

    def test_partner_result_adjusts_partner_quality(self):
        fast = workout.partner_score({"partner_level_score": 80, "partner_result": "先着"})
        slow = workout.partner_score({"partner_level_score": 80, "partner_result": "遅れ"})
        self.assertEqual(fast - slow, 16)

    def test_latest_two_workouts_are_weighted_and_future_is_excluded(self):
        data = {"horses": {"1": {"workouts": [
            {"date": "2026-12-01", "chase_score": 80, "partner_level_score": 80,
             "finish_score": 80, "total_time_score": 80, "final_work_score": 80,
             "condition_fit_score": 80},
            {"date": "2026-12-15", "chase_score": 100, "partner_level_score": 100,
             "finish_score": 100, "total_time_score": 100, "final_work_score": 100,
             "condition_fit_score": 100},
            {"date": "2026-12-25", "chase_score": 20, "partner_level_score": 20,
             "finish_score": 20, "total_time_score": 20, "final_work_score": 20,
             "condition_fit_score": 20},
        ]}}}
        result = workout.build(data, "2026-12-20")["horses"]["1"]
        self.assertEqual(result["score"], 94.0)
        self.assertEqual(result["verified_sessions"], 2)
        self.assertEqual(result["latest_date"], "2026-12-15")

    def test_old_workout_is_excluded(self):
        data = {"horses": {"1": {"workouts": [
            {"date": "2026-10-01", "chase_score": 90, "partner_level_score": 90,
             "finish_score": 90, "total_time_score": 90}
        ]}}}
        self.assertIsNone(workout.build(data, "2026-12-20")["horses"]["1"]["score"])


if __name__ == "__main__":
    unittest.main()
