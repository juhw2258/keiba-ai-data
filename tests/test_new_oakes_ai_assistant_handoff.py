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
            "ranking": [{"horse_number": 1, "horse_name": "A", "stage1_score": 90}],
            "stage10": {"machine_draft_ranking": [{"horse_number": 1, "rank": 1}]},
            "roles": {"candidate_audit": {"pico_candidates": []}},
        }]}
        packet = build_packet(prediction)
        race = packet["races"][0]
        self.assertEqual(race["race"]["race_key"], "20261227|中山|9")
        self.assertEqual(packet["machine_completed_stages"], list(range(2, 10)))
        self.assertEqual(packet["chatgpt_judgment_stages"], [10, 11, 12])
        self.assertIn("race_key", race["assistant_decision_request"]["response_schema"])
        self.assertIn("win_bet", race["assistant_decision_request"]["response_schema"]["stage11"])
        self.assertIn("win_bet", race["assistant_decision_request"]["response_schema"]["stage11"]["selection_reasons"])
        self.assertIn("marks", race["assistant_decision_request"]["response_schema"]["stage12"])
        self.assertEqual(race["assistant_decision_request"]["status"], "pending_chatgpt_judgment")
        instructions = " ".join(race["assistant_decision_request"]["instructions"])
        self.assertIn("expected_value >= 1.05", instructions)
        self.assertIn("top3_probability >= 0.18", instructions)
        self.assertIn("secondary at most 6", instructions)
        self.assertIn("buy cutoff of at most 6", instructions)


if __name__ == "__main__":
    unittest.main()
