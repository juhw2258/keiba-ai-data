import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_netkeiba_workout_collector as collector
import jra_workout_scoring as scoring


class NetkeibaWorkoutCollectorTests(unittest.TestCase):
    def test_race_id_is_derived_from_official_jra_cname(self):
        cname = "sw01dde1006202605060120261220/DC"
        self.assertEqual(collector.race_id_from_cname(cname, "中山"), "202606050601")
        self.assertIsNone(collector.race_id_from_cname(cname, "中京"))

    def test_utf8_workout_rows_extract_times_partner_and_provider_rating(self):
        html = """<!doctype html><html><head><meta charset="utf-8"></head><body>
        <table class="Stable_Time oikiri"><tbody>
        <tr id="tr_5" class="HorseList"><td class="Horse_Info"><span class="bamei">テストホース</span></td></tr>
        <tr><td class="Training_Place"><span class="Training_Day">26/12/16(水) 栗坂 稍 助手</span><span class="Training_Critic">意欲十分<span class="Rank_B">B</span></span></td></tr>
        <tr class="TrainingTimeData"><td>-</td><td>54.1(13.8)</td><td>40.3(13.2)</td><td>27.1(12.8)</td><td>14.3(14.3)</td><td class="TrainingLoad">一杯②</td></tr>
        <tr><td class="Comment_Cell">内<a>併せ馬A</a>一杯と併せ０秒１先着</td></tr>
        </tbody></table></body></html>"""
        race = {"date": "20261220", "venue": "中京", "race_number": 1}
        rows = collector.parse_workout_page(html.encode("utf-8"), race, "https://example.test")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["horse_name"], "テストホース")
        self.assertEqual(row["date"], "2026-12-16")
        self.assertEqual(row["center"], "栗東")
        self.assertEqual(row["course"], "坂路")
        self.assertEqual(row["total_time_seconds"], 54.1)
        self.assertEqual(row["last_1f_seconds"], 14.3)
        self.assertEqual(row["last_2f_seconds"], 27.1)
        self.assertEqual(row["provider_rating"], "B")
        self.assertEqual(row["partner_name"], "併せ馬A")
        self.assertEqual(row["partner_result"], "先着")
        self.assertEqual(row["partner_time_difference_seconds"], 0.1)

    def test_utf8_workout_rows_without_partner_comment_are_flushed(self):
        html = """<table class="Stable_Time oikiri"><tbody>
        <tr class="HorseList"><td class="Horse_Info"><span class="bamei">別の馬</span></td></tr>
        <tr><td class="Training_Place"><span class="Training_Day">26/12/16(水) 美Ｗ 良 助手</span></td></tr>
        <tr class="TrainingTimeData"><td>83.8(16.3)</td><td>67.5(15.6)</td><td>51.9(14.9)</td><td>37.0(25.7)</td><td>11.3(11.3)</td><td>一杯⑧</td></tr>
        </tbody></table>"""
        rows = collector.parse_workout_page(html.encode("utf-8"), {"date": "20261220"}, "https://example.test")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["total_distance_f"], 6)
        self.assertEqual(rows[0]["last_2f_seconds"], 25.7)
        self.assertEqual(rows[0]["last_1f_seconds"], 11.3)

    def test_public_workout_percentiles_use_only_same_cohort(self):
        cohort = []
        for i, total in enumerate([52.0, 53.0, 54.0, 55.0, 56.0]):
            cohort.append({
                "date": "2026-12-16", "training_type": "final", "center": "栗東",
                "course": "坂路", "direction": None, "going": "稍", "total_distance_f": 4,
                "total_time_seconds": total, "last_1f_seconds": 13.0 + i,
                "last_2f_seconds": 26.0 + i,
            })
        data = {
            "format": "netkeiba_public", "target_date": "2026-12-20",
            "cohort_records": cohort,
            "horses": {"テストホース": {"workouts": [cohort[0]]}},
        }
        result = scoring.build(data, "2026-12-20")["horses"]["テストホース"]
        self.assertEqual(result["score"], 100.0)
        self.assertEqual(result["verified_sessions"], 1)
        self.assertEqual(result["status"], "partial_evidence")

    def test_partner_finish_is_not_scored_without_partner_level(self):
        self.assertIsNone(scoring.partner_score({"partner_result": "先着"}))


if __name__ == "__main__":
    unittest.main()
