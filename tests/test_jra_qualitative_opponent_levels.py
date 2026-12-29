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

    def test_all_five_next_start_names_and_finishes_are_exposed_in_analysis(self):
        field = [
            {"finish": str(pos), "horse_name": f"Rival{pos}", "result_detail": f"1:35.{pos}"}
            for pos in range(1, 6)
        ] + [{"finish": "6", "horse_name": "Target", "result_detail": "1:36.0"}]
        top5 = [
            {
                "finish": str(pos),
                "horse_name": f"Rival{pos}",
                "career_tracking_status": "found",
                "next_starts": ([{
                    "date": "2026-10-30",
                    "race_summary": "2026年10月30日 東京 1勝クラス",
                    "official_race_name": "東京10月30日特別",
                    "result_summary": "8着",
                    "jra_profile_history_verified": True,
                }, {
                    "date": f"2026-11-0{pos}",
                    "race_summary": f"2026年11月{pos}日 東京 {pos}勝クラス",
                    "official_race_name": f"東京第{pos}競走",
                    "result_summary": f"{pos}着",
                    "jra_profile_history_verified": True,
                }] if pos == 1 else [{
                    "date": f"2026-11-0{pos}",
                    "race_summary": f"2026年11月{pos}日 東京 {pos}勝クラス",
                    "official_race_name": f"東京第{pos}競走",
                    "result_summary": f"{pos}着",
                    "jra_profile_history_verified": True,
                }]),
            }
            for pos in range(5, 0, -1)
        ]
        result = levels.assess({
            "race_summary": "2026年10月18日 京都 2歳未勝利",
            "field": field,
            "top5_followup": top5,
        }, "Target")
        details = result["top_five_followup"]
        self.assertEqual([row["finish"] for row in details], [1, 2, 3, 4, 5])
        for position, row in enumerate(details, 1):
            self.assertEqual(row["horse_name"], f"Rival{position}")
            if position == 1:
                self.assertEqual(row["next_start_race_name"], "東京10月30日特別")
                self.assertEqual(row["next_start_finish"], 8)
            else:
                self.assertEqual(row["next_start_race_name"], f"東京第{position}競走")
                self.assertEqual(row["next_start_finish"], position)
            self.assertEqual(row["followup_status"], "verified")
        self.assertIn("Rival1", result["followup_analysis"])
        self.assertIn("Rival5", result["reason"])

    def test_official_field_is_authoritative_when_tracker_top_five_is_incomplete_or_mismatched(self):
        reference = {
            "field": [
                {"finish": str(pos), "horse_name": f"Official{pos}"}
                for pos in range(1, 6)
            ] + [{"finish": "6", "horse_name": "Target"}],
            "top5_followup": [
                {
                    "finish": "1", "horse_name": "WrongHorse",
                    "career_tracking_status": "found",
                    "next_starts": [{
                        "race_summary": "2026年11月1日 G1",
                        "result_summary": "1着",
                        "jra_profile_history_verified": True,
                    }],
                },
                {
                    "finish": "2", "horse_name": "Official2",
                    "career_tracking_status": "no_later_start_in_profile_history",
                    "next_starts": [],
                },
            ],
        }
        rows = levels.top_five_followup_summary(reference)
        self.assertEqual(
            [(row["finish"], row["horse_name"]) for row in rows],
            [(1, "Official1"), (2, "Official2"), (3, "Official3"),
             (4, "Official4"), (5, "Official5")],
        )
        self.assertEqual(rows[0]["followup_status"], "top_five_followup_record_missing")
        self.assertEqual(rows[1]["followup_status"], "no_later_start_in_profile_history")
        self.assertTrue(all(row["followup_status"] != "verified" for row in rows))

    def test_mismatched_tracker_horse_cannot_influence_opponent_level(self):
        reference = {
            "field": [
                {"finish": str(pos), "horse_name": f"Official{pos}"}
                for pos in range(1, 6)
            ] + [{"finish": "6", "horse_name": "Target"}],
            "top5_followup": [{
                "finish": "1", "horse_name": "UnrelatedG1Winner",
                "career_tracking_status": "found",
                "next_starts": [{
                    "race_summary": "2026年11月1日 東京 G1",
                    "result_summary": "1着",
                    "jra_profile_history_verified": True,
                }],
            }],
        }
        result = levels.assess(reference, "Target")
        self.assertEqual(result["level"], "評価材料不足")
        self.assertEqual(result["evidence_status"], "insufficient_top_five_followup")
        self.assertEqual(result["top_five_followup"][0]["horse_name"], "Official1")
        self.assertEqual(
            result["top_five_followup"][0]["followup_status"],
            "top_five_followup_record_missing",
        )

    def test_dead_heat_positions_preserve_every_finisher_through_fifth(self):
        reference = {"top5_followup": [
            {"finish": "5", "horse_name": "Fifth"},
            {"finish": "2", "horse_name": "SecondB"},
            {"finish": "1", "horse_name": "Winner"},
            {"finish": "2", "horse_name": "SecondA"},
            {"finish": "4", "horse_name": "Fourth"},
        ]}
        rows = levels.top_five_followup_summary(reference)
        self.assertEqual([row["finish"] for row in rows], [1, 2, 2, 4, 5])
        self.assertEqual(
            [row["horse_name"] for row in rows],
            ["Winner", "SecondB", "SecondA", "Fourth", "Fifth"],
        )

    def test_missing_reference_race_explicitly_reports_unavailable_top_five(self):
        result = levels.assess(None, "Target")
        self.assertEqual(result["evidence_status"], "missing")
        self.assertEqual(result["top_five_followup"], [])
        self.assertIn("判定できない", result["followup_analysis"])

    def test_verified_top_five_next_start_changes_opponent_level_assessment(self):
        field = [
            {"finish": "1", "horse_name": "Rival1"},
            {"finish": "2", "horse_name": "Rival2"},
            {"finish": "3", "horse_name": "Rival3"},
            {"finish": "4", "horse_name": "Rival4"},
            {"finish": "5", "horse_name": "Rival5"},
            {"finish": "6", "horse_name": "Target"},
        ]
        reference_without_followup = {"field": field}
        reference_with_followup = {
            "field": field,
            "top5_followup": [
                {
                    "finish": "1", "horse_name": "Rival1",
                    "career_tracking_status": "found",
                    "next_starts": [{
                        "date": "2026-11-01",
                        "race_summary": "2026年11月1日 東京 G1",
                        "official_race_name": "東京G1競走",
                        "result_summary": "3着",
                        "jra_profile_history_verified": True,
                    }],
                },
                *[
                    {
                        "finish": str(pos), "horse_name": f"Rival{pos}",
                        "career_tracking_status": "no_later_start_in_profile_history",
                        "next_starts": [],
                    }
                    for pos in range(2, 6)
                ],
            ],
        }
        without = levels.assess(reference_without_followup, "Target")
        with_followup = levels.assess(reference_with_followup, "Target")
        self.assertEqual(without["level"], "評価材料不足")
        self.assertEqual(with_followup["level"], "高い")
        self.assertEqual(
            with_followup["evidence"]["opponent_elite_achievements"], 1
        )
        self.assertIn("Rival1", with_followup["reason"])
        self.assertIn("G1", with_followup["reason"])

    def test_cancelled_race_is_reported_as_non_start_not_as_next_actual_start(self):
        reference = {"top5_followup": [{
            "finish": "1", "horse_name": "RunnerA",
            "career_tracking_status": "no_later_start_in_profile_history",
            "next_starts": [],
            "non_start_next_start_records": [{
                "date": "2026-11-01",
                "race_summary": "2026年11月1日 東京 天候 曇 芝 良 第12回 秋季特別 3歳以上 オープン",
                "result_summary": "取消",
                "jra_profile_history_verified": True,
            }],
        }]}
        row = levels.top_five_followup_summary(reference)[0]
        self.assertIsNone(row["next_start_race_name"])
        self.assertEqual(row["followup_status"], "no_later_start_in_profile_history")
        self.assertEqual(
            row["non_start_next_start_records"][0]["race_name"], "第12回 秋季特別"
        )
        reason = levels.top_five_followup_reason([row])
        self.assertIn("対象日まで実際の出走なし", reason)
        self.assertIn("第12回 秋季特別 取消", reason)

    def test_non_finisher_next_start_outcomes_are_preserved_without_fake_placing(self):
        reference = {"top5_followup": [
            {
                "finish": "1", "horse_name": "RunnerA",
                "career_tracking_status": "found",
                "next_starts": [{
                    "date": "2026-11-01",
                    "race_summary": "2026年11月1日 東京",
                    "official_race_name": "白富士ステークス",
                    "result_summary": "中止",
                    "jra_profile_history_verified": True,
                }],
            },
            {
                "finish": "2", "horse_name": "RunnerB",
                "career_tracking_status": "found",
                "next_starts": [{
                    "date": "2026-11-02",
                    "race_summary": "2026年11月2日 東京",
                    "official_race_name": "秋季特別",
                    "result_summary": "取消",
                    "jra_profile_history_verified": True,
                }],
            },
        ]}
        rows = levels.top_five_followup_summary(reference)
        self.assertIsNone(rows[0]["next_start_finish"])
        self.assertEqual(rows[0]["next_start_finish_label"], "中止")
        self.assertEqual(rows[1]["next_start_finish_label"], "取消")
        reason = levels.top_five_followup_reason(rows)
        self.assertIn("白富士ステークス 中止", reason)
        self.assertIn("秋季特別 取消", reason)

    def test_official_race_names_are_recovered_from_full_jra_profile_summaries(self):
        cases = [
            (
                "2026年10月4日（日曜） 4回東京2日 発走時刻：15時45分 天候 曇 芝 良 第77回 毎日王冠 3歳以上 オープン コース：1,800メートル",
                "第77回 毎日王冠",
            ),
            (
                "2026年12月19日（土曜） 5回阪神5日 発走時刻：14時55分 天候 曇 芝 良 境港特別 3歳以上 2勝クラス コース：2,400メートル",
                "境港特別",
            ),
            (
                "2026年8月16日（日曜） 1回札幌8日 発走時刻：11時00分 天候 晴 芝 良 3歳以上1勝クラス 3歳以上 1勝クラス コース：1,800メートル",
                "3歳以上1勝クラス",
            ),
            (
                "2026年5月31日（日曜） 2回東京12日 発走時刻：15時40分 天候 晴 芝 良 第93回 東京優駿 3歳 オープン コース：2,400メートル",
                "第93回 東京優駿",
            ),
        ]
        for summary, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(
                    levels.official_race_name_from_summary(summary), expected
                )

    def test_profile_date_is_not_misrepresented_as_a_verified_race_name(self):
        reference = {
            "top5_followup": [{
                "finish": "1", "horse_name": "Rival",
                "career_tracking_status": "found",
                "next_starts": [{
                    "date": "2026-11-01",
                    "race_summary": "2026年11月1日 東京",
                    "result_summary": "2着",
                    "jra_profile_history_verified": True,
                }],
            }],
        }
        row = levels.top_five_followup_summary(reference)[0]
        self.assertIsNone(row["next_start_race_name"])
        self.assertEqual(row["next_start_race_name_status"], "unverified")
        self.assertEqual(row["next_start_finish"], 2)
        self.assertIn("次走レース名未確認 2着", levels.top_five_followup_reason([row]))

    def test_no_later_start_and_unverified_followup_are_not_conflated(self):
        reference = {
            "field": [
                {"finish": str(pos), "horse_name": f"Rival{pos}"}
                for pos in range(1, 6)
            ] + [{"finish": "6", "horse_name": "Target"}],
            "top5_followup": [
                {"finish": "1", "horse_name": "Rival1",
                 "career_tracking_status": "no_later_start_in_profile_history",
                 "next_starts": []},
                {"finish": "2", "horse_name": "Rival2",
                 "career_tracking_status": "profile_fetch_failed",
                 "next_starts": []},
            ],
        }
        details = levels.top_five_followup_summary(reference)
        self.assertEqual(details[0]["followup_status"], "no_later_start_in_profile_history")
        self.assertEqual(details[1]["followup_status"], "profile_fetch_failed")
        self.assertEqual(details[0]["next_start_race_name"], None)
        self.assertEqual(details[1]["next_start_finish"], None)

    def test_stage2_build_carries_top_five_followup_into_saved_past_run(self):
        reference_url = "https://jra.jp/result?CNAME=REFERENCE-1"
        ranking = {"races": [{
            "race_title": "2歳未勝利", "ranking": [{
                "horse_number": 6, "horse_name": "Target",
                "past_runs": [{"race_summary": "2026年10月18日 京都 2歳未勝利",
                               "race_url": reference_url}],
            }],
        }]}
        field = [
            {"finish": str(pos), "horse_name": f"Rival{pos}", "result_detail": "1:10.0"}
            for pos in range(1, 6)
        ] + [{"finish": "6", "horse_name": "Target", "result_detail": "1:10.5"}]
        top5 = [{
            "finish": str(pos), "horse_name": f"Rival{pos}",
            "career_tracking_status": "found",
            "next_starts": [{
                "date": f"2026-11-0{pos}",
                "race_summary": f"2026年11月{pos}日 東京 1勝クラス",
                "result_summary": f"{pos}着",
                "jra_profile_history_verified": True,
            }],
        } for pos in range(1, 6)]
        opponent_data = {"reference_races": [{
            "race_url": reference_url,
            "race_summary": "2026年10月18日 京都 2歳未勝利",
            "field": field, "top5_followup": top5,
        }]}
        result = levels.build(ranking, opponent_data)
        assessment = result["races"][0]["horses"][0]["past_races"][0]["opponent_level"]
        self.assertEqual(len(assessment["top_five_followup"]), 5)
        self.assertEqual(assessment["top_five_followup"][0]["horse_name"], "Rival1")
        self.assertEqual(assessment["top_five_followup"][0]["next_start_finish"], 1)
        self.assertIn("次走実績:", assessment["followup_analysis"])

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

    def test_top_five_followup_evidence_stress_matrix_runs_50_cases(self):
        import random
        rng = random.Random(20261228)
        for case in range(50):
            field = [
                {"finish": str(position), "horse_name": f"Rival{case}_{position}"}
                for position in range(1, 6)
            ] + [{"finish": "6", "horse_name": f"Target{case}"}]
            top5 = []
            expected_records = 0
            for position in range(1, 6):
                starts = []
                count = 1 + ((case + position) % 3)
                for index in range(count):
                    tier = rng.choice(["GⅠ", "GⅡ", "GⅢ", "2勝クラス", "1勝クラス", "2歳未勝利"])
                    placing = rng.choice(["1着", "2着", "3着", "4着"])
                    starts.append({
                        "race_summary": f"2026年11月{index + 1}日 東京 {tier}",
                        "result_summary": placing,
                        "jra_profile_history_verified": True,
                    })
                expected_records += count
                top5.append({
                    "finish": str(position),
                    "horse_name": f"Rival{case}_{position}",
                    "next_starts": starts,
                })
            rng.shuffle(top5)
            result = levels.assess({
                "race_summary": "2026年10月18日 京都 2歳未勝利",
                "field": field,
                "top5_followup": top5,
            }, f"Target{case}")
            self.assertEqual(result["evidence_status"], "assessed", f"case={case}")
            self.assertEqual(result["evidence"]["top_five_finishers_with_verified_followup"], 5)
            self.assertEqual(result["evidence"]["top_five_verified_followup_records"], expected_records)
            self.assertEqual(result["evidence"]["opponents_with_verified_career_results"], 5)


if __name__ == "__main__":
    unittest.main()
