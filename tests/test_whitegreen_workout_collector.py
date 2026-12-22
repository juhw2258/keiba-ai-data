import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import whitegreen_workout_collector as whitegreen


class WhiteGreenWorkoutCollectorTests(unittest.TestCase):
    def setUp(self):
        self.race = {"date": "20261220", "venue": "阪神", "race_number": 3}
        self.html = """
        <html><body>
          <header class="hero">
            <h1>阪神3R　2歳未勝利　最終追い切り分析（12月20日）</h1>
            <p class="sub">2026年12月20日（日） ／ 芝1600m ／ 18頭</p>
          </header>
          <p>○×と判定は当時発表したもの。</p>
          <table class="all"><thead><tr><th>馬番</th><th>馬名</th></tr></thead>
            <tbody>
              <tr><td>5</td><td>ナックカナロア</td><td>×</td><td>×</td><td>×</td><td>A</td></tr>
              <tr><td>14</td><td>タワーウマザンマイ</td><td>×</td><td>○</td><td>×</td><td>A</td></tr>
              <tr><td>17</td><td>ダヌラーサナ</td><td>×</td><td>×</td><td>○</td><td>S</td></tr>
            </tbody>
          </table>
          <h2>レース後の振り返り</h2><p>この部分は取得対象にしない。</p>
        </body></html>
        """

    def test_extracts_only_pre_race_table_fields(self):
        rows = whitegreen.parse_page(self.html, self.race, "https://white-green.jp/race/20261220-hanshin-03/")
        self.assertEqual(len(rows), 3)
        by_name = {row["horse_name"]: row for row in rows}
        self.assertEqual(by_name["ナックカナロア"]["provider_rating"], "A")
        self.assertEqual(by_name["タワーウマザンマイ"]["provider_flags"]["one_week_before"], "○")
        self.assertEqual(by_name["ダヌラーサナ"]["provider_rating"], "S")
        self.assertTrue(all(row["source_pre_race_table"] for row in rows))
        self.assertNotIn("レース後", by_name["ナックカナロア"]["provider_comment"])

    def test_rejects_wrong_date_and_pages_without_pre_race_disclosure(self):
        wrong_date = self.html.replace("2026年12月20日", "2026年12月21日")
        self.assertEqual(whitegreen.parse_page(wrong_date, self.race, "https://example.test"), [])
        no_disclosure = self.html.replace("○×と判定は当時発表したもの。", "")
        self.assertEqual(whitegreen.parse_page(no_disclosure, self.race, "https://example.test"), [])

    def test_builds_expected_race_url(self):
        self.assertEqual(
            whitegreen.page_url(self.race),
            "https://white-green.jp/race/20261220-hanshin-03/",
        )


if __name__ == "__main__":
    unittest.main()
