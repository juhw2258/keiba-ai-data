import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jra_track_condition_collector as track


class TrackConditionCollectorTests(unittest.TestCase):
    def test_discovers_active_venue_pages(self):
        html = """
        <a href="/keiba/baba/index.html">中山競馬場</a>
        <a href="/keiba/baba/index2.html">阪神競馬場</a>
        """
        found = track.discover_venues(html.encode("utf-8"))
        self.assertEqual(found["中山"], "https://www.jra.go.jp/keiba/baba/index.html")
        self.assertEqual(found["阪神"], "https://www.jra.go.jp/keiba/baba/index2.html")

    def test_extracts_course_moisture_and_turf_condition(self):
        html = """
        <div id="condition">
          <h2>第5回中山競馬第6日（2026年12月20日（日曜））</h2>
          <div id="baba" data-current-course="A"></div>
          <div id="cushion_num"><strong>9.7</strong></div>
          <select id="cushion_list"><option selected>12月20日（日曜）7時00分</option></select>
          <select id="moist_list"><option selected>12月20日（日曜）6時00分</option></select>
          <table><tr id="turf_line"><th>芝</th><td class="gm">11.1%</td><td class="c4">13.2%</td></tr>
                 <tr id="dirt_line"><th>ダート</th><td class="gm">9.2%</td><td class="c4">9.5%</td></tr></table>
        </div>
        <div class="course"><div class="content"><p>Aコース</p></div></div>
        <div class="turf_condition"><div class="content"><p>内柵沿いに傷みがあります。</p></div></div>
        """
        row = track.parse_venue_page(html, "https://www.jra.go.jp/keiba/baba/index.html", "中山")
        self.assertEqual(row["meeting_date"], "2026-12-20")
        self.assertEqual(row["course_usage_code"], "A")
        self.assertEqual(row["cushion_value"], 9.7)
        self.assertEqual(row["moisture"]["turf"]["goal"], 11.1)
        self.assertIn("傷み", row["turf_condition"])


if __name__ == "__main__":
    unittest.main()
