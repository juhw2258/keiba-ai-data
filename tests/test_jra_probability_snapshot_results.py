import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_probability_snapshot_results as collector


class FakeClient:
    def get_soup(self, url):
        from bs4 import BeautifulSoup
        return BeautifulSoup('<a href="/JRADB/accessS.html?CNAME=result">結果</a>', "html.parser")

    def race_result(self, url):
        return {"runners": [
            {"finish": "1", "horse_number": 2, "horse_name": "B"},
            {"finish": "2", "horse_number": 1, "horse_name": "A"},
            {"finish": "3", "horse_number": 3, "horse_name": "C"},
        ]}


class SnapshotResultsTests(unittest.TestCase):
    def test_joins_only_past_verified_pre_race_snapshots(self):
        snapshots = {"races": [{
            "race_key": "2026-12-20|中山|9", "date": "2026-12-20",
            "venue": "中山", "race_number": 9,
            "prediction_created_at": "2026-12-18T02:00:00+00:00",
            "source_card_url": "https://app.jra.jp/JRADB/accessD.html?CNAME=card",
            "horse_numbers": [1, 2, 3], "horse_names": ["A", "B", "C"],
            "scores": [80, 70, 60],
        }]}
        result = collector.collect(snapshots, {}, FakeClient(), today=date(2026, 12, 22))
        self.assertEqual(result["new_races_added"], 1)
        self.assertEqual(result["races"][0]["winner_index"], 1)

    def test_same_day_early_snapshot_is_joined_but_after_cutoff_is_not(self):
        base = {
            "race_key": "2026-12-20|中山|9", "date": "2026-12-20",
            "venue": "中山", "race_number": 9,
            "source_card_url": "https://app.jra.jp/JRADB/accessD.html?CNAME=card",
            "horse_numbers": [1, 2, 3], "horse_names": ["A", "B", "C"],
            "scores": [80, 70, 60],
        }
        early = {**base, "prediction_created_at": "2026-12-19T23:00:00+00:00"}  # JST 08:00
        late = {**base, "prediction_created_at": "2026-12-20T00:00:00+00:00"}   # JST 09:00
        self.assertEqual(collector.collect({"races": [early]}, {}, FakeClient(), today=date(2026, 12, 22))["new_races_added"], 1)
        rejected = collector.collect({"races": [late]}, {}, FakeClient(), today=date(2026, 12, 22))
        self.assertEqual(rejected["new_races_added"], 0)
        self.assertEqual(rejected["skipped"][0]["reason"], "snapshot_not_pre_race")

    def test_future_snapshot_is_not_joined(self):
        snapshots = {"races": [{
            "race_key": "2026-12-27|中山|9", "date": "2026-12-27",
            "venue": "中山", "race_number": 9,
            "prediction_created_at": "2026-12-25T02:00:00+00:00",
            "source_card_url": "https://app.jra.jp/JRADB/accessD.html?CNAME=card",
            "horse_numbers": [1, 2, 3], "horse_names": ["A", "B", "C"],
            "scores": [80, 70, 60],
        }]}
        result = collector.collect(snapshots, {}, FakeClient(), today=date(2026, 12, 22))
        self.assertEqual(result["new_races_added"], 0)

    def test_duplicate_race_is_not_added_twice(self):
        saved = {"race_key": "2026-12-20|中山|9"}
        result = collector.collect({"races": [saved]}, {"races": [saved]}, FakeClient(), today=date(2026, 12, 22))
        self.assertEqual(result["new_races_added"], 0)


if __name__ == "__main__":
    unittest.main()
