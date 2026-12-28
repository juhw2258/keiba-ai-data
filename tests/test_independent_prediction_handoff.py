import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import independent_prediction_handoff as handoff


class IndependentPredictionHandoffTests(unittest.TestCase):
    def fixture(self):
        ranking = {
            "schema_version": "0.5.0",
            "status": "COMPLETE",
            "races": [{
                "date": "20261227", "venue": "中山", "race_number": 9,
                "race_title": "2歳未勝利",
                "conditions": {"surface": "芝", "distance_m": 1600},
                "runner_count": 1,
                "ranking": [{
                    "horse_number": 1, "horse_name": "テスト馬",
                    "rank": 1, "provisional_score": 82.5,
                    "past_runs": [{
                        "race_url": "https://jra.test/race1",
                        "race_summary": "2歳新馬",
                        "score": 82.5,
                        "evidence": {"finish": 2, "gap_lengths": 0.1},
                    }],
                    "opponent_level_average": 99.0,
                    "opponent_level_peak": 100.0,
                }],
            }],
        }
        references = {"reference_races": [{
            "race_url": "https://jra.test/race1",
            "race_summary": "2歳新馬",
            "strength_score": 100.0,
            "race_strength_score": 100.0,
            "top3_career_evidence": [{"finish": 1, "next_start": "1着"}],
            "top5_followup": [
                {"finish": str(pos), "horse_name": f"相手{pos}",
                 "career_tracking_status": "found",
                 "next_starts": [{"race_summary": "2歳未勝利", "result_summary": "1着"}]}
                for pos in range(1, 6)
            ],
            "relevant_4_5_followup": [
                {"finish": "6", "horse_name": "補助馬",
                 "next_starts": [{"race_summary": "2歳未勝利", "result_summary": "2着"}]}
            ],
            "field": [
                {"horse_name": "相手A", "finish": "1", "result_detail": "1:35.0"},
                {"horse_name": "テスト馬", "finish": "2", "result_detail": "1:35.1"},
            ],
            "race_metrics": {"lap_data_verified": True, "pace_shape": "前傾"},
        }]}
        return ranking, references

    def test_packet_preserves_stage1_score_and_strips_old_numeric_rank_fields(self):
        ranking, references = self.fixture()
        packet = handoff.build_packet(ranking, references)
        horse = packet["races"][0]["stage1_provisional_ability_ranking"][0]
        self.assertEqual(horse["rank"], 1)
        self.assertEqual(horse["provisional_score"], 82.5)
        self.assertNotIn("opponent_level_average", horse)
        self.assertNotIn("opponent_level_peak", horse)
        self.assertFalse(packet["legacy_numeric_opponent_ranking_used"])
        self.assertFalse(packet["legacy_probability_calibration_used"])
        self.assertEqual(packet["schema_version"], "1.2.0")

    def test_stage2_is_qualitative_only_and_uses_raw_reference_field(self):
        ranking, references = self.fixture()
        packet = handoff.build_packet(ranking, references)
        stage2 = packet["races"][0]["stage2_qualitative_opponent_levels"]
        assessment = stage2["horses"][0]["past_races"][0]["qualitative_opponent_assessment"]
        self.assertFalse(stage2["numeric_scores_or_ranks"])
        self.assertIsNone(assessment["level"])
        self.assertEqual(assessment["status"], "定性判定待ち")
        self.assertEqual(assessment["field_runner_count"], 2)
        self.assertNotIn("strength_score", assessment["evidence"])
        self.assertNotIn("top3_career_evidence", assessment["evidence"])
        self.assertEqual(
            [row["finish"] for row in assessment["evidence"]["top5_followup"]],
            ["1", "2", "3", "4", "5"],
        )
        self.assertEqual(
            assessment["evidence"]["top5_followup"][4]["next_starts"][0]["result_summary"],
            "1着",
        )
        self.assertEqual(
            assessment["evidence"]["relevant_4_5_followup"][0]["finish"],
            "6",
        )

    def test_completed_stage2_top_five_analysis_is_embedded_in_final_packet(self):
        ranking, references = self.fixture()
        opponent_levels = {
            "races": [{
                "target_race": {
                    "date": "20261227", "venue": "中山", "race_number": 9,
                },
                "horses": [{
                    "horse_number": 1, "horse_name": "テスト馬",
                    "past_races": [{
                        "past_run": "前走",
                        "race_url": "https://jra.test/race1",
                        "opponent_level": {
                            "level": "高い",
                            "evidence_status": "assessed",
                            "reason": "上位5頭の次走実績を反映した判定。",
                            "evidence": {"opponent_elite_achievements": 1},
                            "top_five_followup": [
                                {
                                    "finish": pos,
                                    "horse_name": f"相手{pos}",
                                    "next_start_race_name": f"次走競走{pos}",
                                    "next_start_race_name_status": "verified",
                                    "next_start_finish": pos + 1,
                                    "next_start_finish_label": f"{pos + 1}着",
                                    "followup_status": "verified",
                                }
                                for pos in range(1, 6)
                            ],
                            "followup_analysis": "相手1〜5の次走実績を照合。",
                        },
                    }],
                }],
            }],
        }
        packet = handoff.build_packet(
            ranking, references, opponent_levels=opponent_levels
        )
        assessment = packet["races"][0]["stage2_qualitative_opponent_levels"]["horses"][0]["past_races"][0]["qualitative_opponent_assessment"]
        self.assertEqual(assessment["level"], "高い")
        self.assertEqual(assessment["status"], "assessed")
        self.assertEqual(len(assessment["top_five_followup"]), 5)
        self.assertEqual(
            assessment["top_five_followup"][0]["next_start_race_name"],
            "次走競走1",
        )
        self.assertEqual(assessment["top_five_followup"][0]["next_start_finish"], 2)
        self.assertEqual(assessment["top_five_followup"][0]["next_start_finish_label"], "2着")
        self.assertIn("相手1〜5", assessment["followup_analysis"])
        self.assertIsNotNone(
            packet["races"][0]["stage2_qualitative_opponent_levels"]["horses"][0]["past_races"][0]["reference_race_evidence"]
        )

    def test_stage3_and_stage4_keep_the_three_pillars_separate(self):
        ranking, references = self.fixture()
        packet = handoff.build_packet(ranking, references)
        race = packet["races"][0]
        self.assertEqual(race["stage3_individual_past_four_run_analysis"]["horses"][0]["past_runs"][0]["score"], 82.5)
        self.assertEqual(
            race["stage4_three_pillar_crosscheck"]["pillars"],
            [
                "stage1_provisional_ability_ranking",
                "stage2_qualitative_opponent_levels",
                "stage3_individual_past_four_run_analysis",
            ],
        )

    def test_packet_generator_has_no_legacy_prediction_imports(self):
        source = (ROOT / "scripts" / "independent_prediction_handoff.py").read_text(encoding="utf-8")
        self.assertNotIn("new_oakes_ai", source)
        self.assertNotIn("jra_opponent_scoring", source)
        self.assertNotIn("jra_probability_calibration", source)


if __name__ == "__main__":
    unittest.main()
