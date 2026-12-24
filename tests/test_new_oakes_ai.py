import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import new_oakes_ai
from new_oakes_ai_assistant_handoff import build_packet
from new_oakes_ai_apply_decision import apply_decision


class NewOakesPipelineTests(unittest.TestCase):
    def setUp(self):
        self.race = {
            "date": "20261227", "venue": "中山", "race_number": 9,
            "race_title": "3歳以上1勝クラス",
            "conditions": {"surface": "芝", "distance_m": 1600, "direction": "右", "course_variant": "外"},
            "pace_forecast": {"scenario": "ミドルペース想定", "coverage": 1.0, "notes": "先行2頭"},
            "opponent_level_coverage": 1.0,
            "ranking": [
                {"horse_number": 1, "horse_name": "テストホースA", "provisional_score": 88.0,
                 "rank": 1, "condition_fit_score": 88, "draw_fit_score": 82,
                 "past_run_average": 85, "past_run_peak": 91, "opponent_level_average": 82,
                 "opponent_level_peak": 87, "running_style": "先行", "pace_fit_score": 78,
                 "workout_score": 90, "workout_confidence": 0.9,
                 "past_runs": [{"score": 91, "evidence": {"missing_evidence": []}}]},
                {"horse_number": 2, "horse_name": "テストホースB", "provisional_score": 84.0,
                 "rank": 2, "condition_fit_score": 78, "draw_fit_score": 72,
                 "past_run_average": 82, "past_run_peak": 88, "opponent_level_average": 80,
                 "opponent_level_peak": 85, "running_style": "差し", "pace_fit_score": 82,
                 "workout_score": 80, "workout_confidence": 0.8,
                 "past_runs": [{"score": 88, "evidence": {"missing_evidence": []}}]},
                {"horse_number": 3, "horse_name": "テストホースC", "provisional_score": 78.0,
                 "rank": 3, "condition_fit_score": 76, "draw_fit_score": 70,
                 "past_run_average": 76, "past_run_peak": 83, "opponent_level_average": 75,
                 "opponent_level_peak": 81, "running_style": "追込", "pace_fit_score": 74,
                 "workout_score": 75, "workout_confidence": 0.7,
                 "past_runs": [{"score": 83, "evidence": {"missing_evidence": []}}]},
            ],
        }
        self.data = {
            "market": {"horses": {"1": {"win_odds": 2.4}, "2": {"win_odds": 4.8}, "3": {"win_odds": 12.0}}},
            "workouts": {"horses": {}}, "workout_videos": {"horses": {}},
            "bias": {"races": {"20261227|中山|9": {"bias": {"front": 1.5, "closer": -0.5}, "note": "当日確認"}}},
            "track_conditions": {"venues": {}}, "calibration": {}, "source_date": "20261227",
        }

    def build(self):
        return new_oakes_ai.build_new_oakes_race(self.race, self.data)

    def test_runs_only_stages_2_to_12_and_preserves_stage1_exactly(self):
        result = self.build()
        self.assertEqual(result["stage_count"], 12)
        self.assertEqual([x["stage"] for x in result["stage_status"]], list(range(2, 13)))
        self.assertFalse(result["stage1"]["recalculated"])
        scores = {str(h["horse_number"]): h["final_score"] for h in result["ranking"]}
        ranks = {str(h["horse_number"]): h["stage1_rank"] for h in result["ranking"]}
        self.assertEqual(scores, {"1": 88.0, "2": 84.0, "3": 78.0})
        self.assertEqual(ranks, {"1": 1, "2": 2, "3": 3})
        self.assertTrue(all(h["stage1_score_preserved"] for h in result["ranking"]))

    def test_final_purchase_order_contains_every_runner_once(self):
        result = self.build()
        order = [str(x["horse_number"]) for x in result["purchase_order"]]
        self.assertEqual(set(order), {"1", "2", "3"})
        self.assertEqual(len(order), 3)
        self.assertTrue(result["stage12"]["all_runners_available"])
        self.assertEqual(result["stage12"]["machine_draft_buy_cutoff_after"], 3)
        self.assertEqual(result["assistant_judgment_status"], "pending_chatgpt_judgment")
        self.assertFalse(result["execution_complete"])
        self.assertFalse(result["evidence_complete"])
        self.assertTrue(all(
            stage["execution_status"] == "pending_assistant_judgment"
            for stage in result["stage_status"] if stage["stage"] in (10, 11, 12)
        ))

    def test_stage8_uses_system_average_only_global_rank_not_ability_row_order(self):
        rows = [
            {"horse_number": 1, "horse_name": "A", "opponent_level_average": 47.2,
             "opponent_level_peak": 47.2, "opponent_level_global_rank": 1},
            {"horse_number": 15, "horse_name": "B", "opponent_level_average": 47.2,
             "opponent_level_peak": 47.2, "opponent_level_global_rank": 3},
            {"horse_number": 12, "horse_name": "C", "opponent_level_average": 47.2,
             "opponent_level_peak": 60.0, "opponent_level_global_rank": 2},
        ]
        ranked = new_oakes_ai.opponent_evidence_ranking(rows)
        self.assertEqual([x["horse_name"] for x in ranked], ["A", "C", "B"])
        self.assertEqual([x["rank"] for x in ranked], [1, 2, 3])
        self.assertEqual([x["score"] for x in ranked], [47.2, 47.2, 47.2])
        self.assertEqual([x["global_rank"] for x in ranked], [1, 2, 3])

    def test_opponent_and_workout_reports_are_not_double_counted(self):
        result = self.build()
        stages = {x["stage"]: x for x in result["stage_status"]}
        self.assertFalse(stages[8]["score_added_again"])
        self.assertFalse(stages[9]["score_added_to_ability_again"])
        self.assertEqual(len(stages[8]["ranking"]), 3)
        self.assertEqual(len(stages[9]["ranking"]), 3)



    def test_stage7_lists_odds_without_making_buy_no_decision(self):
        result = self.build()
        stage7 = next(x for x in result["stage_status"] if x["stage"] == 7)
        self.assertEqual(stage7["status"], "complete")
        self.assertEqual(
            [x["win_odds"] for x in stage7["assessments"]],
            [2.4, 4.8, 12.0],
        )
        self.assertTrue(all(x["assessment"] == "取得済み" for x in stage7["assessments"]))
        self.assertTrue(all("win_odds" in x for x in stage7["assessments"]))


    def test_opponent_stage_requires_complete_unique_reference_field_prior_coverage(self):
        for horse in self.race["ranking"]:
            horse["opponent_reference_race_count"] = 1
            horse["opponent_level_coverage"] = 1.0
            horse["opponent_reference_races"] = [{
                "race_url": "https://jra.test/shared-reference",
                "race_strength_evidence_coverage": {"field_prior_history": 1.0},
                "race_strength_coverage": 1.0,
            }]
        complete = self.build()
        stage8 = next(x for x in complete["stage_status"] if x["stage"] == 8)
        self.assertEqual(stage8["status"], "complete")
        self.assertEqual(stage8["reference_race_count"], 1)
        self.assertEqual(stage8["reference_field_prior_coverage"], 1.0)

        self.race["ranking"][2]["opponent_reference_races"].append({
            "race_url": "https://jra.test/second-reference",
            "race_strength_evidence_coverage": {"field_prior_history": 0.5},
            "race_strength_coverage": 0.5,
        })
        partial = self.build()
        stage8 = next(x for x in partial["stage_status"] if x["stage"] == 8)
        self.assertEqual(stage8["status"], "partial")
        self.assertEqual(stage8["reference_race_count"], 2)
        self.assertEqual(stage8["reference_field_prior_coverage"], 0.75)
        self.assertEqual(stage8["reference_races_with_complete_prior_ability_evidence"], 1)
        self.assertEqual(stage8["reference_scoring_coverage"], 0.75)
        self.assertEqual(stage8["reference_races_with_complete_scoring_evidence"], 1)




    def test_opponent_stage_is_partial_when_any_horse_has_unfetched_reference_races(self):
        for horse in self.race["ranking"]:
            horse["opponent_reference_race_count"] = 2
            horse["opponent_level_coverage"] = 1.0
            horse["opponent_reference_races"] = [{
                "race_url": "https://jra.test/shared-reference",
                "race_strength_evidence_coverage": {"field_prior_history": 1.0},
                "race_strength_coverage": 1.0,
            }]
        self.race["ranking"][0]["opponent_level_coverage"] = 0.5
        result = self.build()
        stage8 = next(x for x in result["stage_status"] if x["stage"] == 8)
        self.assertEqual(stage8["status"], "partial")
        self.assertEqual(stage8["horse_reference_coverage"], 0.833)
        self.assertEqual(stage8["horses_with_complete_reference_coverage"], 2)


    def test_opponent_stage_ties_use_average_only_and_preserve_target_order(self):
        for horse, peak, h2h in zip(self.race["ranking"], (47.2, 60.0, 55.0), (1.0, 99.0, 50.0)):
            horse["opponent_level_average"] = 47.2
            horse["opponent_level_peak"] = peak
            horse["direct_head_to_head_score"] = h2h
        result = self.build()
        stage8 = next(x for x in result["stage_status"] if x["stage"] == 8)
        self.assertEqual([row["horse_number"] for row in stage8["ranking"]], ["1", "2", "3"])


    def test_stage8_accepts_verified_no_prior_start_reference_races(self):
        for horse in self.race["ranking"]:
            horse["opponent_level_coverage"] = 1.0
            horse["opponent_reference_race_count"] = 1
            horse["opponent_reference_races"] = [{
                "race_url": "https://jra.test/debut-reference",
                "race_strength_coverage": 0.8,
                "race_strength_not_applicable_weight": 0.2,
                "race_strength_evidence_coverage": {"field_prior_history": 0.0},
                "race_strength_field_prior_history_status": "not_applicable_no_prior_starts",
            }]
        result = self.build()
        stage8 = next(x for x in result["stage_status"] if x["stage"] == 8)
        self.assertEqual(stage8["status"], "complete")
        self.assertEqual(stage8["reference_races_with_no_prior_starts"], 1)
        self.assertEqual(stage8["reference_field_prior_coverage"], 1.0)
        self.assertEqual(stage8["reference_scoring_coverage"], 1.0)

    def test_uncalibrated_probabilities_do_not_create_ev_or_hole_s(self):
        result = self.build()
        self.assertFalse(result["probability_calibrated"])
        self.assertIsNone(result["roles"]["expected_value_s"])
        self.assertIsNone(result["roles"]["hole_s"])
        self.assertIsNone(result["roles"]["win_bet"])

    def test_missing_evidence_is_retained_in_rankings_not_dropped(self):
        self.race["ranking"][2]["workout_score"] = None
        self.race["ranking"][2]["opponent_level_average"] = None
        result = self.build()
        stage8 = next(x for x in result["stage_status"] if x["stage"] == 8)
        stage9 = next(x for x in result["stage_status"] if x["stage"] == 9)
        self.assertEqual(len(stage8["ranking"]), 3)
        self.assertEqual(len(stage9["ranking"]), 3)
        self.assertEqual(stage8["ranking"][-1]["evidence_status"], "not_available")
        self.assertEqual(stage9["ranking"][-1]["evidence_status"], "not_available")

    def test_verified_newcomer_with_zero_jra_starts_is_not_marked_missing(self):
        self.race["race_title"] = "2歳新馬"
        for horse in self.race["ranking"]:
            horse["past_runs"] = []
            horse["ability_status"] = "WORKOUT_ONLY"
            horse["history_checked"] = True
            horse["history_total_starts"] = 0
            horse["history_source"] = "official_horse_profile"
            horse["history_scope"] = "JRA_official_only"
            horse["coverage"] = {"required_past_runs": 0}
        result = self.build()
        stage4 = next(x for x in result["stage_status"] if x["stage"] == 4)
        self.assertEqual(stage4["status"], "complete")
        self.assertTrue(all(x["history_retrieval_complete"] for x in stage4["per_horse"]))

    def test_reference_review_requires_verified_full_history_coverage(self):
        for horse in self.race["ranking"]:
            horse["history_checked"] = True
            horse["history_total_starts"] = 2
            horse["history_source"] = "official_horse_profile"
            horse["history_scope"] = "JRA_official_only"
            horse["coverage"] = {"required_past_runs": 2}
            horse["past_runs"][0]["race_url"] = "https://www.jra.go.jp/JRADB/accessS.html?CNAME=test"
        partial = self.build()
        stage4 = next(x for x in partial["stage_status"] if x["stage"] == 4)
        self.assertEqual(stage4["status"], "partial")
        self.assertFalse(stage4["per_horse"][0]["history_retrieval_complete"])

        for horse in self.race["ranking"]:
            horse["history_total_starts"] = 1
            horse["coverage"]["required_past_runs"] = 1
        complete = self.build()
        stage4 = next(x for x in complete["stage_status"] if x["stage"] == 4)
        self.assertEqual(stage4["status"], "complete")
        self.assertTrue(all(x["history_retrieval_complete"] for x in stage4["per_horse"]))
        self.assertTrue(all(x["past_run_scoring_complete"] for x in stage4["per_horse"]))

        self.race["ranking"][1]["past_runs"][0]["score"] = None
        unscored = self.build()
        stage4 = next(x for x in unscored["stage_status"] if x["stage"] == 4)
        self.assertEqual(stage4["status"], "partial")
        self.assertFalse(stage4["per_horse"][1]["past_run_scoring_complete"])

    def test_reference_race_review_exposes_lap_pace_and_missing_evidence(self):
        self.race["ranking"][0]["past_runs"][0]["evidence"].update({
            "finish": 2, "field_size": 12, "gap_lengths": 0.2,
            "race_level": 72, "verified_weight": 75,
            "pace_evidence": {"pace_shape": "前傾", "early_position_ratio": 0.2},
            "position_evidence": {"3コーナー": 3, "4コーナー": 2},
            "effort_evidence": {"final_3f": 34.1},
            "dimension_raw_scores": {"走破内容": 80},
            "missing_evidence": ["不利・条件面"],
        })
        result = self.build()
        stage4 = next(x for x in result["stage_status"] if x["stage"] == 4)
        reviewed = stage4["per_horse"][0]["reference_races"][0]
        self.assertEqual(reviewed["pace_shape"], "前傾")
        self.assertEqual(reviewed["final_3f"], 34.1)
        self.assertIn("不利・条件面", reviewed["missing_evidence"])
        self.assertFalse(reviewed.get("stage1_score_changed", False))

    def test_official_opponent_score_bands_are_used(self):
        self.assertEqual(new_oakes_ai.opponent_grade(90), "最上位")
        self.assertEqual(new_oakes_ai.opponent_grade(72), "高水準・大")
        self.assertEqual(new_oakes_ai.opponent_grade(65), "高水準・中")
        self.assertEqual(new_oakes_ai.opponent_grade(58), "高水準・小")
        self.assertEqual(new_oakes_ai.opponent_grade(53), "標準上位")
        self.assertEqual(new_oakes_ai.opponent_grade(47), "標準")
        self.assertEqual(new_oakes_ai.opponent_grade(46), "低め")

    def test_2yo_condition_fit_is_used_but_low_confidence_workout_is_not(self):
        self.race["race_title"] = "2歳未勝利"
        self.data["bias"] = {}
        self.race["ranking"][0]["workout_score"] = 100
        self.race["ranking"][0]["workout_confidence"] = 0.4
        result = self.build()
        horse = next(h for h in result["ranking"] if str(h["horse_number"]) == "1")
        self.assertEqual(horse["probability_basis_score"], 90.25)
        self.assertEqual(horse["today_adjustment"], 2.25)
        self.assertIn("根拠信頼度が低く総合補正には不使用", " ".join(horse["today_fit_reasons"]))

    def test_non_2yo_condition_corrections_are_not_added_twice(self):
        self.data["bias"] = {}
        result = self.build()
        horse = next(h for h in result["ranking"] if str(h["horse_number"]) == "1")
        # Stage 1 already contains condition/draw/opponent corrections in normal races.
        self.assertEqual(horse["today_adjustment"], 0.5)
        self.assertTrue(any("能力点に反映済み" in x for x in horse["today_fit_reasons"]))

    def test_confirmed_inner_front_bias_scores_gate_fit_from_manual_gate_numbers(self):
        self.race["conditions"]["course_variant"] = "内"
        for horse in self.race["ranking"]:
            horse["draw_fit_score"] = None
        self.data["market"]["horses"]["1"]["gate_number"] = 1
        self.data["market"]["horses"]["2"]["gate_number"] = 8
        self.data["market"]["horses"]["3"]["gate_number"] = 4
        self.data["bias"]["races"]["20261227|中山|9"]["note"] = "当日観測：内回りはイン前有利"
        result = self.build()
        by_number = {str(h["horse_number"]): h for h in result["ranking"]}
        self.assertEqual(by_number["1"]["draw_fit_score"], 95)
        self.assertEqual(by_number["2"]["draw_fit_score"], 60)
        self.assertEqual(by_number["3"]["draw_fit_score"], 85)
        self.assertIn("verified course-specific track bias", by_number["1"]["draw_fit_source"])

    def test_duplicate_runner_numbers_fail_closed(self):
        self.race["ranking"][2]["horse_number"] = 2
        with self.assertRaises(ValueError):
            self.build()

    def test_markdown_has_required_final_section_and_all_horses(self):
        result = self.build()
        report = new_oakes_ai.render_markdown(result)
        self.assertIn("10 最終印（ChatGPT判断待ち・暫定一覧）", report)
        self.assertIn("購入境界：ChatGPT判断待ち", report)
        self.assertNotIn("|軸|購入|", report)
        self.assertNotIn("## 12 最終印", report)
        self.assertIn("## 1 レース自信度", report)
        self.assertIn("## 5 単勝評価", report)
        self.assertIn("## 6 能力ランキング", report)
        self.assertIn("## 7 調教ランキング（①能力点に混ぜない）", report)
        self.assertIn("## 13 最終チェック", report)
        headings = [line for line in report.splitlines() if line.startswith("## ")]
        expected = ["## 1 レース自信度", "## 2 ペース", "## 3 軸", "## 4 期待値S",
                    "## 5 単勝評価", "## 6 能力ランキング", "## 7 調教ランキング（①能力点に混ぜない）",
                    "## 8 ピコ型", "## 9 穴S", "## 10 最終印（ChatGPT判断待ち・暫定一覧）",
                    "## 11 結論", "## 12 買いライン", "## 13 最終チェック"]
        self.assertEqual(headings, expected)
        self.assertIn("最終印直前確認：レース自信度", report)
        self.assertIn("紐頭数", report)
        self.assertIn("\n## 2 ペース\n", report)
        self.assertNotIn("\\n## 2 ペース", report)
        self.assertIn("テストホースA", report)
        self.assertIn("テストホースB", report)
        self.assertIn("テストホースC", report)

    def test_final_report_displays_win_bet_selection_rationale(self):
        result = self.build()
        result["assistant_judgment_status"] = "complete"
        result["stage11"]["selection_reasons"] = {
            "axis": "能力と条件", "expected_value_s": "該当なし",
            "win_bet": "勝率と期待値が基準未達のため不可",
            "hole_s": "該当なし", "one_change_longshot": "該当なし",
            "pico": "該当なし", "secondary": "該当なし",
        }
        result["stage12"]["conclusion"] = "全頭比較完了"
        result["stage12"]["buy_cutoff_after"] = 2
        result["stage12"]["all_runners_included"] = True
        result["conclusion"]["win_bet"] = None
        result["conclusion"]["win_bet_status"] = "不可"
        report = new_oakes_ai.render_markdown(result)
        self.assertIn("- 単勝オッズ：全頭の単勝オッズ取得済み", report)

    def test_full_machine_handoff_decision_and_final_report_integration(self):
        machine_race = self.build()
        prediction = {"races": [machine_race]}
        with patch("new_oakes_ai_assistant_handoff.pipeline_timing_from_environment", return_value={
            "started_at_utc": "2026-12-23T18:00:00+00:00",
            "machine_handoff_created_at_utc": "2026-12-23T18:00:30+00:00",
            "assistant_judgment_completed_at_utc": None,
            "timing_source": "integration_test",
        }):
            packet = build_packet(prediction)
        packet_race = packet["races"][0]
        self.assertEqual(len(packet_race["stage1_immutable"]["ranking_rows"]), 3)
        self.assertEqual(packet["chatgpt_judgment_stages"], [10, 11, 12])

        decision = {
            "race_key": "20261227|中山|9",
            "pipeline_timing": {
                **packet["pipeline_timing"],
                "assistant_judgment_completed_at_utc": "2026-12-23T18:01:50+00:00",
            },
            "stage10": {"integrated_ranking": [
                {"horse_number": "1", "rank": 1, "score": 90, "reason": "能力と条件"},
                {"horse_number": "2", "rank": 2, "score": 87, "reason": "展開適性"},
                {"horse_number": "3", "rank": 3, "score": 80, "reason": "相手水準"},
            ]},
            "stage11": {
                "integrated_assessment": "全3頭の能力・条件・展開を比較",
                "race_confidence_grade": "B", "race_shape": "平均ペース想定",
                "axis": ["1", "2"], "expected_value_s": None, "win_bet": None,
                "hole_s": None, "one_change_longshot": None, "pico": [], "secondary": ["3"],
                "selection_reasons": {
                    "axis": "能力と今回条件の総合評価",
                    "expected_value_s": "校正条件未達のため該当なし",
                    "win_bet": "校正条件未達のため不可",
                    "hole_s": "校正条件未達のため該当なし",
                    "one_change_longshot": "条件未達のため該当なし",
                    "pico": "条件未達のため該当なし",
                    "secondary": "3着以内率と今回条件の2項目を確認",
                },
            },
            "stage12": {
                "purchase_order": ["1", "2", "3"], "buy_cutoff_after": 2,
                "marks": {"1": "◎", "2": "○", "3": "△"},
                "conclusion": "軸2頭を中心に購入。3番は紐。",
                "buy_line": ["1", "2"], "all_runners_included": True,
            },
        }
        finalized = apply_decision(prediction, decision)
        race = finalized["races"][0]
        self.assertEqual(race["assistant_judgment_status"], "complete")
        self.assertEqual([x["horse_number"] for x in race["purchase_order"]], ["1", "2", "3"])
        self.assertEqual(race["buy_line"], ["テストホースA", "テストホースB"])
        self.assertFalse(race["stage1"]["recalculated"])
        self.assertFalse(race["evidence_complete"])
        report = new_oakes_ai.render_markdown(race)
        self.assertIn("ChatGPT_free_judgment", str(race["stage10"]["decision_source"]))
        self.assertIn("単勝オッズ：全頭の単勝オッズ取得済み", report)
        self.assertIn("## 10 最終印（実際の購入順）", report)
        self.assertIn("## 11 結論", report)
        self.assertIn("## 12 買いライン", report)
        self.assertIn("GitHub機械処理・引継ぎ：30.000秒", report)
        self.assertIn("JRA取得開始〜ChatGPT最終判断：110.000秒（120秒以内）", report)
        self.assertIn("テストホースC", report)

    def test_github_finalization_workflow_is_free_and_uploads_final_outputs(self):
        workflow = (Path(__file__).resolve().parents[1]
                    / ".github" / "workflows" / "new-oakes-finalize.yml").read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("  push:", workflow)
        self.assertIn("systemize/new-oakes-12-stage-output", workflow)
        self.assertIn('"data/chatgpt_decision.json"', workflow)
        self.assertIn("github.event.inputs.decision_path", workflow)
        self.assertIn('default: "jra_classic_prediction_final.json"', workflow)
        self.assertIn("python scripts/new_oakes_ai_apply_decision.py", workflow)
        self.assertIn("--report /tmp/new-oakes-final/new_oakes_ai_report_final.md", workflow)
        self.assertIn("actions/upload-artifact@v4", workflow)
        self.assertIn("permissions:", workflow)
        self.assertIn("  contents: read", workflow)
        self.assertIn("  actions: read", workflow)
        self.assertNotIn("secrets.", workflow)
        self.assertNotIn("openai", workflow.lower())

    def test_120_second_metric_does_not_claim_chatgpt_final_judgment(self):
        workflow = (Path(__file__).resolve().parents[1]
                    / ".github" / "workflows" / "jra-manual-ranking.yml").read_text(encoding="utf-8")
        self.assertIn('"machine_handoff_within_120_seconds"', workflow)
        self.assertIn('packet_timing = packet.get("pipeline_timing") or {}', workflow)
        self.assertIn('"machine_elapsed_seconds": machine_elapsed', workflow)
        self.assertIn('"full_process_within_120_seconds": None', workflow)
        self.assertIn('"full_process_timing_status": "not_measured_chatgpt_judgment_excluded"', workflow)
        self.assertNotIn('"within_120_seconds": bool(packet_created', workflow)


if __name__ == "__main__":
    unittest.main()
