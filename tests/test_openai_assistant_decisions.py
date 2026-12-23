import json
import os
import sys
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import openai_assistant_decisions as api
import jra_classic_prediction as classic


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
        self.assertEqual(captured["body"]["reasoning"]["effort"], "high")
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

    def test_request_rejects_non_ascii_api_key_with_safe_guidance(self):
        with self.assertRaisesRegex(RuntimeError, "actual OpenAI API token"):
            api.request_decision(self.race, api_key="OpenAIのAPIキー", model="gpt-6-luna")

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


    def test_cli_api_mode_finalizes_stages_10_to_12_and_reports_execution_complete(self):
        race = {
            "date": "2026-12-20", "venue": "中山", "race_number": 9,
            "conditions": {"surface": "芝", "distance_m": 1800},
            "pace_forecast": {"scenario": "ミドルペース想定", "coverage": 1.0},
            "opponent_level_coverage": 1.0,
            "ranking": [
                {"horse_number": 1, "horse_name": "A", "provisional_score": 90,
                 "condition_adjusted_score": 90, "past_run_average": 85, "past_run_peak": 92,
                 "opponent_level_average": 80, "opponent_level_peak": 90},
                {"horse_number": 2, "horse_name": "B", "provisional_score": 80,
                 "condition_adjusted_score": 80, "past_run_average": 78, "past_run_peak": 82,
                 "opponent_level_average": 70, "opponent_level_peak": 82},
            ],
        }
        decision = {
            "race_key": "2026-12-20|中山|9",
            "stage10": {"integrated_assessment": "能力・展開を総合", "race_confidence_grade": "B", "race_shape": "ミドル"},
            "stage11": {"axis": ["1", "2"], "expected_value_s": None, "win_bet": None,
                        "hole_s": None, "one_change_longshot": None, "pico": [], "secondary": []},
            "stage12": {"purchase_order": ["1", "2"], "buy_cutoff_after": 1,
                        "marks": {"1": "◎", "2": "△"}, "conclusion": "軸1頭を購入"},
        }
        with tempfile.TemporaryDirectory() as directory:
            ranking_path = Path(directory) / "ranking.json"
            output_path = Path(directory) / "output.json"
            ranking_path.write_text(json.dumps({"races": [race]}), encoding="utf-8")
            argv = ["jra_classic_prediction.py", "--ranking", str(ranking_path),
                    "--assistant-api", "--output", str(output_path)]
            with patch.object(sys, "argv", argv), \
                 patch.dict(os.environ, {"OPENAI_API_KEY": "test-key", "OPENAI_MODEL": "使用するOpenAI APIのモデルID"}), \
                 patch("openai_assistant_decisions.generate_decisions", return_value=[decision]) as generate:
                classic.main()
                generate.assert_called_once()
                self.assertEqual(generate.call_args.kwargs["model"], "gpt-6-luna")
            output = json.loads(output_path.read_text(encoding="utf-8"))
        final_race = output["races"][0]
        self.assertEqual(final_race["assistant_judgment_status"], "complete")
        self.assertTrue(final_race["execution_complete"])
        self.assertEqual([x["status"] for x in final_race["stage_status"][9:]], ["complete", "complete", "complete"])
        self.assertEqual(final_race["buy_line"], ["A"])
        self.assertEqual(output["execution_status"], "complete")


if __name__ == "__main__":
    unittest.main()
