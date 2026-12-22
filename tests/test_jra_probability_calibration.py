import sys
import unittest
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
                {"scores": [90, 80, 70], "winner_index": 0}
            ]})

    def test_fit_uses_only_valid_out_of_sample_race_rows(self):
        races = []
        for i in range(120):
            races.append({"scores": [90, 80, 70, 60], "winner_index": 0 if i % 2 == 0 else 1})
        races.append({"scores": [90], "winner_index": 0})
        result = calibration.fit({"source": "synthetic test", "races": races})
        self.assertTrue(result["validated"])
        self.assertEqual(result["race_count"], 120)
        self.assertGreaterEqual(result["temperature"], 0.5)
        self.assertLessEqual(result["temperature"], 20.0)


if __name__ == "__main__":
    unittest.main()
