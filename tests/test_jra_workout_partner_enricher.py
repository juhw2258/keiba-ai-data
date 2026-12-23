import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_workout_partner_enricher as enricher


class WorkoutPartnerEnricherTests(unittest.TestCase):
    def test_partner_level_uses_recent_four_run_average_and_peak(self):
        ranking = {"races": [{
            "ranking": [{
                "horse_name": "併せ相手",
                "past_run_average": 80,
                "past_run_peak": 100,
                "coverage": {"past_runs": 4},
            }]
        }]}
        index = enricher.build_partner_index(ranking)
        self.assertEqual(index["併せ相手"]["score"], 85.0)
        self.assertEqual(index["併せ相手"]["confidence"], 1.0)

    def test_insufficient_partner_history_is_shrunk_toward_neutral(self):
        ranking = {"races": [{
            "ranking": [{
                "horse_name": "相手一走",
                "past_run_average": 80,
                "past_run_peak": 100,
                "coverage": {"past_runs": 1},
            }]
        }]}
        item = enricher.build_partner_index(ranking)["相手一走"]
        self.assertEqual(item["raw_score"], 85.0)
        self.assertEqual(item["confidence"], 0.25)
        self.assertEqual(item["score"], 58.8)

    def test_jra_paste_partner_alias_and_note_are_normalized(self):
        observations = {"horses": {"6": {"workouts": [{
            "partner": "相手馬（二歳1勝）",
            "partner_note": "外0.2秒先行同入",
        }]}}}
        ranking = {"races": [{"ranking": [{
            "horse_name": "相手馬", "past_run_average": 80,
            "past_run_peak": 90, "coverage": {"past_runs": 4},
        }]}]}
        result = enricher.enrich(observations, ranking)
        workout = result["horses"]["6"]["workouts"][0]
        self.assertEqual(workout["partner_names"], ["相手馬（二歳1勝）"])
        self.assertEqual(workout["partner_result"], "同入")
        self.assertEqual(workout["partner_level_score"], 88.0)

    def test_named_partner_is_enriched_but_unknown_partner_is_not_guessed(self):
        observations = {"horses": {
            "調教馬": {"workouts": [
                {"partner_names": ["相手馬"], "partner_result": "先着"},
                {"partner_names": ["不明馬"], "partner_result": "遅れ"},
            ]}
        }}
        ranking = {"races": [{
            "ranking": [{
                "horse_name": "相手馬", "past_run_average": 76,
                "past_run_peak": 84, "coverage": {"past_runs": 4},
            }]
        }]}
        result = enricher.enrich(observations, ranking)
        workouts = result["horses"]["調教馬"]["workouts"]
        self.assertEqual(workouts[0]["partner_level_score"], 78.0)
        self.assertEqual(workouts[0]["partner_level_confidence"], 1.0)
        self.assertNotIn("partner_level_score", workouts[1])
        self.assertEqual(result["partner_level_enrichment"]["matched_workout_records"], 1)


if __name__ == "__main__":
    unittest.main()
