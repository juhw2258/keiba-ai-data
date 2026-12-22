import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_netkeiba_workout_collector as collector
import jra_workout_scoring as scoring


def desktop_row(number, name, total, last2, last1, rating="B", course="栗坂", going="稍"):
    if course.endswith("坂"):
        times = ["-", f"{total:.1f}(13.8)", f"{total-13.8:.1f}(13.2)",
                 f"{last2:.1f}(12.8)", f"{last1:.1f}({last1:.1f})"]
    else:
        times = [f"{total:.1f}(16.3)", f"{total-16.3:.1f}(15.6)",
                 f"{total-32.0:.1f}(14.9)", f"{total-46.9:.1f}({last2:.1f})",
                 f"{last1:.1f}({last1:.1f})"]
    lis = "".join(f"<li>{x}<span class='RapTime'></span></li>" for x in times)
    return f"""
    <tr class="OikiriDataHead{number} HorseList">
      <td class="Waku1"><span>1</span></td><td class="Umaban">{number}</td>
      <td class="Horse_Info"><div class="Horse_Name"><a>{name}</a></div></td>
      <td class="Training_Day">2026/12/16(水)</td><td>{course}</td><td>{going}</td><td>助手</td>
      <td class="TrainingTimeData"><ul class="TrainingTimeDataList">{lis}</ul>
        <div class="Comment_Cell"><p>内<a>併せ馬A</a>一杯と併せ０秒１先着</p></div>
      </td>
      <td>1</td><td class="TrainingLoad">一杯</td><td class="Training_Critic">意欲十分</td>
      <td class="Rank_{rating}">{rating}</td>
    </tr>
    """


class NetkeibaWorkoutCollectorTests(unittest.TestCase):
    def test_race_id_is_derived_from_official_jra_cname(self):
        cname = "sw01dde1006202605060120261220/DC"
        self.assertEqual(collector.race_id_from_cname(cname, "中山"), "202606050601")
        self.assertIsNone(collector.race_id_from_cname(cname, "中京"))

    def test_utf8_workout_rows_extract_times_partner_and_provider_rating(self):
        html = """<!doctype html><html><head><meta charset="utf-8"></head><body>
        <table class="race_table_01 OikiriTable OikiriType2 Stable_Time">
        <tbody>""" + desktop_row(1, "テストホース", 54.1, 27.1, 14.3, "B", "栗坂") + """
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

    def test_wood_course_uses_six_furlong_total_and_three_to_one_split(self):
        html = """<table class="OikiriTable Stable_Time"><tbody>""" + desktop_row(
            1, "ウッド馬", 83.8, 25.7, 11.3, "A", "美Ｗ", "良"
        ) + """</tbody></table>"""
        rows = collector.parse_workout_page(html.encode("utf-8"), {"date": "20261220"}, "https://example.test")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["total_distance_f"], 6)
        self.assertEqual(rows[0]["last_2f_seconds"], 25.7)
        self.assertEqual(rows[0]["last_1f_seconds"], 11.3)
        self.assertEqual(rows[0]["course"], "ウッド")

    def test_provider_grade_view_extracts_full_field_ordinals(self):
        html = """<table class="OikiriTable Stable_Time"><tbody>
        <tr class="OikiriDataHead1 HorseList"><td class="Umaban">1</td>
          <td class="Horse_Info"><div class="Horse_Name"><a>評価A馬</a></div></td>
          <td class="Training_Critic">気配上々</td><td class="Rank_気配上々">A</td></tr>
        <tr class="OikiriDataHead2 HorseList"><td class="Umaban">2</td>
          <td class="Horse_Info"><div class="Horse_Name"><a>評価B馬</a></div></td>
          <td class="Training_Critic">順調</td><td class="Rank_順調">B</td></tr>
        </tbody></table>"""
        race = {"date": "20261220", "venue": "中山", "race_number": 1}
        rows = collector.parse_provider_grade_page(html.encode("utf-8"), race, "https://example.test")
        self.assertEqual(len(rows), 2)
        self.assertEqual([x["provider_rating"] for x in rows], ["A", "B"])
        self.assertEqual(rows[0]["date"], "2026-12-20")
        self.assertEqual(rows[1]["horse_number"], "2")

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
