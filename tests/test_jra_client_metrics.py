import sys
import unittest
from unittest.mock import MagicMock
from tempfile import TemporaryDirectory
from pathlib import Path

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from jra_client import JRAClient, parse_corner_order, parse_race_metrics
from jra_opponent_scoring import class_tier


class JRARaceMetricsTests(unittest.TestCase):
    def test_schedule_json_uses_official_accessJ_post(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            response = MagicMock()
            response.json.return_value = {"kaisai_info": []}
            response.raise_for_status.return_value = None
            client.session.post = MagicMock(return_value=response)
            result = client.post_json_cname("accessJ.html", "pw01iwtS3/CD")
            client.session.post.assert_called_once_with(
                "https://sp.jra.jp/JRADB/accessJ.html",
                data={"CNAME": "pw01iwtS3/CD"},
                timeout=(10, 25),
            )
            self.assertEqual(result, {"kaisai_info": []})

    def test_meeting_menu_cname_falls_back_to_official_hosts(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            shell = MagicMock()
            shell.text = "<html><body>JRA shell only</body></html>"
            shell.raise_for_status.return_value = None
            valid = MagicMock()
            valid.text = """<html><body><a href="javascript:doAction('/JRADB/accessD.html','sw01drl01062026050820261227/4B')">中山</a></body></html>"""
            valid.raise_for_status.return_value = None
            client.session.post = MagicMock(side_effect=[shell, shell, valid])
            page = client.post_cname("sw01dli00/80")
            self.assertIn("中山", page.get_text())
            self.assertEqual(client.session.post.call_count, 3)
            self.assertEqual(
                client.session.post.call_args_list[0].args[0],
                "https://www.jra.go.jp/JRADB/accessD.html",
            )
            self.assertEqual(
                client.session.post.call_args_list[2].args[0],
                "https://sp.jra.jp/JRADB/accessD.html",
            )

    def test_race_card_cname_falls_back_from_shell_get_to_official_post(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            shell = MagicMock()
            shell.text = "<html><body>JRA shell only</body></html>"
            shell.raise_for_status.return_value = None
            valid = MagicMock()
            valid.text = """<html><body><a href="https://app.jra.jp/JRADB/accessU.html?CNAME=horse1">馬名</a></body></html>"""
            valid.raise_for_status.return_value = None
            client.session.get = MagicMock(return_value=shell)
            client.session.post = MagicMock(return_value=valid)
            page = client.post_cname("sw01dde0106202605080220261227/C3")
            self.assertIn("馬名", page.get_text())
            client.session.get.assert_called_once_with(
                "https://sp.jra.jp/JRADB/accessD.html?CNAME=sw01dde0106202605080220261227/C3",
                timeout=(10, 25),
            )
            client.session.post.assert_called_once_with(
                "https://sp.jra.jp/JRADB/accessD.html",
                data={"cname": "sw01dde0106202605080220261227/C3"},
                timeout=(10, 25),
            )

    def test_official_result_rows_parse_final_3f_and_corner_metrics(self):
        html = """
        <html><head><title>レース結果</title></head><body>
        <nav>GⅠレース出走馬決定順</nav>
        <h2>2026年11月8日(日曜) 5回東京2日</h2>
        <h3>3R 2歳未勝利</h3>
        <table><tbody>
        <tr><th>着順</th><th>枠</th><th>馬番</th><th>馬名</th></tr>
        <tr><td>1</td><td>8</td><td>14</td><td>
          <a href="https://app.jra.jp/JRADB/accessU.html?CNAME=sj01ude/B9">シェーンリヒト</a>
          1番人気 牡2 / 442kg(0) 津村明秀 2:00.7 / 34.2
        </td></tr>
        <tr><td>2</td><td>6</td><td>10</td><td>
          <a href="https://app.jra.jp/JRADB/accessU.html?CNAME=sj01ude/8C">ポルターガイスト</a>
          5番人気 牡2 / 476kg(-6) 石橋脩 2:00.9 (１) / 33.9
        </td></tr>
        </tbody></table>
        <p>ハロンタイム 12.6 - 11.8 - 12.3 - 12.1 - 12.5 - 12.3 - 12.3 - 11.4 - 11.5 - 11.9</p>
        <p>上り 4F 47.1 - 3F 34.8</p>
        <p>3コーナー 3,5(1,8,11)-(2,14)(6,9)(13,10)4,7,12-15</p>
        <p>4コーナー 3,5,11(1,8)(2,14)(6,9)(13,4,10)(12,7)-15</p>
        </body></html>
        """
        client = JRAClient(delay_seconds=0)
        client.get_soup = lambda _url: BeautifulSoup(html, "html.parser")
        result = client.race_result("https://app.jra.jp/JRADB/accessS.html?CNAME=test")
        self.assertEqual(result["runners"][0]["final_3f"], 34.2)
        self.assertEqual(result["runners"][0]["race_time"], "2:00.7")
        self.assertIn("2歳未勝利", result["race_summary"])
        self.assertNotIn("GⅠレース出走馬決定順", result["race_summary"])
        self.assertEqual(class_tier(result["race_summary"]), "MAIDEN")
        self.assertEqual(result["race_metrics"]["closing_3f"], 34.8)
        self.assertTrue(result["race_metrics"]["lap_data_verified"])
        self.assertEqual(result["runners"][0]["corner_positions"]["3"], 6)
        self.assertEqual(result["runners"][0]["corner_positions"]["4"], 6)

    def test_horse_history_reads_name_from_bamei_section_not_generic_h1(self):
        html = """
        <html><head><title>競走馬情報</title></head><body>
        <h1 id="titleDiv">競走馬情報</h1>
        <div class="bameiSection">
          ブラックルビー<br><span class="oujiBamei">Black Ruby(JPN)</span>
        </div>
        <table><tr><th>年月日</th><th>着順</th></tr>
        <tr><td><a href="/JRADB/accessS.html?CNAME=testresult">2026年10月25日 東京 芝1800m</a></td><td>8着</td></tr></table>
        </body></html>
        """
        client = JRAClient(delay_seconds=0)
        client.get_soup = lambda _url: BeautifulSoup(html, "html.parser")
        result = client.horse_history("https://app.jra.jp/JRADB/accessU.html?CNAME=test")
        self.assertEqual(result["horse_name"], "ブラックルビー")
        self.assertEqual(len(result["history"]), 1)

    def test_class_tier_ignores_global_jra_navigation_grade_labels(self):
        page_text = (
            "レース情報 GⅠレース出走馬決定順 競馬メニュー "
            "2026年12月6日(日曜) 5回中山2日 "
            "2R 2歳未勝利 ダート1800m"
        )
        self.assertEqual(class_tier(page_text), "MAIDEN")

    def test_corner_order_groups_share_the_same_rank(self):
        positions = parse_corner_order("16(6,12)(10,11)(7,14)(4,8,9)(2,13)(3,1)-(5,15)")
        self.assertEqual(positions["16"], 1)
        self.assertEqual(positions["6"], 2)
        self.assertEqual(positions["12"], 2)
        self.assertEqual(positions["10"], 4)
        self.assertEqual(positions["11"], 4)
        self.assertEqual(positions["4"], 8)

    def test_official_laps_and_corner_positions_are_extracted(self):
        text = (
            "ハロンタイム 12.3 - 10.4 - 11.5 - 12.4 - 12.4 - 12.5 "
            "上り 4F 48.8 - 3F 37.3 "
            "3コーナー 16(6,12)(10,11)(7,14)(4,8,9)(2,13)(3,1)-(5,15) "
            "4コーナー 16(6,12)-(10,11)(7,9)-(8,14)(4,2)(3,1,13)5,15 払戻金"
        )
        metrics = parse_race_metrics(text)
        self.assertEqual(metrics["lap_times"], [12.3, 10.4, 11.5, 12.4, 12.4, 12.5])
        self.assertEqual(metrics["closing_3f"], 37.3)
        self.assertEqual(metrics["corner_positions"]["3"]["16"], 1)
        self.assertEqual(metrics["corner_positions"]["3"]["6"], 2)
        self.assertEqual(metrics["corner_positions"]["4"]["16"], 1)
        self.assertEqual(metrics["pace_shape"], "前傾")
        self.assertTrue(metrics["lap_data_verified"])
        self.assertTrue(metrics["corner_data_verified"])


    def test_pace_shape_compares_equal_halves_of_full_race(self):
        metrics = parse_race_metrics(
            "ハロンタイム 12.0 - 12.0 - 12.0 - 12.0 - 12.0 - "
            "11.5 - 11.5 - 11.5 - 11.5 - 11.5"
        )
        self.assertAlmostEqual(metrics["early_section_average"], 12.0)
        self.assertAlmostEqual(metrics["late_section_average"], 11.5)
        self.assertAlmostEqual(metrics["early_late_delta"], -0.5)
        self.assertEqual(metrics["pace_shape"], "後傾")
        self.assertEqual(metrics["pace_comparison_split_count"], 5)

    def test_odd_lap_count_splits_the_middle_section_equally(self):
        metrics = parse_race_metrics(
            "ハロンタイム 12.0 - 12.0 - 14.0 - 16.0 - 16.0"
        )
        self.assertAlmostEqual(metrics["early_section_average"], 12.4)
        self.assertAlmostEqual(metrics["late_section_average"], 15.6)
        self.assertAlmostEqual(metrics["early_late_delta"], 3.2)
        self.assertEqual(metrics["pace_shape"], "前傾")
        self.assertTrue(metrics["lap_data_verified"])

    def test_too_few_lap_splits_do_not_receive_a_pace_label(self):
        metrics = parse_race_metrics("ハロンタイム 12.0 - 11.5 - 11.0")
        self.assertTrue(metrics["lap_data_available"])
        self.assertFalse(metrics["lap_data_verified"])
        self.assertIsNone(metrics["pace_shape"])
        self.assertIsNone(metrics["early_late_delta"])


if __name__ == "__main__":
    unittest.main()
