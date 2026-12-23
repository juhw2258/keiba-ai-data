import unittest
from scripts.jra_workout_observation_merge import merge_observations


class WorkoutObservationMergeTests(unittest.TestCase):
    def test_raw_sessions_for_all_runners_do_not_suppress_public_fallback(self):
        from scripts.jra_workout_observation_merge import manual_scores_cover_field
        self.assertFalse(manual_scores_cover_field(
            {"1", "2"},
            {"1": {"workouts": [{"date": "2026-12-17"}]},
             "2": {"workouts": [{"date": "2026-12-17"}]}},
        ))

    def test_public_fallback_is_skipped_only_for_complete_numeric_manual_scores(self):
        from scripts.jra_workout_observation_merge import manual_scores_cover_field
        self.assertTrue(manual_scores_cover_field(
            {"1", "2"}, {"1": {"score": 82}, "2": {"score": 74.5}}
        ))
        self.assertFalse(manual_scores_cover_field(
            {"1", "2"}, {"1": {"score": 82}, "2": {"score": None}}
        ))
    def test_manual_rows_override_per_runner_and_public_fills_missing_runners(self):
        manual = {
            "format": "jra_paste",
            "target_date": "2026-12-20",
            "horses": {
                "1": {"horse_number": "1", "horse_name": "サンプルA",
                      "workouts": [{"date": "2026-12-17", "course": "坂路", "total_time_seconds": 53.2}]}
            },
        }
        public = {
            "format": "netkeiba_public",
            "target_date": "2026-12-20",
            "horses": {
                "サンプルA": {"horse_number": "1", "horse_name": "サンプルA",
                              "provider_rating": "B", "workouts": []},
                "サンプルB": {"horse_number": "2", "horse_name": "サンプルB",
                              "provider_rating": "A", "workouts": [{"date": "2026-12-17", "course": "ウッド"}]},
            },
        }
        result = merge_observations(manual, public)
        self.assertEqual(set(result["horses"]), {"1", "2"})
        self.assertEqual(result["horses"]["1"]["workouts"][0]["total_time_seconds"], 53.2)
        self.assertEqual(result["horses"]["1"]["provider_rating"], "B")
        self.assertEqual(result["horses"]["2"]["provider_rating"], "A")
        self.assertEqual(result["merge_audit"]["public_fallback_runner_count"], 1)

    def test_manual_provider_grade_has_precedence_over_public_grade(self):
        result = merge_observations(
            {"format": "jra_paste", "horses": {"3": {"horse_number": "3", "horse_name": "馬C", "provider_rating": "A"}}},
            {"format": "netkeiba_public", "horses": {"馬C": {"horse_number": "3", "horse_name": "馬C", "provider_rating": "C"}}},
        )
        self.assertEqual(result["horses"]["3"]["provider_rating"], "A")


if __name__ == "__main__":
    unittest.main()
