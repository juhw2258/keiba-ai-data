import unittest
from datetime import date

from jra_opponent_tracker import build_reference_index, parse_target_date, reference_target_cutoff


class OpponentTrackerDateCutoffTests(unittest.TestCase):
    def test_multi_date_run_uses_earliest_target_date_for_shared_reference(self):
        reference = {
            "appearances": [
                {"horse_name": "A", "target_date": "20261220"},
                {"horse_name": "B", "target_date": "20261219"},
                {"horse_name": "C", "target_date": None},
            ]
        }
        self.assertEqual(
            reference_target_cutoff(reference, None),
            date(2026, 12, 19),
        )

    def test_explicit_target_date_overrides_appearance_dates(self):
        reference = {"appearances": [{"target_date": "20261219"}]}
        self.assertEqual(
            reference_target_cutoff(reference, date(2026, 12, 20)),
            date(2026, 12, 20),
        )

    def test_date_wide_index_excludes_target_race_from_its_own_history(self):
        runners = [{
            "horse_name": "A", "horse_number": "1", "race_date": "20261219",
            "recent_history": [
                {"race_summary": "前走 1着 2026年12月19日 中山 1勝クラス", "race_result_url": "target"},
                {"race_summary": "前走 2着 2026年12月6日 中山 未勝利", "race_result_url": "past"},
            ],
        }]
        index = build_reference_index(runners, None)
        self.assertEqual(set(index), {"past"})
        self.assertEqual(index["past"]["appearances"][0]["target_date"], "2026-12-19")

    def test_missing_target_date_does_not_allow_future_followups(self):
        self.assertIsNone(reference_target_cutoff({"appearances": []}, None))
        self.assertEqual(parse_target_date("20261227"), date(2026, 12, 27))


if __name__ == "__main__":
    unittest.main()
