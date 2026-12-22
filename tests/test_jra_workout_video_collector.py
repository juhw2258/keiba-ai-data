import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_workout_video_collector as collector


class WorkoutVideoCollectorTests(unittest.TestCase):
    def test_extracts_video_dates_and_section(self):
        html = """
        <div class="race_line" id="pre01">
          <table class="tr_list">
            <caption><h2>12/16 2歳馬調教（美浦）</h2></caption>
            <tbody><tr>
              <td class="name"><span class="horse">テストホース</span></td>
              <td class="age">牡2</td><td class="trainer">美浦・調教師</td>
              <td class="movie"><a title="12/9"></a><a title="12/16"></a></td>
            </tr></tbody>
          </table>
        </div>
        """
        rows = collector.parse_training_page(html.encode("utf-8"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["training_dates"], ["12/9", "12/16"])
        self.assertEqual(rows[0]["section"], "pre01")

    def test_matches_horse_name_and_trainer_to_target(self):
        source = {"requested_date": "20261220", "races": [
            {"date": "20261220", "venue": "中京", "race_number": 1,
             "runners": [{"horse_number": 3, "horse_name": "テストホース", "trainer": "調教師"}]}
        ]}
        records = [{
            "horse_name": "テストホース", "normalized_horse_name": "テストホース",
            "trainer": "美浦・調教師", "training_dates": ["12/16"],
            "video_available": True, "section": "pre01",
            "section_heading": "2歳馬調教", "source_url": collector.TRAINING_URL,
        }]
        result = collector.match_to_target(source, records)
        self.assertEqual(result["matched_video_count"], 1)
        self.assertEqual(result["horses"]["20261220|中京|1|3"]["match_status"], "matched")

    def test_duplicate_sections_merge_dates_for_same_horse_and_trainer(self):
        source = {"races": [{"date": "20261220", "venue": "中山", "race_number": 2, "runners": [
            {"horse_number": 4, "horse_name": "同一馬", "trainer": "調教師"}
        ]}]}
        base = {
            "horse_name": "同一馬", "normalized_horse_name": "同一馬",
            "trainer": "美浦・調教師", "video_available": True,
            "source_url": collector.TRAINING_URL,
        }
        records = [
            dict(base, training_dates=["12/9"], section="tra01", section_heading="重賞"),
            dict(base, training_dates=["12/16"], section="pre01", section_heading="2歳"),
        ]
        result = collector.match_to_target(source, records)
        item = result["horses"]["20261220|中山|2|4"]
        self.assertEqual(item["match_status"], "matched")
        self.assertEqual(item["video_records"][0]["training_dates"], ["12/9", "12/16"])
        self.assertEqual(item["video_records"][0]["sections"], ["pre01", "tra01"])

    def test_unlisted_horse_is_not_scored_as_bad_workout(self):
        result = collector.match_to_target({"races": [{"date": "20261220", "venue": "阪神", "race_number": 3, "runners": [
            {"horse_number": 1, "horse_name": "未掲載馬"}
        ]}]}, [])
        item = result["horses"]["20261220|阪神|3|1"]
        self.assertFalse(item["video_available"])
        self.assertEqual(item["match_status"], "not_listed")


if __name__ == "__main__":
    unittest.main()
