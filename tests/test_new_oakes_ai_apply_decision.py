import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from new_oakes_ai_apply_decision import apply_decision
from new_oakes_ai_assistant_handoff import build_decision_template


class AssistantDecisionFinalizerTests(unittest.TestCase):
    def setUp(self):
        self.prediction = {
            "races": [{
                "date": "20261227", "venue": "中山", "race_number": 9,
                "stage1": {"recalculated": False, "source": "jra_provisional_ranking.json", "runner_count": 3},
                "ability_ranking": [
                    {"horse_number": 1, "rank": 1, "score": 90},
                    {"horse_number": 2, "rank": 2, "score": 85},
                    {"horse_number": 3, "rank": 3, "score": 80},
                ],
                "probability_calibrated": False,
                "ranking": [
                    {"horse_number": 1, "horse_name": "A", "today_integrated_score": 88,
                     "stage1_score": 90, "past_run_peak": 91, "stage1_rank": 1},
                    {"horse_number": 2, "horse_name": "B", "today_integrated_score": 84,
                     "stage1_score": 85, "past_run_peak": 86, "stage1_rank": 2},
                    {"horse_number": 3, "horse_name": "C", "today_integrated_score": 78,
                     "stage1_score": 80, "past_run_peak": 82, "past_run_average": 78,
                     "top3_probability": .10, "condition_fit_score": 80, "pace_fit_score": 85,
                     "stage1_rank": 3},
                ],
                "stage_status": [{"stage": n, "status": "pending_assistant_judgment",
                                  "execution_status": "pending_assistant_judgment"}
                                 for n in (10, 11, 12)],
                "evidence_complete": False, "complete": False,
                "execution_complete": False,
            }]
        }
        self.decision = {
            "race_key": "20261227|中山|9",
            "stage10": {"integrated_ranking": [
                {"horse_number": "2", "rank": 1, "score": 89, "reason": "条件適性"},
                {"horse_number": "1", "rank": 2, "score": 88, "reason": "能力"},
                {"horse_number": "3", "rank": 3, "score": 78, "reason": "展開"},
            ]},
            "stage11": {
                "integrated_assessment": "全頭比較",
                "race_confidence_grade": "B", "race_shape": "平均ペース",
                "axis": ["1", "2"], "expected_value_s": None, "win_bet": None,
                "hole_s": None, "one_change_longshot": None, "pico": [], "secondary": ["3"],
                "selection_reasons": {
                    "axis": "勝ち切り能力", "expected_value_s": "該当なし",
                    "win_bet": "該当なし", "hole_s": "該当なし", "one_change_longshot": "該当なし",
                    "pico": "該当なし", "secondary": "展開と3着以内率",
                },
            },
            "stage12": {
                "purchase_order": ["1", "2", "3"], "buy_cutoff_after": 1,
                "marks": {"1": "◎", "2": "○", "3": "△"},
                "conclusion": "Aを購入", "buy_line": ["1"],
                "all_runners_included": True,
            },
        }

    def test_rejects_stage1_from_noncanonical_source(self):
        self.prediction["races"][0]["stage1"]["source"] = "chatgpt_recalculation.json"
        with self.assertRaisesRegex(ValueError, "jra_provisional_ranking.json"):
            apply_decision(self.prediction, self.decision)

    def test_rejects_stage1_field_count_mismatch(self):
        self.prediction["races"][0]["stage1"]["runner_count"] = 2
        with self.assertRaisesRegex(ValueError, "runner_count"):
            apply_decision(self.prediction, self.decision)

    def test_rejects_modified_stage1_score_or_rank(self):
        self.prediction["races"][0]["ranking"][0]["final_score"] = 91
        with self.assertRaisesRegex(ValueError, "score was modified"):
            apply_decision(self.prediction, self.decision)
        self.prediction["races"][0]["ranking"][0].pop("final_score")
        self.prediction["races"][0]["ability_ranking"][0]["rank"] = 2
        with self.assertRaisesRegex(ValueError, "changed system-generated"):
            apply_decision(self.prediction, self.decision)

    def test_applies_chatgpt_decision_and_preserves_stage1(self):
        result = apply_decision(self.prediction, self.decision)
        race = result["races"][0]
        self.assertEqual(race["stage1"]["recalculated"], False)
        self.assertEqual(race["stage10"]["integrated_ranking"][0]["horse_number"], "2")
        self.assertEqual([x["horse_number"] for x in race["purchase_order"]], ["1", "2", "3"])
        self.assertEqual([x["horse_number"] for x in race["purchase_order"] if x["purchase"]], ["1"])
        self.assertEqual(race["buy_line"], ["A"])
        self.assertEqual(race["assistant_judgment_status"], "complete")
        self.assertTrue(all(x["status"] == "complete" for x in race["stage_status"]))

    def test_no_jra_past_runs_stays_in_full_field_without_fabricated_score(self):
        from copy import deepcopy
        prediction = deepcopy(self.prediction)
        prediction["races"][0]["ranking"][2]["ability_status"] = "NO_PAST_RUNS"
        decision = deepcopy(self.decision)
        decision["stage10"]["integrated_ranking"][2] = {
            "horse_number": "3", "rank": 3, "score": None,
            "reason": "JRA中央の過去走なし。能力点は算出せず全頭順位の最下位に残す",
        }
        decision["stage11"]["secondary"] = []
        decision["stage11"]["selection_reasons"]["secondary"] = "該当なし"
        result = apply_decision(prediction, decision)
        row = result["races"][0]["stage10"]["integrated_ranking"][2]
        self.assertEqual(row["horse_number"], "3")
        self.assertIsNone(row["score"])
        self.assertEqual(row["rank"], 3)

    def test_handoff_decision_template_round_trips_through_finalizer(self):
        race_input = self.prediction["races"][0]
        decision = build_decision_template(race_input, {
            "started_at_utc": "2026-12-23T18:00:00+00:00",
            "machine_handoff_created_at_utc": "2026-12-23T18:00:30+00:00",
            "assistant_judgment_completed_at_utc": None,
        })
        decision["pipeline_timing"]["assistant_judgment_completed_at_utc"] = "2026-12-23T18:01:30+00:00"
        decision["stage10"]["integrated_ranking"] = [
            {"horse_number": "1", "rank": 1, "score": 88, "reason": "能力"},
            {"horse_number": "2", "rank": 2, "score": 84, "reason": "条件"},
            {"horse_number": "3", "rank": 3, "score": 78, "reason": "展開"},
        ]
        decision["stage11"].update({
            "integrated_assessment": "全頭を比較",
            "race_confidence_grade": "B",
            "race_shape": "平均ペース",
            "axis": ["1", "2"],
            "selection_reasons": {
                "axis": "能力と条件の安定", "expected_value_s": "該当なし",
                "win_bet": "該当なし", "hole_s": "該当なし",
                "one_change_longshot": "該当なし", "pico": "該当なし",
                "secondary": "今回は該当なし",
            },
        })
        decision["stage12"].update({
            "purchase_order": ["1", "2", "3"],
            "buy_cutoff_after": 2,
            "marks": {"1": "◎", "2": "○", "3": "△"},
            "conclusion": "上位2頭を購入",
            "buy_line": ["1", "2"],
        })
        result = apply_decision(self.prediction, decision)
        self.assertEqual(result["races"][0]["assistant_judgment_status"], "complete")
        self.assertEqual(result["races"][0]["pipeline_timing"]["full_process_elapsed_seconds"], 90.0)

    def test_applies_multiple_race_decisions_to_one_prediction(self):
        from copy import deepcopy
        from new_oakes_ai_apply_decision import apply_decisions

        second_race = deepcopy(self.prediction["races"][0])
        second_race["date"] = "20261228"
        prediction = {"races": [deepcopy(self.prediction["races"][0]), second_race]}
        second_decision = deepcopy(self.decision)
        second_decision["race_key"] = "20261228|中山|9"
        result = apply_decisions(prediction, [self.decision, second_decision])
        self.assertEqual(
            [race["assistant_judgment_status"] for race in result["races"]],
            ["complete", "complete"],
        )
        self.assertEqual(result["status"], "complete")

    def test_rejects_duplicate_race_keys_in_multi_race_decisions(self):
        from new_oakes_ai_apply_decision import apply_decisions
        with self.assertRaisesRegex(ValueError, "duplicate race_key"):
            apply_decisions(self.prediction, [self.decision, self.decision])

    def test_rejects_purchase_order_missing_runner(self):
        self.decision["stage12"]["purchase_order"] = ["2", "1"]
        with self.assertRaises(ValueError):
            apply_decision(self.prediction, self.decision)

    def test_rejects_nonpurchase_suffix_not_in_stage10_order(self):
        self.decision["stage12"].update({
            "purchase_order": ["1", "3", "2"],
            "buy_cutoff_after": 1,
            "buy_line": ["1"],
        })
        with self.assertRaisesRegex(ValueError, "購入対象外はStage10総合評価順"):
            apply_decision(self.prediction, self.decision)

    def test_rejects_uncalibrated_expected_value_s(self):
        self.decision["stage11"]["expected_value_s"] = "1"
        with self.assertRaises(ValueError):
            apply_decision(self.prediction, self.decision)

    def test_rejects_uncalibrated_win_bet(self):
        self.decision["stage11"]["win_bet"] = "1"
        with self.assertRaises(ValueError):
            apply_decision(self.prediction, self.decision)

    def test_calculates_full_process_time_through_chatgpt_judgment(self):
        self.decision["pipeline_timing"] = {
            "started_at_utc": "2026-12-23T18:00:00+00:00",
            "machine_handoff_created_at_utc": "2026-12-23T18:00:30+00:00",
            "assistant_judgment_completed_at_utc": "2026-12-23T18:01:50+00:00",
            "timing_source": "test",
        }
        result = apply_decision(self.prediction, self.decision)
        timing = result["races"][0]["pipeline_timing"]
        self.assertEqual(timing["machine_elapsed_seconds"], 30.0)
        self.assertEqual(timing["full_process_elapsed_seconds"], 110.0)
        self.assertTrue(timing["full_process_within_120_seconds"])
        self.assertTrue(timing["full_process_within_156_seconds"])
        self.assertEqual(timing["full_process_timing_status"], "measured")

    def test_156_seconds_is_accepted_even_when_120_second_target_is_missed(self):
        self.decision["pipeline_timing"] = {
            "started_at_utc": "2026-12-23T18:00:00+00:00",
            "machine_handoff_created_at_utc": "2026-12-23T18:00:45+00:00",
            "assistant_judgment_completed_at_utc": "2026-12-23T18:02:36+00:00",
            "timing_source": "test",
        }
        result = apply_decision(self.prediction, self.decision)
        timing = result["races"][0]["pipeline_timing"]
        self.assertEqual(timing["full_process_elapsed_seconds"], 156.0)
        self.assertFalse(timing["full_process_within_120_seconds"])
        self.assertTrue(timing["full_process_within_156_seconds"])

    def test_final_artifact_timing_measures_until_json_creation(self):
        from datetime import datetime, timezone
        from new_oakes_ai_apply_decision import stamp_final_artifact_timing
        prediction = {"races": [{
            "date": "20261227", "venue": "中山", "race_number": 9,
            "pipeline_timing": {"started_at_utc": "2026-12-23T18:00:00+00:00"},
        }]}
        stamp_final_artifact_timing(
            prediction, datetime(2026, 12, 23, 18, 2, 36, tzinfo=timezone.utc)
        )
        timing = prediction["races"][0]["pipeline_timing"]
        self.assertEqual(timing["final_artifact_elapsed_seconds"], 156.0)
        self.assertTrue(timing["final_artifact_within_156_seconds"])
        self.assertEqual(timing["final_artifact_timing_status"], "measured")

    def test_missing_full_process_timestamps_remain_unmeasured(self):
        result = apply_decision(self.prediction, self.decision)
        timing = result["races"][0]["pipeline_timing"]
        self.assertIsNone(timing["full_process_elapsed_seconds"])
        self.assertIsNone(timing["full_process_within_120_seconds"])
        self.assertIsNone(timing["full_process_within_156_seconds"])
        self.assertEqual(timing["full_process_timing_status"], "not_measured_missing_timestamps")

    def test_rejects_completion_timestamp_before_machine_handoff(self):
        self.decision["pipeline_timing"] = {
            "started_at_utc": "2026-12-23T18:00:00+00:00",
            "machine_handoff_created_at_utc": "2026-12-23T18:00:45+00:00",
            "assistant_judgment_completed_at_utc": "2026-12-23T18:00:30+00:00",
        }
        with self.assertRaisesRegex(ValueError, "assistant judgment timestamp precedes machine handoff"):
            apply_decision(self.prediction, self.decision)

    def test_rejects_future_completion_timestamp(self):
        self.decision["pipeline_timing"] = {
            "started_at_utc": "2026-12-23T18:00:00+00:00",
            "machine_handoff_created_at_utc": "2026-12-23T18:00:30+00:00",
            "assistant_judgment_completed_at_utc": "2099-01-01T00:00:00+00:00",
        }
        with self.assertRaisesRegex(ValueError, "assistant judgment completion timestamp is more than 5 minutes in the future"):
            apply_decision(self.prediction, self.decision)

    def test_rejects_malformed_pipeline_timing(self):
        self.decision["pipeline_timing"] = ["not", "an", "object"]
        with self.assertRaisesRegex(ValueError, "pipeline_timing must be an object"):
            apply_decision(self.prediction, self.decision)

    def test_requires_win_bet_selection_reason(self):
        self.decision["stage11"]["selection_reasons"].pop("win_bet")
        with self.assertRaisesRegex(ValueError, "selection reason required: win_bet"):
            apply_decision(self.prediction, self.decision)


if __name__ == "__main__":
    unittest.main()
