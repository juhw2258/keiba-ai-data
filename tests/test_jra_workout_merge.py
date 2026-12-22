import unittest
from scripts.jra_workout_merge import merge


class WorkoutMergeTests(unittest.TestCase):
    def test_raw_scored_result_wins_and_manual_fills_missing_horse(self):
        raw = {"target_date": "2026-12-27", "horses": {
            "1": {"score": 91, "confidence": 0.8, "status": "scored"},
            "2": {"score": None, "confidence": 0, "status": "not_available"},
            "3": {"score": None, "confidence": 0, "status": "not_available"},
        }}
        fallback = {"horses": {
            "1": {"score": 70, "confidence": 0.5, "evidence": ["手入力"]},
            "2": {"score": 82, "confidence": 0.7, "evidence": ["短評"]},
        }}
        result = merge(raw, fallback)
        self.assertEqual(result["horses"]["1"]["score"], 91)
        self.assertEqual(result["horses"]["1"]["merge_source"], "verified_raw_observation")
        self.assertEqual(result["horses"]["2"]["score"], 82)
        self.assertEqual(result["horses"]["2"]["merge_source"], "manual_fallback")
        self.assertIsNone(result["horses"]["3"]["score"])
        self.assertEqual(result["merge_audit"]["manual_fallback_used"], 1)

    def test_manual_only_input_is_preserved(self):
        result = merge({"horses": {}}, {"horses": {"4": {"score": 77, "confidence": 0.5}}})
        self.assertEqual(result["horses"]["4"]["score"], 77)


if __name__ == "__main__":
    unittest.main()
