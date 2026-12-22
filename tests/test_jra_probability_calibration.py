import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_probability_calibration as calibration


class ProbabilityCalibrationTests(unittest.TestCase):
    def test_softmax_probabilities_sum_to_one(self):
        p = calibration.softmax([90, 80, 70], 5.5)
        self.assertAlmostEqual(sum(p), 1.0)
        self.assertGreater(p[0], p[1])

    def test_invalid_or_insufficient_races_are_not_calibrated(self):
        with self.assertRaises(ValueError):
            calibration.fit({"races": [
                {"date": "2026-01-02", "prediction_created_at": "2026-01-01",
                 "scores": [90, 80, 70], "winner_index": 0}
            ]})

    def test_only_early_same_day_and_prior_day_snapshots_are_eligible(self):
        data = {"races": [
            {"date": "2026-01-02", "prediction_created_at": "2026-01-01T23:00:00Z",
             "scores": [90, 80, 70], "winner_index": 0},
            {"date": "2026-01-03", "prediction_created_at": "2026-01-04T08:00:00Z",
             "scores": [90, 80, 70], "winner_index": 0},
            {"date": "2026-01-05", "prediction_created_at": "2026-01-04T08:00:00Z",
             "scores": [90, 80, 70], "winner_index": 0},
        ]}
        rows = calibration.valid_races(data)
        self.assertEqual(len(rows), 2)
        self.assertEqual([row["date"] for row in rows], [date(2026, 1, 2), date(2026, 1, 5)])

    def test_calibration_requires_at_least_two_race_dates(self):
        races = [{
            "date": "2026-02-01", "prediction_created_at": "2026-01-31T08:00:00Z",
            "scores": [90, 80, 70], "winner_index": 0,
        } for _ in range(120)]
        with self.assertRaisesRegex(ValueError, "最低2つの開催日"):
            calibration.fit({"races": races})

    def test_holdout_never_splits_races_from_the_same_day(self):
        races = []
        for day in range(4):
            race_day = date(2026, 2, 1) + timedelta(days=day)
            for race_no in range(30):
                races.append({
                    "date": race_day.isoformat(),
                    "prediction_created_at": (race_day - timedelta(days=1)).isoformat() + "T08:00:00Z",
                    "scores": [90, 80, 70, 60],
                    "winner_index": race_no % 2,
                    "top3_indices": [race_no % 2, 1 - (race_no % 2), 2],
                })
        result = calibration.fit({"source": "same-day split test", "races": races})
        self.assertEqual(result["race_count"], 120)
        self.assertEqual(result["training_race_count"], 90)
        self.assertEqual(result["validation_race_count"], 30)
        self.assertLess(result["training_date_range"][1], result["validation_date_range"][0])

    def test_fit_uses_chronological_training_and_unseen_holdout(self):
        races = []
        start = date(2026, 1, 2)
        for i in range(120):
            race_day = start + timedelta(days=i)
            races.append({
                "date": race_day.isoformat(),
                "prediction_created_at": (race_day - timedelta(days=1)).isoformat() + "T08:00:00Z",
                "scores": [90, 80, 70, 60],
                "winner_index": 0 if i % 2 == 0 else 1,
                "top3_indices": [0, 1, 2] if i % 2 == 0 else [1, 0, 2],
            })
        races.append({
            "date": "2026-08-01", "prediction_created_at": "2026-08-02T08:00:00Z",
            "scores": [90, 80, 70, 60], "winner_index": 0,
        })
        result = calibration.fit({"source": "synthetic test", "races": races})
        self.assertTrue(result["validated"])
        self.assertEqual(result["race_count"], 120)
        self.assertEqual(result["training_race_count"], 96)
        self.assertEqual(result["validation_race_count"], 24)
        self.assertLess(result["training_date_range"][1], result["validation_date_range"][0])
        self.assertGreaterEqual(result["temperature"], 0.5)
        self.assertLessEqual(result["temperature"], 20.0)

    def test_incomplete_field_and_result_rows_are_excluded(self):
        data = {"races": [
            {"date": "2026-01-02", "prediction_created_at": "2026-01-01T08:00:00Z",
             "scores": [90, 80, 70], "winner_index": 0, "field_complete": False},
            {"date": "2026-01-03", "prediction_created_at": "2026-01-02T08:00:00Z",
             "scores": [90, 80, 70], "winner_index": 0, "result_top3_complete": False},
            {"date": "2026-01-04", "prediction_created_at": "2026-01-03T08:00:00Z",
             "scores": [90, 80, 70], "winner_index": 0, "field_complete": True,
             "result_top3_complete": True},
        ]}
        rows = calibration.valid_races(data)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], date(2026, 1, 4))


if __name__ == "__main__":
    unittest.main()
