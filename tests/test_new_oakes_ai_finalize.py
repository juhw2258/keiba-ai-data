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
    runners = [{"horse_number": str(n), "horse_name": f"馬{n}", "stage1_rank": n, "stage1_score": 80-n,
                "past_run_peak": 90-n, "past_run_average": 85-n, "recent_score": 84-n,
                "past_run_consistency": 80-n, "trend": 2}
               for n in (1, 2, 3)]
    packet = {
        "pipeline_timing": {
            "started_at_utc": "2026-12-24T00:00:00+00:00",
            "machine_handoff_created_at_utc": "2026-12-24T00:01:00+00:00",
        },
        "races": [{
            "race": {"race_key": "20261224|中山|1"},
            "stage1_immutable": {
                "system_generated": True,
                "source_file": "jra_provisional_ranking.json",
                "field_ranked_count": len(runners),
                "recalculated": False,
                "ranking_rows": runners,
                "ability_ranking": [{"horse_number": str(n), "rank": n, "score": 80-n}
                                    for n in (1, 2, 3)],
            },
            "stages_2_to_9": [
                {"stage": 2, "name": "展開", "status": "complete", "pace_forecast": {"scenario": "平均ペース"}},
                {"stage": 3, "name": "馬場", "status": "partial", "day_bias_note": "当日未確認", "day_bias_status": "saved_baseline"},
                {"stage": 4, "name": "参考レース", "status": "complete", "per_horse": [
                    {"horse_number": str(n), "horse_name": f"馬{n}", "reference_race_count": 4,
                     "scored_run_count": 4, "peak": 90-n, "average": 85-n, "recent": 84-n,
                     "trend": 2, "reference_review_complete": True, "missing_evidence": []}
                    for n in (1, 2, 3)]},
                {"stage": 5, "name": "確率", "status": "complete", "probability_model": "test model",
                 "probability_calibrated": False, "probabilities": [
                    {"horse_number": str(n), "horse_name": f"馬{n}", "win_probability": .2, "top3_probability": .6}
                    for n in (1, 2, 3)]},
                {"stage": 6, "name": "期待値", "status": "partial", "ranking": [
                    {"rank": 1, "horse_number": "1", "horse_name": "馬1", "odds": 3.0, "expected_value": .6},
                    {"rank": None, "horse_number": "2", "horse_name": "馬2", "odds": None, "expected_value": None},
                    {"rank": None, "horse_number": "3", "horse_name": "馬3", "odds": None, "expected_value": None}]},
                {"stage": 7, "name": "単勝", "status": "partial", "assessments": [
                    {"horse_number": str(n), "horse_name": f"馬{n}", "assessment": "不可"} for n in (1, 2, 3)]},
                {"stage": 8, "name": "対戦", "status": "complete", "ranking": [
                    {"rank": n, "horse_number": str(n), "horse_name": f"馬{n}", "score": 80-n,
                     "opponent_level_grade": "高水準・中", "opponent_level_peak": 85-n, "evidence_status": "available"}
                    for n in (1, 2, 3)]},
                {"stage": 9, "name": "調教", "status": "complete", "ranking": [
                    {"rank": n, "horse_number": str(n), "horse_name": f"馬{n}", "score": 90-n,
                     "confidence": .8, "evidence_status": "available"}
                    for n in (1, 2, 3)]},
            ],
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
            "selection_reasons": {
                "axis": "勝ち切る力と条件適性", "expected_value_s": "校正条件未達",
                "win_bet": "期待値基準未達", "hole_s": "条件未達",
                "one_change_longshot": "条件未達", "pico": "条件未達",
                "secondary": "3項目を比較",
            },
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

    def test_rejects_stage1_rank_or_score_changed_from_system_output(self):
        payload = fixture()
        payload["source_packet"]["races"][0]["stage1_immutable"]["ability_ranking"][0]["score"] += 1
        with self.assertRaises(SystemExit):
            MODULE.validate(payload)

    def test_rejects_stage1_not_marked_as_system_generated(self):
        payload = fixture()
        payload["source_packet"]["races"][0]["stage1_immutable"]["system_generated"] = False
        with self.assertRaises(SystemExit):
            MODULE.validate(payload)

    def test_rejects_workout_fields_inside_stage1(self):
        payload = fixture()
        payload["source_packet"]["races"][0]["stage1_immutable"]["ranking_rows"][0]["workout_score"] = 99
        with self.assertRaises(SystemExit):
            MODULE.validate(payload)

    def test_rejects_missing_role_selection_reason(self):
        payload = fixture()
        payload["decision"]["stage11"]["selection_reasons"]["secondary"] = ""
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

    def test_report_includes_all_required_rankings_and_purchase_priority(self):
        payload = fixture()
        payload["decision"]["stage12"].update({
            "purchase_order": ["3", "1", "2"],
            "buy_cutoff_after": 1,
            "buy_line": ["3"],
        })
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "report.md"
            source = Path(directory) / "decision.json"
            source.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            subprocess.run([
                sys.executable, str(Path(MODULE.__file__)),
                "--input", str(source), "--output", str(Path(directory) / "final.json"),
                "--report", str(report),
            ], check=True, capture_output=True, text=True)
            rendered = report.read_text(encoding="utf-8")
        for section in ("## 1 レース自信度", "## 2 ペース", "## 3 軸", "## 4 期待値S",
                        "## 5 単勝評価", "## 6 能力ランキング", "⑧ 過去対戦レベルランキング",
                        "## 7 調教ランキング", "## 8 ピコ型", "## 9 穴S",
                        "## 12 最終印（実際の購入順）", "## 13 最終チェック"):
            self.assertIn(section, rendered)
        ordered_sections = ["## 1 レース自信度", "## 2 ペース", "## 3 軸", "## 4 期待値S",
                            "## 5 単勝評価", "## 6 能力ランキング", "## 7 調教ランキング",
                            "## 8 ピコ型", "## 9 穴S", "## 12 最終印（実際の購入順）",
                            "## 11 結論", "## 12 買いライン", "## 13 最終チェック"]
        positions = [rendered.index(section) for section in ordered_sections]
        self.assertEqual(positions, sorted(positions))
        self.assertLess(rendered.index("3 馬3"), rendered.index("1 馬1"))
        self.assertEqual(rendered.count("────────────"), 1)
        self.assertEqual(rendered.count("<u>"), 1)
        self.assertIn("紐0頭", rendered)
        self.assertIn("買いライン", rendered)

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
            self.assertIn("## 9 穴S", rendered)


if __name__ == "__main__":
    unittest.main()
