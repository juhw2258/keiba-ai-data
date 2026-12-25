import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_qualitative_opponent_levels as levels


class IndependentQualitativeOpponentLevelsTests(unittest.TestCase):
    def make_verified_win(self):
        return {
            "race_summary": "2026年12月5日 阪神 2歳 1勝クラス",
            "result_summary": "1着 1:09.6",
            "official_result_verified": True,
            "official_result_status": "verified",
        }

    def test_jra_source_transport_keeps_multi_race_fields_separate(self):
        source = {
            "race": {
                "races": [
                    {"date": "20261226", "venue": "阪神", "race_number": 1, "race_title": "1R 2歳未勝利"},
                    {"date": "20261226", "venue": "中山", "race_number": 1, "race_title": "1R 2歳未勝利"},
                ],
                "runners": [
                    {"race_date": "20261226", "venue": "阪神", "race_number": 1,
                     "horse_number": 1, "horse_name": "阪神馬",
                     "recent_history": [{"race_summary": "前走", "race_result_url": "https://jra.jp/race/hanshin"}]},
                    {"race_date": "20261226", "venue": "中山", "race_number": 1,
                     "horse_number": 1, "horse_name": "中山馬",
                     "recent_history": [{"race_summary": "前走", "race_result_url": "https://jra.jp/race/nakayama"}]},
                ],
            }
        }
        result = levels.ranking_transport_from_jra_source(source)
        self.assertEqual(len(result["races"]), 2)
        by_venue = {race["venue"]: race for race in result["races"]}
        self.assertEqual([h["horse_name"] for h in by_venue["阪神"]["ranking"]], ["阪神馬"])
        self.assertEqual([h["horse_name"] for h in by_venue["中山"]["ranking"]], ["中山馬"])

    def test_race_grade_alone_is_not_opponent_evidence(self):
        field = [
            {"horse_name": "A", "finish": "1", "result_detail": "1:10.0"},
            {"horse_name": "B", "finish": "2", "result_detail": "1:10.1"},
            {"horse_name": "C", "finish": "3", "result_detail": "1:10.2"},
        ]
        result = levels.assess(
            {"race_summary": "G1", "field": field}, "A"
        )
        self.assertEqual(result["level"], "評価材料不足")

    def test_verified_top3_followups_are_merged_before_rival_assessment(self):
        field = [
            {"horse_name": "A", "finish": "1", "result_detail": "1:10.0"},
            {"horse_name": "B", "finish": "2", "result_detail": "1:10.1"},
            {"horse_name": "C", "finish": "3", "result_detail": "1:10.2"},
            {"horse_name": "D", "finish": "4", "result_detail": "1:10.3"},
        ]
        followup = [
            {"horse_name": name, "finish": str(i), "next_starts": [self.make_verified_win()]}
            for i, name in enumerate(("A", "B", "C"), 1)
        ]
        result = levels.assess({
            "race_summary": "2歳新馬",
            "field": field,
            "top3_followup": followup,
        }, "D")
        self.assertEqual(result["level"], "かなり高い")
        self.assertEqual(result["evidence"]["opponent_strong_achievements"], 3)

    def test_subject_performance_changes_assessment_for_same_field(self):
        field = []
        for i in range(1, 9):
            field.append({
                "horse_name": f"H{i}",
                "finish": str(i),
                "result_detail": f"1:10.{i} ({'大差' if i == 8 else 'クビ'})",
                "next_starts": [self.make_verified_win()],
            })
        reference = {"race_summary": "2歳未勝利", "field": field}
        winner = levels.assess(reference, "H1")
        last = levels.assess(reference, "H8")
        self.assertEqual(winner["level"], "最上位")
        self.assertEqual(last["level"], "標準")
        self.assertNotEqual(winner["level"], last["level"])

    def test_poor_subject_finish_alone_cannot_create_very_low(self):
        field = [
            {"horse_name": f"W{i}", "finish": str(i), "result_detail": "1:10.0"}
            for i in range(1, 9)
        ]
        # Only one rival has a verified career result; evidence is too sparse
        # to label the whole field "very low", even for the last-place horse.
        field[0]["next_starts"] = [self.make_verified_win()]
        result = levels.assess({"race_summary": "2歳未勝利", "field": field}, "W8")
        self.assertNotEqual(result["level"], "とても低い")

    def test_close_top_three_margin_is_reflected(self):
        subject = {"horse_name": "A", "finish": "3", "result_detail": "1:10.2 (0.1)"}
        self.assertEqual(levels.own_performance_adjustment(subject), 1)
        subject["result_detail"] = "1:10.2 (0.8)"
        self.assertEqual(levels.own_performance_adjustment(subject), 0)

    def test_full_width_name_matches_normalized_official_name(self):
        field = [
            {"horse_name": "ＡＢＣ ホース", "finish": "1", "next_starts": [self.make_verified_win()]},
            {"horse_name": "ＢＢＢ号", "finish": "2", "next_starts": [self.make_verified_win()]},
            {"horse_name": "ＣＣＣ号", "finish": "3", "next_starts": [self.make_verified_win()]},
        ]
        result = levels.assess({"race_summary": "2歳未勝利", "field": field}, "ABC ホース")
        self.assertEqual(result["evidence_status"], "assessed")


if __name__ == "__main__":
    unittest.main()
