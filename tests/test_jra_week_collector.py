import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from bs4 import BeautifulSoup
from jra_week_collector import cname_from_tag, race_number_from_cname


class JRAWeekCollectorTests(unittest.TestCase):
    def test_javascript_race_links_are_extracted(self):
        html = """<a href="javascript:doAction('/JRADB/accessD.html','sw01dde1006202605060720261220/1A')"></a>"""
        tag = BeautifulSoup(html, "html.parser").a
        self.assertEqual(
            cname_from_tag(tag),
            "sw01dde1006202605060720261220/1A",
        )

    def test_race_number_is_read_from_official_cname(self):
        self.assertEqual(
            race_number_from_cname("sw01dde1006202605060720261220/1A"),
            7,
        )
        self.assertEqual(
            race_number_from_cname("sw01dde1009202605061220261220/C1"),
            12,
        )
        self.assertEqual(race_number_from_cname("sw01dde1006202605060120261220/DC"), 1)
        self.assertIsNone(race_number_from_cname("sw01drl10062026050620261220/4B"))


if __name__ == "__main__":
    unittest.main()
