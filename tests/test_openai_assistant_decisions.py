import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import openai_assistant_decisions as api


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload


class OpenAIAssistantDecisionTests(unittest.TestCase):
    def setUp(self):
        self.race = {
            "race_key": "2026-12-20|中山|9",
            "assistant_judgment_status": "pending",
            "assistant_handoff": {
                "race_identity": {"date": "2026-12-20", "venue": "中山", "race_number": 9},
                "all_horses": [{"horse_number": 1}, {"horse_number": 2}],
            },
            "stage_status": [{"stage": 10, "status": "pending_assistant_judgment"}],
        }
        self.decision = {
            "race_key": self.race["race_key"],
            "stage10": {
                "integrated_assessment": "能力と展開を総合評価",
                "race_confidence_grade": "B",
                "race_shape": "平均ペース",
            },
            "stage11": {
                "axis": ["1", "2"],
                "expected_value_s": None,
                "win_bet": None,
                "hole_s": None,
                "one_change_longshot": None,
                "pico": [],
                "secondary": ["2"],
            },
            "stage12": {
                "purchase_order": ["1", "2"],
                "buy_cutoff_after": 1,
                "marks": [
                    {"horse_number": "1", "mark": "◎"},
                    {"horse_number": "2", "mark": "△"},
                ],
                "conclusion": "1頭を購入",
            },
        }

    def _response(self, decision):
        return {
            "status": "completed",
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": json.dumps(decision, ensure_ascii=False)}],
            }],
        }

    def test_request_uses_responses_api_structured_output_and_normalizes_marks(self):
        captured = {}

        def opener(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = request.headers
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return FakeResponse(self._response(self.decision))

        result = api.request_decision(self.race, api_key="test-key", model="test-model", opener=opener)
        self.assertEqual(captured["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(captured["body"]["model"], "test-model")
        self.assertEqual(captured["body"]["store"], False)
        self.assertEqual(captured["body"]["text"]["format"]["type"], "json_schema")
        self.assertEqual(result["stage12"]["marks"], {"1": "◎", "2": "△"})

    def test_request_rejects_wrong_race_key(self):
        wrong = dict(self.decision)
        wrong["race_key"] = "2026-12-20|東京|9"

        def opener(request, timeout):
            return FakeResponse(self._response(wrong))

        with self.assertRaisesRegex(RuntimeError, "race_key mismatch"):
            api.request_decision(self.race, api_key="test-key", model="test-model", opener=opener)

    def test_request_requires_api_key_and_model(self):
        with self.assertRaisesRegex(RuntimeError, "OPENAI_API_KEY"):
            api.request_decision(self.race, api_key="", model="test-model")
        with self.assertRaisesRegex(RuntimeError, "OPENAI_MODEL"):
            api.request_decision(self.race, api_key="test-key", model="")

    def test_generate_decisions_skips_already_completed_races(self):
        completed = dict(self.race)
        completed["assistant_judgment_status"] = "complete"

        def opener(request, timeout):
            return FakeResponse(self._response(self.decision))

        result = api.generate_decisions([completed, self.race], api_key="test-key",
                                        model="test-model", opener=opener)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["race_key"], self.race["race_key"])

    def test_request_rejects_noncompleted_response(self):
        def opener(request, timeout):
            return FakeResponse({"status": "incomplete", "output": []})

        with self.assertRaisesRegex(RuntimeError, "did not complete"):
            api.request_decision(self.race, api_key="test-key", model="test-model", opener=opener)


if __name__ == "__main__":
    unittest.main()
