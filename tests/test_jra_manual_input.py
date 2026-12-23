import unittest

from scripts.jra_manual_input import merge_source, normalize_manual, normalize_workout_observations


class ManualInputTests(unittest.TestCase):
    def setUp(self):
        self.manual = {
            "date": "2026-12-27",
            "venue": "中山",
            "race_number": 11,
            "race_title": "テスト特別",
            "conditions": {"surface": "芝", "distance_m": 2500, "going": "良"},
            "runners": [
                {"horse_number": 1, "horse_name": "テストホースA"},
                {"horse_number": 2, "horse_name": "テストホースB"},
            ],
            "workouts": {
                "1": {"score": 88, "confidence": 0.9, "evidence": ["終い良好"]},
                "2": {"score": 72, "confidence": 0.6},
            },
        }
        self.source = {
            "requested_date": "20261227",
            "races": [{
                "date": "20261227",
                "venue": "中山",
                "race_number": 11,
                "conditions": {"surface": "芝", "distance_m": 2500},
                "runners": [
                    {"horse_number": 1, "horse_name": "テストホースA",
                     "recent_history": [{"race_summary": "2026年12月1日 中山 芝2000"}]},
                    {"horse_number": 2, "horse_name": "テストホースB",
                     "recent_history": []},
                ],
            }],
        }

    def test_manual_card_verified_and_history_preserved(self):
        merged, workouts = merge_source(self.source, self.manual)
        race = merged["races"][0]
        self.assertTrue(merged["manual_input"]["verified"])
        self.assertEqual(race["conditions"]["distance_m"], 2500)
        self.assertEqual(len(race["runners"][0]["recent_history"]), 1)
        self.assertEqual(workouts["horses"]["1"]["score"], 88.0)
        self.assertEqual(workouts["horses"]["2"]["confidence"], 0.6)

    def test_pasted_gate_numbers_are_preserved_for_draw_fit(self):
        manual = dict(self.manual)
        manual["runners"] = [
            {"horse_number": 1, "horse_name": "テストホースA", "gate_number": 3},
            {"horse_number": 2, "horse_name": "テストホースB", "frame_number": 7},
        ]
        normalized, _ = normalize_manual(manual)
        self.assertEqual([x["gate_number"] for x in normalized["runners"]], [3, 7])
        merged, _ = merge_source(self.source, manual)
        self.assertEqual(
            [x["gate_number"] for x in merged["races"][0]["runners"]], [3, 7]
        )

    def test_pasted_gate_number_conflict_with_official_is_rejected(self):
        manual = dict(self.manual)
        manual["runners"] = [
            {"horse_number": 1, "horse_name": "テストホースA", "gate_number": 3},
            {"horse_number": 2, "horse_name": "テストホースB", "gate_number": 7},
        ]
        source = dict(self.source)
        source["races"] = [{
            **self.source["races"][0],
            "runners": [
                {"horse_number": 1, "horse_name": "テストホースA", "gate_number": 4},
                {"horse_number": 2, "horse_name": "テストホースB"},
            ],
        }]
        with self.assertRaisesRegex(ValueError, "枠番がJRA公式データと不一致"):
            merge_source(source, manual)

    def test_only_the_verified_target_race_is_passed_downstream(self):
        other = {
            "date": "20261227", "venue": "阪神", "race_number": 1,
            "runners": [{"horse_number": 1, "horse_name": "別レース馬"}],
        }
        source = dict(self.source)
        source["races"] = [other, self.source["races"][0]]
        source["race"] = {"runners": [*other["runners"], *self.source["races"][0]["runners"]]}
        merged, _ = merge_source(source, self.manual)
        self.assertEqual(len(merged["races"]), 1)
        self.assertEqual(merged["races"][0]["venue"], "中山")
        self.assertEqual(len(merged["race"]["runners"]), 2)
        self.assertEqual(merged["runner_entries"], 2)

    def test_runner_number_mismatch_is_rejected(self):
        bad = dict(self.manual)
        bad["runners"] = [{"horse_number": 1, "horse_name": "テストホースA"}]
        bad["workouts"] = {}
        with self.assertRaisesRegex(ValueError, "馬番が公式データと不一致"):
            merge_source(self.source, bad)

    def test_name_number_pair_mismatch_is_rejected(self):
        bad = dict(self.manual)
        bad["runners"] = [
            {"horse_number": 1, "horse_name": "テストホースB"},
            {"horse_number": 2, "horse_name": "テストホースA"},
        ]
        with self.assertRaisesRegex(ValueError, "組合せが公式データと不一致"):
            merge_source(self.source, bad)

    def test_workout_component_scores_are_combined_with_evidence_confidence(self):
        data = {
            "date": "2026-12-27", "venue": "中山", "race_number": 11,
            "runners": [{"horse_number": 1, "horse_name": "A"}],
            "workouts": {"1": {"component_scores": {"chase": 80, "partner": 60}}},
        }
        _, workouts = normalize_manual(data)
        self.assertEqual(workouts["horses"]["1"]["score"], 70.6)
        self.assertEqual(workouts["horses"]["1"]["confidence"], 0.47)

    def test_manual_total_score_defaults_to_reduced_confidence(self):
        data = {
            "date": "2026-12-27", "venue": "中山", "race_number": 11,
            "runners": [{"horse_number": 1, "horse_name": "A"}],
            "workouts": {"1": {"score": 80}},
        }
        _, workouts = normalize_manual(data)
        self.assertEqual(workouts["horses"]["1"]["confidence"], 0.5)

    def test_insufficient_workout_components_are_not_scored(self):
        data = {
            "date": "2026-12-27", "venue": "中山", "race_number": 11,
            "runners": [{"horse_number": 1, "horse_name": "A"}],
            "workouts": {"1": {"component_scores": {"final_work": 90}}},
        }
        _, workouts = normalize_manual(data)
        self.assertIsNone(workouts["horses"]["1"]["score"])
        self.assertEqual(workouts["horses"]["1"]["status"], "insufficient_workout_evidence")

    def test_duplicate_numbers_are_rejected(self):
        bad = dict(self.manual)
        bad["runners"] = [
            {"horse_number": 1, "horse_name": "A"},
            {"horse_number": 1, "horse_name": "B"},
        ]
        with self.assertRaisesRegex(ValueError, "重複"):
            normalize_manual(bad)

    def test_race_number_and_venue_are_bounded(self):
        bad = dict(self.manual)
        bad["race_number"] = 13
        with self.assertRaisesRegex(ValueError, "正式表記"):
            normalize_manual(bad)
        bad = dict(self.manual)
        bad["venue"] = "地方競馬場"
        with self.assertRaisesRegex(ValueError, "正式表記"):
            normalize_manual(bad)

    def test_unknown_workout_horse_is_rejected(self):
        bad = dict(self.manual)
        bad["workouts"] = {"18": {"score": 80}}
        with self.assertRaisesRegex(ValueError, "出走馬に存在しません"):
            normalize_manual(bad)

    def test_manual_conditions_cannot_override_official_jra_values(self):
        bad = dict(self.manual)
        bad["conditions"] = {"surface": "ダート", "distance_m": 2500}
        with self.assertRaisesRegex(ValueError, "JRA公式条件と不一致"):
            merge_source(self.source, bad)

    def test_official_conditions_take_precedence_and_manual_only_fills_missing(self):
        manual = dict(self.manual)
        manual["conditions"] = {"surface": "芝", "distance_m": 2500, "going": "良"}
        merged, _ = merge_source(self.source, manual)
        self.assertEqual(merged["races"][0]["conditions"]["surface"], "芝")
        self.assertEqual(merged["races"][0]["conditions"]["distance_m"], 2500)
        self.assertEqual(merged["races"][0]["conditions"]["going"], "良")

    def test_raw_workout_observations_are_validated_for_target_horses(self):
        data = {
            "date": "2026-12-27",
            "workout_observations": {
                "format": "jvlink_raw",
                "horses": {"1": {"workouts": [{"date": "2026-12-24", "total_4f_seconds": 52.1}]}}
            }
        }
        result = normalize_workout_observations(data, {1, 2})
        self.assertEqual(result["horses"]["1"]["workouts"][0]["total_4f_seconds"], 52.1)
        bad = {
            "date": "2026-12-27",
            "workout_observations": {
                "format": "jvlink_raw",
                "horses": {"3": {"workouts": [{"date": "2026-12-24"}]}}
            }
        }
        with self.assertRaisesRegex(ValueError, "出走馬に存在しません"):
            normalize_workout_observations(bad, {1, 2})


    def test_jra_pasted_workout_observations_are_accepted(self):
        data = {
            "date": "2026-12-27",
            "workout_observations": {
                "format": "jra_paste",
                "source": "user-pasted JRA workout table",
                "horses": {
                    "1": {"workouts": [{
                        "date": "2026-12-24", "training_type": "wood",
                        "center": "美浦", "course": "W", "direction": "右",
                        "going": "良", "total_distance_f": 6,
                        "total_4f_seconds": 52.1, "total_2f_seconds": 24.3,
                        "last_1f_seconds": 12.1,
                        "partner_names": ["併せ相手A"], "partner_result": "先着"
                    }]}
                }
            }
        }
        result = normalize_workout_observations(data, {1})
        self.assertEqual(result["format"], "jra_paste")
        self.assertEqual(result["horses"]["1"]["workouts"][0]["partner_result"], "先着")

    def test_raw_workout_observations_reject_unknown_format(self):
        data = {
            "date": "2026-12-27",
            "workout_observations": {
                "format": "unknown",
                "horses": {"1": {"workouts": [{"date": "2026-12-24"}]}}
            }
        }
        with self.assertRaisesRegex(ValueError, "format"):
            normalize_workout_observations(data, {1})


    def test_full_manual_card_to_raw_workout_scoring_integration(self):
        from scripts.jra_workout_scoring import build

        manual = {
            "date": "2026-12-27",
            "venue": "中山",
            "race_number": 11,
            "runners": [
                {"horse_number": i, "horse_name": f"対象馬{i}"}
                for i in range(1, 7)
            ],
            "workout_observations": {
                "format": "jra_paste",
                "source": "synthetic_full_pipeline_fixture",
                "horses": {
                    str(i): {"horse_name": f"対象馬{i}", "workouts": [{
                        "date": "2026-12-24", "training_type": "wood",
                        "center": "美浦", "course": "W", "direction": "右",
                        "going": "良", "total_distance_f": 6,
                        "total_4f_seconds": 51.0 + i * 0.1,
                        "total_2f_seconds": 24.0 + i * 0.1,
                        "last_1f_seconds": 12.0 + i * 0.05,
                    }]}
                    for i in range(1, 7)
                },
            },
        }
        source = {
            "source": "JRA official website",
            "requested_date": "20261227",
            "races": [{
                "date": "20261227", "venue": "中山", "race_number": 11,
                "conditions": {"surface": "芝", "distance_m": 2500},
                "runners": [
                    {"horse_number": i, "horse_name": f"対象馬{i}"}
                    for i in range(1, 7)
                ],
            }],
        }
        merged, _ = merge_source(source, manual)
        observations = normalize_workout_observations(manual, set(range(1, 7)))
        scored = build(observations, "2026-12-27")

        self.assertTrue(merged["manual_input"]["verified"])
        self.assertEqual(merged["runner_entries"], 6)
        self.assertEqual(len(observations["horses"]), 6)
        self.assertEqual(len(scored["horses"]), 6)
        self.assertTrue(all(scored["horses"][str(i)]["score"] is not None
                            for i in range(1, 7)))
        self.assertTrue(all(scored["horses"][str(i)]["verified_sessions"] == 1
                            for i in range(1, 7)))


if __name__ == "__main__":
    unittest.main()
