import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from new_oakes_ai_assistant_handoff import build_packet


class AssistantHandoffPacketTests(unittest.TestCase):
    def test_packet_contains_full_race_key_and_stage_10_to_12_contract(self):
        prediction = {"races": [{
            "date": "20261227", "venue": "中山", "race_number": 9,
            "race_title": "テスト", "conditions": {"surface": "芝"},
            "race_shape": "機械暫定", "race_confidence_grade": "B",
            "stage_status": [{"stage": n, "status": "complete"} for n in range(2, 10)],
            "ability_ranking": [{"horse_number": 1, "rank": 1}],
            "ranking": [
                {"horse_number": 1, "horse_name": "A", "stage1_score": 90, "stage1_rank": 1},
                {"horse_number": 2, "horse_name": "B", "stage1_score": 80, "stage1_rank": 2},
            ],
            "stage10": {"machine_draft_ranking": [{"horse_number": 1, "rank": 1}]},
            "stage11": {"machine_draft_roles": {"axis": ["1"]}},
            "stage12": {"machine_draft_purchase_order": [
                {"priority": 1, "horse_number": "1", "purchase": True},
            ], "machine_draft_buy_cutoff_after": 1, "all_runners_available": True},
            "roles": {"axis": ["A"], "candidate_audit": {"pico_candidates": []}},
        }]}
        packet = build_packet(prediction)
        race = packet["races"][0]
        self.assertEqual(race["race"]["race_key"], "20261227|中山|9")
        self.assertEqual(packet["machine_attempted_stages"], list(range(2, 10)))
        self.assertEqual(packet["machine_completed_stages"], list(range(2, 10)))
        self.assertEqual(packet["machine_partial_or_missing_stages"], [])
        self.assertEqual(packet["chatgpt_judgment_stages"], [10, 11, 12])
        self.assertIn("started_at_utc", packet["pipeline_timing"])
        self.assertIn("machine_handoff_created_at_utc", packet["pipeline_timing"])
        self.assertIn("pipeline_timing", race["assistant_decision_request"]["response_schema"])
        self.assertIn("assistant_judgment_completed_at_utc",
                      race["assistant_decision_request"]["response_schema"]["pipeline_timing"])
        self.assertIn("race_key", race["assistant_decision_request"]["response_schema"])
        self.assertIn("win_bet", race["assistant_decision_request"]["response_schema"]["stage11"])
        self.assertIn("win_bet", race["assistant_decision_request"]["response_schema"]["stage11"]["selection_reasons"])
        self.assertIn("marks", race["assistant_decision_request"]["response_schema"]["stage12"])
        self.assertEqual(race["assistant_decision_request"]["status"], "pending_chatgpt_judgment")
        self.assertEqual(race["machine_draft_roles_stage11"]["axis"], ["A"])
        self.assertEqual(race["machine_draft_stage12"]["machine_draft_purchase_order"][0]["horse_number"], "1")
        self.assertEqual(race["machine_draft_stage12"]["machine_draft_buy_cutoff_after"], 1)
        instructions = " ".join(race["assistant_decision_request"]["instructions"])
        self.assertIn("expected_value >= 1.05", instructions)
        self.assertIn("top3_probability >= 0.18", instructions)
        self.assertIn("secondary at most 6", instructions)
        self.assertIn("buy cutoff of at most 6", instructions)
        visible = race["assistant_decision_request"]["required_visible_output_sections"]
        self.assertEqual(len(visible), 13)
        self.assertIn("⑥期待値ランキング", visible[4])
        self.assertIn("⑧過去対戦レベルランキング", visible[5])
        self.assertIn("⑨", visible[6])
        self.assertIn("候補漏れ監査", instructions)
        self.assertIn("13項目を指定順にすべて表示", instructions)
        self.assertIn("実際の購入優先順", instructions)
        self.assertIn("レース自信度と紐頭数", instructions)
        self.assertIn("馬番・馬名", instructions)
        self.assertEqual(race["decision_template"]["stage12"]["purchase_order"], ["1", "2"])
        self.assertIn("購入対象外はその後ろに", instructions)

    def test_machine_stage_completion_never_overstates_partial_evidence(self):
        packet = build_packet({"races": [{
            "date": "20261227", "venue": "中山", "race_number": 9,
            "ranking": [{"horse_number": 1, "horse_name": "A", "stage1_rank": 1}],
            "stage_status": [
                {"stage": 2, "status": "complete"},
                {"stage": 3, "status": "partial"},
                {"stage": 4, "status": "complete"},
                {"stage": 5, "status": "not_run"},
            ],
        }]})
        self.assertEqual(packet["machine_completed_stages"], [2, 4])
        self.assertEqual(packet["machine_partial_or_missing_stages"], [3, 5, 6, 7, 8, 9])
        self.assertEqual(packet["machine_stage_status_by_race"]["20261227|中山|9"]["6"], "missing")

    def test_stage1_immutable_rows_exclude_all_workout_fields(self):
        packet = build_packet({"races": [{
            "date": "20261227", "venue": "中山", "race_number": 9,
            "runner_count": 1,
            "ability_ranking": [{"horse_number": 1, "rank": 1, "score": 88.0}],
            "ranking": [{
                "horse_number": 1, "horse_name": "A",
                "stage1_rank": 1, "stage1_score": 88.0,
                "workout_score": 99.0, "workout_confidence": 1.0,
                "workout_evidence": [{"status": "scored"}],
                "workout_weight_applied": 0.0,
            }],
        }]})
        stage1_row = packet["races"][0]["stage1_immutable"]["ranking_rows"][0]
        self.assertFalse(any(key.startswith("workout_") for key in stage1_row))
        self.assertEqual(stage1_row["stage1_score"], 88.0)
        self.assertEqual(packet["races"][0]["stage1_immutable"]["ability_ranking"][0]["score"], 88.0)

    def test_handoff_rejects_missing_or_duplicate_system_stage1_ranks(self):
        from new_oakes_ai_assistant_handoff import validate_system_stage1
        with self.assertRaises(ValueError):
            validate_system_stage1({
                "runner_count": 2,
                "ranking": [
                    {"horse_number": 1, "stage1_rank": 1},
                    {"horse_number": 2, "stage1_rank": None},
                ],
            })
        with self.assertRaises(ValueError):
            validate_system_stage1({
                "runner_count": 2,
                "ranking": [
                    {"horse_number": 1, "stage1_rank": 1},
                    {"horse_number": 1, "stage1_rank": 2},
                ],
            })

    def test_handoff_marks_complete_system_ranking_as_immutable(self):
        from new_oakes_ai_assistant_handoff import validate_system_stage1
        result = validate_system_stage1({
            "runner_count": 2,
            "ranking": [
                {"horse_number": 1, "stage1_rank": 1, "stage1_score": 85.0},
                {"horse_number": 2, "stage1_rank": 2, "stage1_score": None},
            ],
        })
        self.assertTrue(result["system_generated"])
        self.assertFalse(result["recalculated"])
        self.assertEqual(result["field_ranked_count"], 2)
        self.assertEqual(result["unscored_count"], 1)

    def test_decision_template_is_full_field_editable_and_keeps_stage1_separate(self):
        packet = build_packet({"races": [{
            "date": "20261227", "venue": "中山", "race_number": 9,
            "ranking": [
                {"horse_number": 2, "horse_name": "B", "stage1_rank": 2},
                {"horse_number": 1, "horse_name": "A", "stage1_rank": 1},
            ],
        }]})
        race = packet["races"][0]
        template = race["decision_template"]
        self.assertEqual(template["race_key"], "20261227|中山|9")
        self.assertEqual([x["horse_number"] for x in template["stage10"]["integrated_ranking"]], ["1", "2"])
        self.assertEqual(template["stage12"]["purchase_order"], ["1", "2"])
        self.assertEqual(set(template["stage12"]["marks"]), {"1", "2"})
        self.assertEqual(template["stage12"]["buy_cutoff_after"], 0)
        self.assertEqual(template["pipeline_timing"]["started_at_utc"], packet["pipeline_timing"]["started_at_utc"])
        self.assertIsNone(template["pipeline_timing"]["assistant_judgment_completed_at_utc"])
        self.assertEqual(race["stage1_immutable"]["recalculated"], False)


if __name__ == "__main__":
    unittest.main()
