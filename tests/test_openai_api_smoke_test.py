import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from openai_api_smoke_test import smoke_race, validate_smoke_decision


class OpenAIApiSmokeTestTests(unittest.TestCase):
    def test_smoke_race_has_two_distinct_test_runners(self):
        race = smoke_race()
        horses = race["assistant_handoff"]["all_horses"]
        self.assertEqual([h["horse_number"] for h in horses], [1, 2])
        self.assertTrue(race["race_key"].startswith("api-smoke-test|"))

    def test_validates_complete_two_runner_decision(self):
        validate_smoke_decision({
            "stage11": {"axis": ["1", "2"]},
            "stage12": {"purchase_order": ["1", "2"], "marks": {"1": "◎", "2": "△"}},
        })

    def test_rejects_incomplete_purchase_order(self):
        with self.assertRaisesRegex(RuntimeError, "purchase_order"):
            validate_smoke_decision({
                "stage11": {"axis": ["1", "2"]},
                "stage12": {"purchase_order": ["1"], "marks": {"1": "◎", "2": "△"}},
            })

    def test_rejects_incomplete_marks(self):
        with self.assertRaisesRegex(RuntimeError, "marks"):
            validate_smoke_decision({
                "stage11": {"axis": ["1", "2"]},
                "stage12": {"purchase_order": ["1", "2"], "marks": {"1": "◎"}},
            })


if __name__ == "__main__":
    unittest.main()
