import importlib.util
import unittest
import json
import subprocess
import sys
import tempfile
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "new_oakes_ai_finalize",
    Path(__file__).resolve().parents[1] / "scripts" / "new_oakes_ai_finalize.py",
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def fixture():
    runners = [{"horse_number": str(n), "stage1_rank": n, "stage1_score": 80-n}
               for n in (1, 2, 3)]
    packet = {
        "pipeline_timing": {
            "started_at_utc": "2026-12-24T00:00:00+00:00",
            "machine_handoff_created_at_utc": "2026-12-24T00:01:00+00:00",
        },
        "races": [{
            "race": {"race_key": "20261224|中山|1"},
            "stage1_immutable": {
                "source_file": "jra_provisional_ranking.json",
                "recalculated": False,
                "ranking_rows": runners,
                "ability_ranking": [{"horse_number": str(n), "rank": n, "score": 80-n}
                                    for n in (1, 2, 3)],
            },
            "stages_2_to_9": [],
            "machine_context_stage10": {},
        }],
    }
    decision = {
        "race_key": "20261224|中山|1",
        "pipeline_timing": {
            "started_at_utc": "2026-12-24T00:00:00+00:00",
            "machine_handoff_created_at_utc": "2026-12-24T00:01:00+00:00",
            "assistant_judgment_completed_at_utc": "2026-12-24T00:02:00+00:00",
        },
        "stage10": {"integrated_ranking": [
            {"horse_number": str(n), "rank": n, "score": 80-n, "reason": "根拠"}
            for n in (1, 2, 3)
        ]},
        "stage11": {
            "integrated_assessment": "全頭比較済み",
            "race_confidence_grade": "B",
            "race_shape": "平均ペース",
            "axis": ["1", "2"],
            "expected_value_s": None,
            "win_bet": None,
            "hole_s": None,
            "one_change_longshot": None,
            "pico": [],
            "secondary": [],
        },
        "stage12": {
            "purchase_order": ["1", "2", "3"],
            "buy_cutoff_after": 2,
            "marks": {"1": "◎", "2": "○", "3": "消"},
            "conclusion": "軸2頭で組み立てる",
            "buy_line": ["1", "2"],
            "all_runners_included": True,
        },
    }
    return {"source_packet": packet, "decision": decision}


class FinalizerTests(unittest.TestCase):
    def test_valid_decision_preserves_stage1_and_emits_final(self):
        final, _, _ = MODULE.validate(fixture())
        self.assertEqual(final["stage1_immutable"]["ability_ranking"],
                         fixture()["source_packet"]["races"][0]["stage1_immutable"]["ability_ranking"])
        self.assertFalse(final["validation"]["stage1_recalculated"])
        self.assertTrue(final["validation"]["all_runners_included"])

    def test_rejects_workout_fields_inside_stage1(self):
        payload = fixture()
        payload["source_packet"]["races"][0]["stage1_immutable"]["ranking_rows"][0]["workout_score"] = 99
        with self.assertRaises(SystemExit):
            MODULE.validate(payload)

    def test_rejects_missing_runner_from_purchase_order(self):
        payload = fixture()
        payload["decision"]["stage12"]["purchase_order"] = ["1", "2"]
        with self.assertRaises(SystemExit):
            MODULE.validate(payload)

    def test_purchase_priority_can_differ_from_stage10_but_nonbuyers_follow_stage10(self):
        payload = fixture()
        payload["decision"]["stage12"].update({
            "purchase_order": ["3", "1", "2"],
            "buy_cutoff_after": 1,
            "buy_line": ["3"],
        })
        final, _, _ = MODULE.validate(payload)
        self.assertEqual(final["chatgpt_decision_stages_10_to_12"]["stage12"]["purchase_order"][0], "3")

    def test_rejects_nonbuyers_out_of_stage10_order(self):
        payload = fixture()
        payload["decision"]["stage12"].update({
            "purchase_order": ["3", "2", "1"],
            "buy_cutoff_after": 1,
            "buy_line": ["3"],
        })
        with self.assertRaises(SystemExit):
            MODULE.validate(payload)

    def test_rejects_more_than_six_buyers(self):
        payload = fixture()
        payload["decision"]["stage12"]["buy_cutoff_after"] = 7
        with self.assertRaises(SystemExit):
            MODULE.validate(payload)

    def test_rejects_incomplete_stage10(self):
        payload = fixture()
        payload["decision"]["stage10"]["integrated_ranking"].pop()
        with self.assertRaises(SystemExit):
            MODULE.validate(payload)

    def test_cli_writes_final_json_and_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "decision.json"
            output = root / "final.json"
            report = root / "report.md"
            source.write_text(json.dumps(fixture(), ensure_ascii=False), encoding="utf-8")
            subprocess.run([
                sys.executable, str(Path(MODULE.__file__)),
                "--input", str(source), "--output", str(output), "--report", str(report),
            ], check=True, capture_output=True, text=True)
            final = json.loads(output.read_text(encoding="utf-8"))
            self.assertTrue(final["validation"]["passed"])
            rendered = report.read_text(encoding="utf-8")
            self.assertIn("12 最終印（実際の購入順）", rendered)
            self.assertIn("能力ランキング", rendered)
            self.assertIn("調教ランキング", rendered)
            self.assertIn("## 穴S", rendered)


if __name__ == "__main__":
    unittest.main()
