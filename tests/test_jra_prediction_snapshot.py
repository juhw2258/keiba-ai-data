import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_prediction_snapshot as snapshots


class PredictionSnapshotTests(unittest.TestCase):
    def test_only_future_races_are_saved(self):
        prediction = {"races": [
            {"date": "2026-12-27", "venue": "中山", "race_number": 9,
             "ranking": [{"horse_number": i, "horse_name": str(i), "final_score": 90-i} for i in range(1, 4)]},
            {"date": "2026-12-20", "venue": "中山", "race_number": 9,
             "ranking": [{"horse_number": i, "horse_name": str(i), "final_score": 90-i} for i in range(1, 4)]},
        ]}
        now = datetime(2026, 12, 25, 0, 0, tzinfo=timezone.utc)  # JST 09:00
        result = snapshots.snapshot(prediction, {}, now)
        self.assertEqual(len(result["races"]), 1)
        self.assertEqual(result["races"][0]["race_key"], "2026-12-27|中山|9")
        self.assertEqual(result["races"][0]["scores"], [89.0, 88.0, 87.0])

    def test_same_day_snapshot_is_saved_only_before_0845_jst(self):
        prediction = {"races": [{
            "date": "2026-12-20", "venue": "中山", "race_number": 9,
            "ranking": [{"horse_number": i, "horse_name": str(i), "final_score": 90-i} for i in range(1, 4)],
        }]}
        early = datetime(2026, 12, 19, 23, 0, tzinfo=timezone.utc)  # JST 08:00
        late = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)   # JST 09:00
        self.assertEqual(len(snapshots.snapshot(prediction, {}, early)["races"]), 1)
        self.assertEqual(len(snapshots.snapshot(prediction, {}, late)["races"]), 0)

    def test_merge_keeps_latest_snapshot_per_race_and_old_races(self):
        old = {"races": [
            {"race_key": "2026-12-27|中山|9", "prediction_created_at": "2026-12-24T00:00:00+00:00", "scores": [1]},
            {"race_key": "2026-12-20|中山|9", "prediction_created_at": "2026-12-17T00:00:00+00:00", "scores": [2]},
        ]}
        new = {"updated_at": "2026-12-25T00:00:00+00:00", "races": [
            {"race_key": "2026-12-27|中山|9", "prediction_created_at": "2026-12-25T00:00:00+00:00", "scores": [3]},
        ]}
        merged = snapshots.merge(old, new)
        self.assertEqual(len(merged["races"]), 2)
        self.assertEqual(merged["races"][1]["scores"], [3])


if __name__ == "__main__":
    unittest.main()
