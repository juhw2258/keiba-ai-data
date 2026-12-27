import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_qualitative_opponent_levels as levels


class QualitativeTopFiveEvidenceTests(unittest.TestCase):
    def test_unified_top_five_followups_are_used_for_opponent_assessment(self):
        field = [
            {"finish": str(pos), "horse_name": f"Rival{pos}", "result_detail": f"1:35.{pos}"}
            for pos in range(1, 6)
        ]
        field.append({"finish": "6", "horse_name": "Target", "result_detail": "1:36.0"})
        top5 = [
            {
                "finish": str(pos),
                "horse_name": f"Rival{pos}",
                "next_starts": [{
                    "race_summary": "GⅠ",
                    "result_summary": "1着",
                    "jra_profile_history_verified": True,
                }],
            }
            for pos in range(1, 6)
        ]
        reference = {
            "race_summary": "2026年10月18日 京都 2歳未勝利",
            "field": field,
            "top5_followup": top5,
            # Legacy sections intentionally omitted: new data must stand alone.
        }
        result = levels.assess(reference, "Target")
        self.assertEqual(result["evidence_status"], "assessed")
        self.assertEqual(result["evidence"]["opponent_elite_achievements"], 5)
        self.assertEqual(result["evidence"]["top_five_finishers_with_verified_followup"], 5)
        self.assertEqual(result["evidence"]["top_five_verified_followup_records"], 5)

    def test_jra_profile_history_is_accepted_when_official_result_page_enrichment_is_unneeded(self):
        row = {
            "next_starts": [{
                "race_summary": "2026年11月1日 京都 GⅢ",
                "result_summary": "2着",
                "jra_profile_history_verified": True,
            }]
        }
        self.assertEqual(len(levels.verified_results(row)), 1)

    def test_unified_top_five_preserves_extra_relevant_midpack_without_duplicates(self):
        reference = {
            "top5_followup": [{"finish": str(pos)} for pos in range(1, 6)],
            "relevant_4_5_followup": [
                {"finish": "4"}, {"finish": "5"}, {"finish": "6"}
            ],
        }
        rows = levels.followup_rows_for_assessment(reference)
        self.assertEqual([row["finish"] for row in rows], ["1", "2", "3", "4", "5", "6"])


    def test_legacy_tracker_artifacts_still_use_top_three_and_relevant_four_five(self):
        reference = {
            "top3_followup": [{"finish": "1"}],
            "relevant_4_5_followup": [{"finish": "4"}, {"finish": "5"}],
        }
        self.assertEqual(
            [row["finish"] for row in levels.followup_rows_for_assessment(reference)],
            ["1", "4", "5"],
        )


if __name__ == "__main__":
    unittest.main()
