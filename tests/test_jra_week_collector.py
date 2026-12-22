import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from bs4 import BeautifulSoup
from jra_week_collector import (cname_from_tag, race_number_from_cname, meeting_from_cname, race_meta_from_cname, race_seed_meetings_from_schedule)


class JRAWeekCollectorTests(unittest.TestCase):
    def test_javascript_race_links_are_extracted(self):
        html = """<a href="javascript:doAction('/JRADB/accessD.html','sw01dde0106202605060720261220/AE')"></a>"""
        tag = BeautifulSoup(html, "html.parser").a
        self.assertEqual(
            cname_from_tag(tag),
            "sw01dde0106202605060720261220/AE",
        )

    def test_official_schedule_json_yields_one_real_seed_per_venue(self):
        schedule = {"kaisai_info": [
            {"sort": "A", "race": [
                {"para_sp": "sw01dde1006202605080120261227/AA", "race_no": "3"},
                {"para_sp": "sw01dde1006202605080120261227/BB", "race_no": "1"},
                {"para_sp": "sw01dde1009202605080120261227/CC", "race_no": "1"},
            ]},
            {"sort": "D", "race": [
                {"para_sp": "sw01dde1006202605080120261227/BB", "race_no": "1"},
            ]},
        ]}
        seeds = race_seed_meetings_from_schedule(schedule, target_date="20261227")
        self.assertEqual(len(seeds), 2)
        self.assertIn("sw01dde1006202605080120261227/BB", seeds)
        self.assertEqual(seeds["sw01dde1006202605080120261227/BB"]["label"], "中山")
        self.assertIn("sw01dde1009202605080120261227/CC", seeds)
        self.assertEqual(
            len(race_seed_meetings_from_schedule(schedule, venue_filter="中山")), 1
        )

    def test_race_meta_decodes_only_real_race_cnames(self):
        meta = race_meta_from_cname("sw01dde1006202605080120261227/BB")
        self.assertEqual(meta["date"], "20261227")
        self.assertEqual(meta["venue"], "中山")
        self.assertEqual(meta["race_number"], 1)
        self.assertIsNone(race_meta_from_cname("sw01drl10062026050820261227/4B"))

    def test_official_meeting_menu_cname_is_decoded(self):
        meeting = meeting_from_cname("sw01drl10062026050820261227/4B")
        self.assertEqual(meeting, {
            "label": "中山", "date": "20261227", "track_code": "06",
            "meeting_no": 5, "day_no": 8,
        })
        self.assertIsNone(meeting_from_cname("sw01drl10062026050820261227/4B".replace("drl", "dde")))

    def test_race_number_is_read_from_official_cname(self):
        self.assertEqual(
            race_number_from_cname("sw01dde1006202605060720261220/1A"),
            7,
        )
        self.assertEqual(
            race_number_from_cname("sw01dde0106202605061220261220/77"),
            12,
        )
        self.assertEqual(race_number_from_cname("sw01dde1006202605060120261220/4F"), 1)
        self.assertIsNone(race_number_from_cname("sw01drl10062026050620261220/4B"))


if __name__ == "__main__":
    unittest.main()
