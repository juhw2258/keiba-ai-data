import sys
import unittest

import scripts.jra_workout_scoring as scoring
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_workout_scoring as workout


class WorkoutScoringTests(unittest.TestCase):
    def test_public_provider_name_keys_are_canonicalized_to_saddlecloth_numbers_for_merge(self):
        from scripts.jra_workout_merge import merge

        public = {
            "format": "netkeiba_public",
            "source": "public_provider_test",
            "target_date": "2026-12-20",
            "horses": {
                "クルビデンス": {
                    "horse_name": "クルビデンス", "horse_number": "10",
                    "workouts": [], "provider_rating": "A",
                    "provider_comment": "好気配",
                    "provider_name": "公開評価",
                }
            },
        }
        raw = workout.build(public, "2026-12-20")
        self.assertIn("10", raw["horses"])
        self.assertNotIn("クルビデンス", raw["horses"])
        self.assertEqual(raw["horses"]["10"]["score"], 90.0)
        fallback = {"horses": {
            "10": {"score": 68.0, "confidence": 0.55, "evidence": ["手入力短評"]}
        }}
        merged = merge(raw, fallback)
        self.assertEqual(len(merged["horses"]), 1)
        # The provider A-D grade is canonicalized to the same saddlecloth
        # number, then the richer manual observation correctly outranks it.
        self.assertEqual(merged["horses"]["10"]["score"], 68.0)
        self.assertEqual(merged["horses"]["10"]["merge_source"], "manual_fallback")
        self.assertEqual(len(merged["horses"]), 1)
        self.assertEqual(merged["merge_audit"]["manual_fallback_used"], 1)

    def test_invalid_or_missing_target_date_fails_closed(self):
        data = {"horses": {"1": {"provider_rating": "S", "workouts": [
            {"date": "2026-12-20", "chase_score": 100, "partner_level_score": 100,
             "finish_score": 100, "total_time_score": 100, "final_work_score": 100,
             "condition_fit_score": 100}
        ]}}}
        for target_date in ("", "not-a-date", None):
            result = workout.build(data, target_date)["horses"]["1"]
            self.assertIsNone(result["score"])
            self.assertEqual(result["confidence"], 0.0)
            self.assertEqual(result["status"], "invalid_target_date")
            self.assertEqual(result["verified_sessions"], 0)

    def test_component_weights_follow_user_priority(self):
        self.assertGreater(workout.WEIGHTS["chase"], workout.WEIGHTS["partner"])
        self.assertGreater(workout.WEIGHTS["partner"], workout.WEIGHTS["finish"])
        self.assertAlmostEqual(sum(workout.WEIGHTS.values()), 1.0)

    def test_missing_components_are_not_filled(self):
        score, evidence = workout.score_session({"chase_gain_lengths": 1.0})
        self.assertIsNone(score)
        self.assertEqual(evidence["status"], "insufficient_verified_evidence")

    def test_jvlink_raw_clocks_are_ranked_against_same_day_cohort(self):
        cohort = []
        for i, total in enumerate([48.0, 49.0, 50.0, 51.0, 52.0]):
            cohort.append({
                "date": "20261224", "training_type": "HC", "center": "美浦",
                "course": "坂路", "horse_id": str(i), "total_4f_seconds": total,
                "total_2f_seconds": total / 2, "last_1f_seconds": 12.0 + i,
            })
        data = {
            "format": "jvlink_raw",
            "cohort_records": cohort,
            "horses": {"1": {"horse_name": "対象馬", "workouts": [cohort[0]]}},
        }
        result = workout.build(data, "2026-12-27")["horses"]["1"]
        self.assertEqual(result["score"], 100.0)
        self.assertEqual(result["confidence"], 0.45)
        self.assertEqual(result["status"], "partial_evidence")
        self.assertEqual(result["evidence"][0]["verified_weight"], 0.45)


    def test_raw_clock_cohort_requires_five_exactly_matching_conditions(self):
        horses = {}
        for i in range(1, 5):
            horses[str(i)] = {"workouts": [{
                "date": "2026-12-19", "training_type": "wood", "center": "美浦",
                "course": "W", "direction": "右", "going": "良",
                "total_distance_f": 6, "total_4f_seconds": 51.0 + i * 0.1,
                "total_2f_seconds": 24.0 + i * 0.1, "last_1f_seconds": 12.0 + i * 0.05,
            }]}
        horses["5"] = {"workouts": [{
            "date": "2026-12-19", "training_type": "wood", "center": "美浦",
            "course": "W", "direction": "左", "going": "良",
            "total_distance_f": 6, "total_4f_seconds": 49.0,
            "total_2f_seconds": 23.0, "last_1f_seconds": 11.5,
        }]}
        data = {"format": "jvlink_raw", "horses": horses}
        normalized = workout.normalize_cohort_data(data)
        self.assertEqual(normalized["horses"]["1"]["workouts"][0]["cohort_size"], 4)
        self.assertIsNone(normalized["horses"]["1"]["workouts"][0]["total_time_score"])
        self.assertEqual(normalized["horses"]["5"]["workouts"][0]["cohort_size"], 1)
        self.assertIsNone(normalized["horses"]["5"]["workouts"][0]["total_time_score"])

    def test_jra_paste_uses_3f_split_when_2f_is_not_published(self):
        data = {
            "format": "jra_paste",
            "horses": {
                str(i): {"workouts": [{
                    "date": "2026-12-24", "training_type": "wood",
                    "center": "美浦", "course": "W", "direction": "右",
                    "going": "良", "total_distance_f": 6,
                    "total_4f_seconds": 51.0 + i * 0.1,
                    "total_3f_seconds": 37.0 + i * 0.1,
                    "last_1f_seconds": 12.0 + i * 0.05
                }]} for i in range(1, 7)
            }
        }
        result = workout.build(data, "2026-12-27")["horses"]
        self.assertTrue(all(result[str(i)]["score"] is not None for i in range(1, 7)))
        evidence = result["1"]["evidence"][0]
        self.assertIn("final_work", evidence["components"])
        self.assertEqual(evidence["raw_observation"]["total_3f_seconds"], 37.1)

    def test_partner_result_adjusts_partner_quality(self):
        fast = workout.partner_score({"partner_level_score": 80, "partner_result": "先着"})
        slow = workout.partner_score({"partner_level_score": 80, "partner_result": "遅れ"})
        self.assertEqual(fast - slow, 16)

    def test_provider_grade_is_low_confidence_fallback_only(self):
        data = {
            "format": "netkeiba_public", "target_date": "2026-12-20",
            "horses": {
                "S": {"workouts": [], "provider_rating": "S", "provider_pre_race_only": True,
                      "provider_flags": {"volume": "○", "one_week_before": "○", "final": "○", "positive_count": 3},
                      "provider_comment": "気配上々", "provider_name": "公開評価"},
                "A": {"workouts": [], "provider_rating": "A"},
                "B": {"workouts": [], "provider_rating": "B"},
                "C": {"workouts": [], "provider_rating": "C"},
                "D": {"workouts": [], "provider_rating": "D"},
            },
        }
        result = workout.build(data, "2026-12-20")["horses"]
        self.assertEqual([result[x]["score"] for x in ("S", "A", "B", "C", "D")],
                         [100.0, 90.0, 75.0, 60.0, 45.0])
        self.assertTrue(all(result[x]["status"] == "provider_grade_only" for x in result))
        self.assertTrue(all(result[x]["confidence"] == 0.4 for x in result))
        self.assertTrue(result["S"]["evidence"][0]["provider_pre_race_only"])
        self.assertEqual(result["S"]["evidence"][0]["provider_flags"]["positive_count"], 3)

    def test_partner_weight_is_scaled_by_partner_baseline_confidence(self):
        score, evidence = workout.score_session({
            "partner_level_score": 80,
            "partner_level_confidence": 0.25,
            "partner_result": "先着",
            "finish_score": 80,
            "total_time_score": 80,
            "final_work_score": 80,
        })
        self.assertIsNotNone(score)
        self.assertAlmostEqual(evidence["verified_weight"], 0.505)
        self.assertAlmostEqual(evidence["weights_used"]["partner"], 0.055)

    def test_latest_two_workouts_are_weighted_and_future_is_excluded(self):
        data = {"horses": {"1": {"workouts": [
            {"date": "2026-12-01", "chase_score": 80, "partner_level_score": 80,
             "finish_score": 80, "total_time_score": 80, "final_work_score": 80,
             "condition_fit_score": 80},
            {"date": "2026-12-15", "chase_score": 100, "partner_level_score": 100,
             "finish_score": 100, "total_time_score": 100, "final_work_score": 100,
             "condition_fit_score": 100},
            {"date": "2026-12-25", "chase_score": 20, "partner_level_score": 20,
             "finish_score": 20, "total_time_score": 20, "final_work_score": 20,
             "condition_fit_score": 20},
        ]}}}
        result = workout.build(data, "2026-12-20")["horses"]["1"]
        self.assertEqual(result["score"], 94.0)
        self.assertEqual(result["verified_sessions"], 2)
        self.assertEqual(result["latest_date"], "2026-12-15")

    def test_old_workout_is_excluded(self):
        data = {"horses": {"1": {"workouts": [
            {"date": "2026-10-01", "chase_score": 90, "partner_level_score": 90,
             "finish_score": 90, "total_time_score": 90}
        ]}}}
        self.assertIsNone(workout.build(data, "2026-12-20")["horses"]["1"]["score"])

    def test_jra_short_month_day_dates_are_resolved_from_target_date(self):
        self.assertEqual(
            workout.parse_date("12/9", workout.parse_date("2026-12-20")),
            workout.parse_date("2026-12-09"),
        )
        self.assertEqual(
            workout.parse_date("12/16", workout.parse_date("2026-12-20")),
            workout.parse_date("2026-12-16"),
        )
        self.assertEqual(
            workout.parse_date("12月9日", workout.parse_date("2026-12-20")),
            workout.parse_date("2026-12-09"),
        )

    def test_jra_short_dates_cross_year_boundary_without_future_leakage(self):
        target = workout.parse_date("2027-01-02")
        self.assertEqual(workout.parse_date("12/28", target), workout.parse_date("2026-12-28"))
        self.assertEqual(workout.parse_date("1/5", target), workout.parse_date("2026-01-05"))

    def test_jra_short_date_workouts_are_scored_before_target_cutoff(self):
        data = {
            "format": "jra_paste",
            "horses": {
                str(i): {"workouts": [{
                    "date": "12/16", "training_type": "wood", "center": "美浦",
                    "course": "W", "direction": "右", "going": "良",
                    "total_distance_f": 6, "total_4f_seconds": 51.0 + i * 0.1,
                    "total_3f_seconds": 37.0 + i * 0.1,
                    "last_1f_seconds": 12.0 + i * 0.05,
                }]} for i in range(1, 7)
            },
        }
        result = workout.build(data, "2026-12-20")["horses"]
        self.assertTrue(all(result[str(i)]["score"] is not None for i in range(1, 7)))
        self.assertTrue(all(result[str(i)]["latest_date"] == "2026-12-16" for i in range(1, 7)))

    def test_raw_user_supplied_sessions_form_same_cohort_without_external_records(self):
        data = {
            "format": "jvlink_raw",
            "horses": {
                str(i): {"workouts": [{
                    "date": "2026-12-24", "training_type": "wood", "center": "美浦",
                    "course": "W", "direction": "右", "going": "良",
                    "total_distance_f": 6, "total_4f_seconds": 51.0 + i * 0.1,
                    "total_2f_seconds": 24.0 + i * 0.1, "last_1f_seconds": 12.0 + i * 0.05,
                }]}
                for i in range(1, 7)
            }
        }
        normalized = scoring.normalize_cohort_data(data)
        self.assertEqual(normalized["horses"]["1"]["workouts"][0]["cohort_size"], 6)
        self.assertIsNotNone(normalized["horses"]["1"]["workouts"][0]["total_time_score"])

    def test_manual_jra_paste_cohort_is_added_even_when_public_cohort_exists(self):
        horses = {
            str(i): {"workouts": [{
                "date": "2026-12-16", "training_type": "hill", "center": "栗東",
                "course": "坂路", "direction": None, "going": "稍重",
                "total_distance_f": 4, "total_4f_seconds": 52.0 + i * 0.2,
                "total_3f_seconds": 38.0 + i * 0.2,
                "total_2f_seconds": 25.0 + i * 0.2,
                "last_1f_seconds": 12.0 + i * 0.1,
            }]} for i in range(1, 7)
        }
        data = {
            "format": "jra_paste",
            "cohort_records": [{
                "horse_number": "18", "date": "2026-12-16",
                "training_type": "final", "center": "栗東", "course": "坂路",
                "direction": None, "going": "稍", "total_distance_f": 4,
                "total_time_seconds": 55.0, "last_1f_seconds": 13.0,
            }],
            "horses": horses,
        }
        normalized = scoring.normalize_cohort_data(data)
        self.assertEqual(normalized["horses"]["1"]["workouts"][0]["cohort_size"], 6)
        result = workout.build(data, "2026-12-20")["horses"]
        self.assertTrue(all(result[str(i)]["score"] is not None for i in range(1, 7)))

    def test_raw_user_workout_pipeline_produces_confidence_weighted_scores(self):
        data = {
            "format": "jvlink_raw",
            "horses": {
                str(i): {"workouts": [{
                    "date": "2026-12-19", "training_type": "wood", "center": "美浦",
                    "course": "W", "direction": "右", "going": "良",
                    "total_distance_f": 6, "total_4f_seconds": 51.0 + i * 0.1,
                    "total_2f_seconds": 24.0 + i * 0.1, "last_1f_seconds": 12.0 + i * 0.05,
                }]}
                for i in range(1, 7)
            }
        }
        result = workout.build(data, "2026-12-20")["horses"]
        self.assertEqual(len(result), 6)
        self.assertTrue(all(result[str(i)]["score"] is not None for i in range(1, 7)))
        self.assertTrue(all(result[str(i)]["confidence"] == 0.45 for i in range(1, 7)))
        self.assertTrue(all(result[str(i)]["status"] == "partial_evidence" for i in range(1, 7)))


    def test_end_to_end_raw_observation_normalize_partner_enrich_and_score(self):
        from scripts.jra_manual_input import normalize_workout_observations
        from scripts.jra_workout_partner_enricher import enrich

        manual = {
            "date": "2026-12-20",
            "workout_observations": {
                "format": "jvlink_raw",
                "source": "synthetic_pipeline_test_fixture",
                "horses": {
                    str(i): {
                        "horse_name": f"対象馬{i}",
                        "workouts": [{
                            "date": "2026-12-19", "training_type": "wood",
                            "center": "美浦", "course": "W", "direction": "右",
                            "going": "良", "total_distance_f": 6,
                            "total_4f_seconds": 51.0 + i * 0.1,
                            "total_2f_seconds": 24.0 + i * 0.1,
                            "last_1f_seconds": 12.0 + i * 0.05,
                            "partner_names": ["併せ相手A"], "partner_result": "先着",
                        }]
                    }
                    for i in range(1, 7)
                },
            },
        }
        normalized = normalize_workout_observations(manual, set(range(1, 7)))
        base_ranking = {"races": [{"ranking": [{
            "horse_name": "併せ相手A", "past_run_average": 80,
            "past_run_peak": 90, "coverage": {"past_runs": 4},
        }]}]}
        enriched = enrich(normalized, base_ranking)
        self.assertEqual(
            enriched["partner_level_enrichment"]["matched_workout_records"], 6
        )
        self.assertEqual(
            enriched["horses"]["1"]["workouts"][0]["partner_level_score"], 82.5
        )
        result = workout.build(enriched, "2026-12-20")["horses"]
        self.assertEqual(len(result), 6)
        self.assertTrue(all(result[str(i)]["score"] is not None for i in range(1, 7)))
        self.assertTrue(all(
            result[str(i)]["evidence"][0]["components"]["partner"] == 90.5
            for i in range(1, 7)
        ))


if __name__ == "__main__":
    unittest.main()
