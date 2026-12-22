import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_merge_prediction_history as merge


class MergePredictionHistoryTests(unittest.TestCase):
    def test_snapshot_merge_keeps_latest_pre_race_record_per_key(self):
        remote = {"races": [
            {"race_key": "A", "prediction_created_at": "2026-12-24T00:00:00Z", "scores": [1]},
            {"race_key": "B", "prediction_created_at": "2026-12-24T00:00:00Z", "scores": [2]},
        ]}
        local = {"races": [
            {"race_key": "A", "prediction_created_at": "2026-12-25T00:00:00Z", "scores": [3]},
            {"race_key": "C", "prediction_created_at": "2026-12-25T00:00:00Z", "scores": [4]},
        ]}
        result, changes = merge.merge_snapshot_history(remote, local)
        self.assertEqual(changes, 2)
        self.assertEqual(len(result["races"]), 3)
        self.assertEqual(result["races"][0]["scores"], [3])

    def test_backtest_merge_deduplicates_results_and_keeps_newer_prediction(self):
        remote = {"races": [
            {"race_key": "A", "prediction_created_at": "2026-12-24T00:00:00Z", "winner_index": 0},
        ]}
        local = {"races": [
            {"race_key": "A", "prediction_created_at": "2026-12-25T00:00:00Z", "winner_index": 1},
            {"race_key": "B", "prediction_created_at": "2026-12-25T00:00:00Z", "winner_index": 2},
        ]}
        result, changes = merge.merge_backtest_history(remote, local)
        self.assertEqual(changes, 2)
        self.assertEqual(len(result["races"]), 2)
        self.assertEqual(result["races"][0]["winner_index"], 1)

    def test_no_new_rows_does_not_rewrite_remote_history(self):
        remote = {"updated_at": "2026-12-24T00:00:00Z", "races": []}
        local = {"updated_at": "2026-12-25T00:00:00Z", "races": []}
        result, changes = merge.merge_snapshot_history(remote, local)
        self.assertEqual(changes, 0)
        self.assertEqual(result, remote)


if __name__ == "__main__":
    unittest.main()
