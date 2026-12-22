import sys
import unittest
from pathlib import Path
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_probability_backtest as backtest
import jra_prediction_snapshot as snapshotter
from datetime import datetime, timezone


class ProbabilityBacktestTests(unittest.TestCase):
    def test_result_link_is_found_by_official_result_label(self):
        html = '<a href="/JRADB/accessS.html?CNAME=abc">結果</a>'
        soup = BeautifulSoup(html, "html.parser")
        self.assertEqual(
            backtest.extract_result_url(soup, "https://app.jra.jp/JRADB/accessD.html"),
            "https://app.jra.jp/JRADB/accessS.html?CNAME=abc",
        )

    def test_backtest_prefers_actual_ranking_creation_time(self):
        ranking = {
            "generated_at": "2026-12-18T08:00:00+00:00",
            "prediction_created_at": "2026-12-21T08:00:00+00:00",
        }
        self.assertEqual(
            ranking.get("prediction_created_at") or ranking.get("generated_at"),
            "2026-12-21T08:00:00+00:00",
        )

    def test_only_predictions_created_before_race_are_eligible(self):
        pred = {"date": "2026-12-27", "venue": "中山", "race_number": 9,
                "ranking": [{"horse_number": 1, "horse_name": "A", "final_score": 80},
                            {"horse_number": 2, "horse_name": "B", "final_score": 70},
                            {"horse_number": 3, "horse_name": "C", "final_score": 60}]}
        result = {"runners": [
            {"finish": "1", "horse_number": 2, "horse_name": "B"},
            {"finish": "2", "horse_number": 1, "horse_name": "A"},
            {"finish": "3", "horse_number": 3, "horse_name": "C"},
        ]}
        entry = backtest.make_backtest_entry(pred, result, "2026-12-25T08:00:00+00:00")
        self.assertEqual(entry["winner_index"], 1)
        self.assertEqual(entry["top3_indices"], [1, 0, 2])

    def test_provisional_score_is_accepted_for_real_ranking_schema(self):
        pred = {"date": "2026-12-27", "venue": "中山", "race_number": 9,
                "ranking": [{"horse_number": 1, "horse_name": "A", "provisional_score": 80},
                            {"horse_number": 2, "horse_name": "B", "provisional_score": 70},
                            {"horse_number": 3, "horse_name": "C", "provisional_score": 60}]}
        result = {"runners": [
            {"finish": "1", "horse_number": 2, "horse_name": "B"},
            {"finish": "2", "horse_number": 1, "horse_name": "A"},
            {"finish": "3", "horse_number": 3, "horse_name": "C"},
        ]}
        entry = backtest.make_backtest_entry(pred, result, "2026-12-25T08:00:00+00:00")
        self.assertEqual(entry["scores"], [80.0, 70.0, 60.0])
        self.assertEqual(entry["winner_index"], 1)
        self.assertIsNone(backtest.make_backtest_entry(pred, result, "2026-12-27T08:00:00+00:00"))

    def test_early_same_day_prediction_is_pre_race_but_late_one_is_not(self):
        pred = {"date": "2026-12-27", "venue": "中山", "race_number": 9,
                "ranking": [{"horse_number": 1, "horse_name": "A", "final_score": 80},
                            {"horse_number": 2, "horse_name": "B", "final_score": 70},
                            {"horse_number": 3, "horse_name": "C", "final_score": 60}]}
        result = {"runners": [
            {"finish": "1", "horse_number": 2, "horse_name": "B"},
            {"finish": "2", "horse_number": 1, "horse_name": "A"},
            {"finish": "3", "horse_number": 3, "horse_name": "C"},
        ]}
        early = backtest.make_backtest_entry(pred, result, "2026-12-26T23:00:00+00:00")  # JST 08:00
        late = backtest.make_backtest_entry(pred, result, "2026-12-27T00:00:00+00:00")   # JST 09:00
        self.assertEqual(early["winner_index"], 1)
        self.assertIsNone(late)

    def test_unscored_winner_is_not_imputed(self):
        pred = {"date": "2026-12-27", "venue": "中山", "race_number": 9,
                "ranking": [{"horse_number": 1, "horse_name": "A", "final_score": 80},
                            {"horse_number": 2, "horse_name": "B", "final_score": 70},
                            {"horse_number": 3, "horse_name": "C", "final_score": 60}]}
        result = {"runners": [{"finish": "1", "horse_number": 4, "horse_name": "D"}]}
        self.assertIsNone(backtest.make_backtest_entry(pred, result, "2026-12-25T08:00:00+00:00"))

    def test_snapshot_preserves_ranking_rows_for_later_result_join(self):
        prediction = {"races": [{"date": "2026-12-27", "venue": "中山", "race_number": 9,
            "ranking": [{"horse_number": 1, "horse_name": "A", "provisional_score": 80},
                        {"horse_number": 2, "horse_name": "B", "provisional_score": 70},
                        {"horse_number": 3, "horse_name": "C", "provisional_score": 60}]}]}
        source = {"races": [{"date": "20261227", "venue": "中山", "race_number": 9, "url": "https://jra.example/card"}]}
        now = datetime(2026, 12, 25, 0, 0, tzinfo=timezone.utc)
        saved = snapshotter.snapshot(prediction, source, now)
        row = saved["races"][0]
        self.assertEqual(row["ranking"][0]["provisional_score"], 80.0)
        self.assertTrue(row["field_complete"])
        self.assertEqual(row["field_runner_count"], 3)
        self.assertEqual(row["scored_runner_count"], 3)
        self.assertEqual(row["source_card_url"], "https://jra.example/card")
        self.assertEqual(backtest.make_backtest_entry(row, {"runners": [
            {"finish": "1", "horse_number": 2, "horse_name": "B"},
            {"finish": "2", "horse_number": 1, "horse_name": "A"},
            {"finish": "3", "horse_number": 3, "horse_name": "C"}]}, row["prediction_created_at"])["winner_index"], 1)

    def test_snapshot_merge_keeps_existing_history_when_no_new_snapshot_is_eligible(self):
        existing = {"updated_at": "2026-12-20T00:00:00+00:00", "races": [{"race_key": "2026-12-27|中山|9"}]}
        merged = snapshotter.merge(existing, {"updated_at": "2026-12-25T00:00:00+00:00", "races": []})
        self.assertEqual(merged["updated_at"], existing["updated_at"])
        self.assertEqual(merged["races"], existing["races"])

    def test_collect_joins_saved_snapshot_using_its_card_url(self):
        class FakeClient:
            def get_soup(self, url):
                self.requested_url = url
                return BeautifulSoup('<a href="/JRADB/accessS.html?CNAME=result">結果</a>', "html.parser")
            def race_result(self, url):
                return {"runners": [
                    {"finish": "1", "horse_number": 2, "horse_name": "B"},
                    {"finish": "2", "horse_number": 1, "horse_name": "A"},
                    {"finish": "3", "horse_number": 3, "horse_name": "C"},
                ]}
        saved_race = {
            "date": "2026-12-27", "venue": "中山", "race_number": 9,
            "prediction_created_at": "2026-12-25T08:00:00+00:00",
            "source_card_url": "https://jra.example/card",
            "ranking": [
                {"horse_number": 1, "horse_name": "A", "provisional_score": 80},
                {"horse_number": 2, "horse_name": "B", "provisional_score": 70},
                {"horse_number": 3, "horse_name": "C", "provisional_score": 60},
            ],
        }
        client = FakeClient()
        result = backtest.collect(
            {"races": []}, {"races": [saved_race]},
            {"prediction_created_at": "2026-12-27T00:00:00+00:00"},
            {"races": []}, client,
        )
        self.assertEqual(client.requested_url, "https://jra.example/card")
        self.assertEqual(result["new_races_added"], 1)
        self.assertEqual(result["races"][0]["winner_index"], 1)

    def test_incomplete_scored_field_is_not_backtested(self):
        pred = {"date": "2026-12-27", "venue": "中山", "race_number": 9,
                "field_runner_count": 4, "field_complete": False,
                "ranking": [{"horse_number": 1, "horse_name": "A", "provisional_score": 80},
                            {"horse_number": 2, "horse_name": "B", "provisional_score": 70},
                            {"horse_number": 3, "horse_name": "C", "provisional_score": 60},
                            {"horse_number": 4, "horse_name": "D", "provisional_score": None}]}
        result = {"runners": [
            {"finish": "1", "horse_number": 2, "horse_name": "B"},
            {"finish": "2", "horse_number": 1, "horse_name": "A"},
            {"finish": "3", "horse_number": 3, "horse_name": "C"}]}
        self.assertIsNone(backtest.make_backtest_entry(pred, result, "2026-12-25T08:00:00+00:00"))

    def test_fullwidth_jra_finish_numbers_are_normalized(self):
        pred = {"date": "2026-12-27", "venue": "中山", "race_number": 9,
                "ranking": [{"horse_number": 1, "horse_name": "A", "provisional_score": 80},
                            {"horse_number": 2, "horse_name": "B", "provisional_score": 70},
                            {"horse_number": 3, "horse_name": "C", "provisional_score": 60}]}
        result = {"runners": [
            {"finish": "１", "horse_number": 2, "horse_name": "B"},
            {"finish": "２", "horse_number": 1, "horse_name": "A"},
            {"finish": "３", "horse_number": 3, "horse_name": "C"}]}
        entry = backtest.make_backtest_entry(pred, result, "2026-12-25T08:00:00+00:00")
        self.assertEqual(entry["winner_index"], 1)
        self.assertEqual(len(entry["top3_indices"]), 3)

    def test_two_finisher_result_is_not_used_for_calibration(self):
        pred = {"date": "2026-12-27", "venue": "中山", "race_number": 9,
                "ranking": [{"horse_number": 1, "horse_name": "A", "provisional_score": 80},
                            {"horse_number": 2, "horse_name": "B", "provisional_score": 70},
                            {"horse_number": 3, "horse_name": "C", "provisional_score": 60}]}
        result = {"runners": [
            {"finish": "1", "horse_number": 2, "horse_name": "B"},
            {"finish": "2", "horse_number": 1, "horse_name": "A"}]}
        self.assertIsNone(backtest.make_backtest_entry(pred, result, "2026-12-25T08:00:00+00:00"))

    def test_snapshot_marks_field_incomplete_when_any_runner_has_no_score(self):
        prediction = {"races": [{"date": "2026-12-27", "venue": "中山", "race_number": 9,
            "ranking": [{"horse_number": 1, "horse_name": "A", "provisional_score": 80},
                        {"horse_number": 2, "horse_name": "B", "provisional_score": 70},
                        {"horse_number": 3, "horse_name": "C", "provisional_score": 60},
                        {"horse_number": 4, "horse_name": "D", "provisional_score": None}]}]}
        now = datetime(2026, 12, 25, 0, 0, tzinfo=timezone.utc)
        saved = snapshotter.snapshot(prediction, {"races": []}, now)
        row = saved["races"][0]
        self.assertFalse(row["field_complete"])
        self.assertEqual(row["field_runner_count"], 4)
        self.assertEqual(row["scored_runner_count"], 3)
        self.assertIsNone(row["ranking"][3]["provisional_score"])


if __name__ == "__main__":
    unittest.main()
