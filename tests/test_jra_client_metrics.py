import sys
import unittest
import requests
import json
import time
from unittest.mock import MagicMock
from tempfile import TemporaryDirectory
from pathlib import Path

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from jra_client import JRAClient, jra_action_url, parse_corner_order, parse_race_metrics, schedule_cache_contains_date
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

    def test_schedule_json_falls_back_to_www_after_sp_403(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            response = MagicMock()
            response.json.return_value = {"kaisai_info": [{"race": []}]}
            response.raise_for_status.return_value = None
            client.session.post = MagicMock(side_effect=[
                requests.HTTPError("403 Forbidden"),
                response,
            ])
            result = client.post_json_cname("accessJ.html", "pw01iwtS3/CD")
            self.assertEqual(result, {"kaisai_info": [{"race": []}]})
            self.assertEqual(client.session.post.call_count, 2)
            self.assertIn("sp.jra.jp", client.session.post.call_args_list[0].args[0])
            self.assertIn("www.jra.go.jp", client.session.post.call_args_list[1].args[0])

    def test_meeting_menu_cname_uses_official_post_navigation(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            response = MagicMock()
            response.text = """<html><body>
              <a onclick="doAction('/JRADB/accessD.html','sw01drl10062026050820261227/4B')">開催</a>
            </body></html>"""
            response.raise_for_status.return_value = None
            client.session.post = MagicMock(return_value=response)
            page = client.post_cname("sw01dli00/80")
            client.session.post.assert_called_once_with(
                "https://www.jra.go.jp/JRADB/accessD.html",
                data={"cname": "sw01dli00/80"},
                timeout=(10, 25),
            )
            self.assertIn("開催", page.get_text())

    def test_meeting_menu_falls_back_to_sp_host_after_www_403(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            response = MagicMock()
            response.text = """<html><body>
              <a onclick="doAction('/JRADB/accessD.html','sw01drl10062026050820261227/4B')">開催</a>
            </body></html>"""
            response.raise_for_status.return_value = None
            client.session.post = MagicMock(side_effect=[
                requests.HTTPError("403 Forbidden"),
                response,
            ])
            page = client.post_cname("sw01dli00/80")
            self.assertIn("開催", page.get_text())
            self.assertEqual(client.session.post.call_count, 2)
            self.assertEqual(
                client.session.post.call_args_list[0].args[0],
                "https://www.jra.go.jp/JRADB/accessD.html",
            )
            self.assertEqual(
                client.session.post.call_args_list[1].args[0],
                "https://sp.jra.jp/JRADB/accessD.html",
            )

    def test_race_card_retries_when_first_host_returns_generic_shell(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            empty = MagicMock()
            empty.text = "<html><head><title>出馬表</title></head><body>メニュー</body></html>"
            empty.raise_for_status.return_value = None
            valid = MagicMock()
            valid.text = """<html><head><title>出馬表</title></head><body>
              <a href="/JRADB/accessU.html?CNAME=horse">テスト馬</a>
            </body></html>"""
            valid.raise_for_status.return_value = None
            client.session.get = MagicMock(return_value=empty)
            client.session.post = MagicMock(side_effect=[empty, valid])
            page = client.post_cname("sw01dde1006202605080120261227/BB")
            self.assertIn("テスト馬", page.get_text())
            self.assertEqual(client.session.get.call_count, 1)
            self.assertEqual(client.session.post.call_count, 2)
            self.assertEqual(client.session.get.call_args_list[0].args[0],
                             "https://sp.jra.jp/JRADB/accessD.html?CNAME=sw01dde1006202605080120261227/BB")
            self.assertEqual(client.session.post.call_args_list[0].args[0],
                             "https://sp.jra.jp/JRADB/accessD.html")
            self.assertEqual(client.session.post.call_args_list[0].kwargs["data"],
                             {"cname": "sw01dde1006202605080120261227/BB"})
            self.assertEqual(client.session.post.call_args_list[1].args[0],
                             "https://sp.jra.jp/JRADB/accessD.html")

    def test_race_card_falls_back_to_www_host_after_sp_403(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            response = MagicMock()
            response.text = """<html><body><h1>出馬表</h1><a href="/JRADB/accessU.html?CNAME=horse">馬</a></body></html>"""
            response.raise_for_status.return_value = None
            client.session.get = MagicMock(side_effect=[
                requests.HTTPError("403 Forbidden"),
                response,
            ])
            client.session.post = MagicMock(side_effect=[
                requests.HTTPError("403 Forbidden"),
                requests.HTTPError("403 Forbidden"),
            ])
            page = client.post_cname("sw01dde1006202605080120261227/BB")
            self.assertIn("出馬表", page.get_text())
            self.assertEqual(client.session.get.call_count, 2)
            self.assertEqual(
                client.session.get.call_args_list[0].args[0],
                "https://sp.jra.jp/JRADB/accessD.html?CNAME=sw01dde1006202605080120261227/BB",
            )
            self.assertEqual(
                client.session.get.call_args_list[1].args[0],
                "https://www.jra.go.jp/JRADB/accessD.html?CNAME=sw01dde1006202605080120261227/BB",
            )

    def test_official_result_rows_parse_final_3f_and_corner_metrics(self):
        html = """
        <html><head><title>レース結果</title></head><body>
        <nav>GⅠレース出走馬決定順</nav>
        <p>ここから本文です</p>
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

    def test_race_result_extracts_race_number_from_image_alt(self):
        html = """
        <html><head><title>レース結果</title></head><body>
        <p>ここから本文です</p>
        <h2>2026年12月20日 4回中京6日</h2>
        <img alt="7レース" src="/dummy.gif"/>
        <h3>3歳以上1勝クラス</h3>
        <table><tr><th>着順</th><th>枠</th><th>馬番</th><th>馬名</th></tr>
        <tr><td>1</td><td>3</td><td>6</td><td>
        <a href="https://www.jra.go.jp/JRADB/accessU.html?CNAME=horse">テスト馬</a>
        1:25.1 / 36.6</td></tr></table>
        </body></html>
        """
        client = JRAClient(delay_seconds=0)
        client.get_soup = lambda _url: BeautifulSoup(html, "html.parser")
        result = client.race_result(
            "https://www.jra.go.jp/JRADB/accessS.html?CNAME=pw01sde1007202604060720261220/62"
        )
        self.assertEqual(result["race_number"], 7)

    def test_race_result_falls_back_to_official_cname_post(self):
        html = """
        <html><head><title>レース結果</title></head><body>
        <p>ここから本文です</p><h3>3R 2歳未勝利</h3>
        <table><tr><th>着順</th><th>枠</th><th>馬番</th><th>馬名</th></tr>
        <tr><td>1</td><td>2</td><td>3</td><td>
        <a href="https://www.jra.go.jp/JRADB/accessU.html?CNAME=horse">テスト馬</a>
        1:52.3 / 36.1</td></tr></table></body></html>
        """
        client = JRAClient(delay_seconds=0)
        client.get_soup = lambda _url: BeautifulSoup("<html><title>parameter error</title></html>", "html.parser")
        client.post_endpoint_soup = lambda *args, **kwargs: BeautifulSoup(html, "html.parser")
        result = client.race_result(
            "https://www.jra.go.jp/JRADB/accessS.html?CNAME=sw01sde1007202604060620261220/7E"
        )
        self.assertEqual(result["runners"][0]["horse_name"], "テスト馬")

    def test_current_jra_skip_link_markup_excludes_global_navigation_from_race_summary(self):
        html = """
        <html><head><title>レース結果</title></head><body>
        <p>レース結果 本文へ移動する ニュース 企業情報 社会貢献活動
           GⅠレース出走馬決定順 レース成績データ</p>
        <p>11月28日(土曜) 東京 京都 11月29日(日曜) 東京 京都</p>
        <h2>2026年11月29日(日曜) 5回京都8日</h2>
        <h3>4R 3歳以上 1勝クラス (混合)[指定] 定量</h3>
        <table><tr><th>着順</th><th>枠</th><th>馬番</th><th>馬名</th></tr>
        <tr><td>1</td><td>2</td><td>3</td><td>
        <a href="https://app.jra.jp/JRADB/accessU.html?CNAME=horse">テスト馬</a>
        1:24.5 / 36.1</td></tr></table>
        <p>ハロンタイム 12.3 - 11.0 - 11.8 - 12.2 - 12.4 - 12.0 - 12.8</p>
        <p>本賞金 820万円</p>
        </body></html>
        """
        client = JRAClient(delay_seconds=0)
        client.get_soup = lambda _url: BeautifulSoup(html, "html.parser")
        result = client.race_result(
            "https://sp.jra.jp/JRADB/accessS.html?CNAME=sw01sde1008202605080420261129/EF"
        )
        self.assertTrue(result["race_summary"].startswith("2026年11月29日"))
        self.assertNotIn("GⅠ", result["race_summary"])
        self.assertEqual(class_tier(result["race_summary"]), "1WIN")

    def test_race_result_accepts_doaction_horse_profile_links(self):
        html = """
        <html><head><title>レース結果</title></head><body>
        <p>ここから本文です</p><h3>3R 2歳未勝利</h3>
        <table><tr><th>着順</th><th>枠</th><th>馬番</th><th>馬名</th></tr>
        <tr><td>1</td><td>2</td><td>3</td><td>
        <a href="javascript:void(0)"
           onclick="doAction('/JRADB/accessU.html','sj01ude010123456789')">JSリンク馬</a>
        1:52.3 / 36.1</td></tr></table></body></html>
        """
        client = JRAClient(delay_seconds=0)
        client.get_soup = lambda _url: BeautifulSoup(html, "html.parser")
        result = client.race_result(
            "https://sp.jra.jp/JRADB/accessS.html?CNAME=sw01sde1005202604050220261108/EF"
        )
        self.assertEqual(result["runners"][0]["horse_name"], "JSリンク馬")
        self.assertEqual(
            result["runners"][0]["horse_profile_url"],
            "https://sp.jra.jp/JRADB/accessU.html?CNAME=sj01ude010123456789",
        )

    def test_race_result_retries_other_official_hosts_after_http_error(self):
        html = """
        <html><head><title>レース結果</title></head><body>
        <p>ここから本文です</p><h3>3R 2歳未勝利</h3>
        <table><tr><th>着順</th><th>枠</th><th>馬番</th><th>馬名</th></tr>
        <tr><td>1</td><td>2</td><td>3</td><td>
        <a href="https://app.jra.jp/JRADB/accessU.html?CNAME=horse">代替ホスト確認馬</a>
        1:52.3 / 36.1</td></tr></table></body></html>
        """
        client = JRAClient(delay_seconds=0)
        client.get_soup = MagicMock(side_effect=[
            requests.HTTPError("503 Service Unavailable"),
            BeautifulSoup(html, "html.parser"),
        ])
        result = client.race_result(
            "https://www.jra.go.jp/JRADB/accessS.html?CNAME=test"
        )
        self.assertEqual(result["runners"][0]["horse_name"], "代替ホスト確認馬")
        self.assertEqual(client.get_soup.call_count, 2)
        self.assertIn("https://app.jra.jp/JRADB/accessS.html?CNAME=test",
                      client.get_soup.call_args_list[1].args[0])

    def test_horse_history_retries_other_official_hosts_after_http_error(self):
        html = """
        <html><head><title>競走馬情報</title></head><body>
        <h1 id="titleDiv">競走馬情報テンダネスTenderness（JPN）</h1>
        <table><tr><th>年月日</th><th>着順</th></tr>
        <tr><td>2026年10月25日 東京 芝1800m</td><td>8着</td></tr></table>
        </body></html>
        """
        client = JRAClient(delay_seconds=0)
        client.get_soup = MagicMock(side_effect=[
            requests.HTTPError("503 Service Unavailable"),
            BeautifulSoup(html, "html.parser"),
        ])
        result = client.horse_history(
            "https://app.jra.jp/JRADB/accessU.html?CNAME=test"
        )
        self.assertEqual(result["horse_name"], "テンダネス")
        self.assertEqual(len(result["history"]), 1)
        self.assertEqual(client.get_soup.call_count, 2)

    def test_jra_action_url_resolves_history_result_onclick(self):
        html = """<a href="javascript:void(0)"
          onclick="doAction('/JRADB/accessS.html','sw01sde1005202604050220261108/EF')">結果</a>"""
        tag = BeautifulSoup(html, "html.parser").a
        self.assertEqual(
            jra_action_url(tag, "https://sp.jra.jp/JRADB/accessU.html?CNAME=horse"),
            "https://sp.jra.jp/JRADB/accessS.html?CNAME=sw01sde1005202604050220261108/EF",
        )

    def test_horse_history_extracts_doaction_result_link(self):
        html = """
        <html><head><title>競走馬情報</title></head><body>
        <div class="bameiSection">テストホース</div>
        <table><tr><th>年月日</th><th>着順</th></tr>
        <tr><td>2026年11月8日 東京 芝1800m</td><td>
          <a href="javascript:void(0)"
             onclick="doAction('/JRADB/accessS.html','sw01sde1005202604050220261108/EF')">1着</a>
        </td></tr></table></body></html>
        """
        client = JRAClient(delay_seconds=0)
        client.get_soup = lambda _url: BeautifulSoup(html, "html.parser")
        result = client.horse_history("https://sp.jra.jp/JRADB/accessU.html?CNAME=horse")
        self.assertEqual(
            result["history"][0]["race_result_url"],
            "https://sp.jra.jp/JRADB/accessS.html?CNAME=sw01sde1005202604050220261108/EF",
        )

    def test_horse_history_reads_name_from_bamei_section_not_generic_h1(self):
        html = """
        <html><head><title>競走馬情報</title></head><body>
        <h1 id="titleDiv">競走馬情報</h1>
        <div class="bameiSection">
          ブラックルビー<br><span class="oujiBamei">Black Ruby(JPN)</span>
        </div>
        <table><tr><th>年月日</th><th>着順</th></tr>
        <tr><td>2026年10月25日 東京 芝1800m</td><td>8着</td></tr></table>
        </body></html>
        """
        client = JRAClient(delay_seconds=0)
        client.get_soup = lambda _url: BeautifulSoup(html, "html.parser")
        result = client.horse_history("https://app.jra.jp/JRADB/accessU.html?CNAME=test")
        self.assertEqual(result["horse_name"], "ブラックルビー")
        self.assertEqual(len(result["history"]), 1)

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


class HistoricalScheduleCacheTests(unittest.TestCase):
    @staticmethod
    def schedule(date="20261227", cname_date="20261227", include_race=True, venue="中山", race_number=8):
        races = (
            [{"para_sp": f"sw01dde100620260508{race_number:02d}{cname_date}/BB"}]
            if include_race else []
        )
        return {"kaisai_info": [{"kaisai_ymd": date, "jyoname": venue, "race": races}]}

    def test_schedule_cache_date_requires_exact_server_issued_race_cname(self):
        self.assertTrue(schedule_cache_contains_date(
            self.schedule(), "20261227", "中山", 8
        ))
        self.assertFalse(schedule_cache_contains_date(
            self.schedule(date="20261220"), "20261227"
        ))
        self.assertFalse(schedule_cache_contains_date(
            self.schedule(include_race=False), "20261227"
        ))
        self.assertFalse(schedule_cache_contains_date(
            self.schedule(cname_date="20261220"), "20261227", "中山", 8
        ))
        self.assertFalse(schedule_cache_contains_date(
            self.schedule(venue="阪神"), "20261227", "中山", 8
        ))
        self.assertFalse(schedule_cache_contains_date(
            self.schedule(race_number=7), "20261227", "中山", 8
        ))
        self.assertFalse(schedule_cache_contains_date(
            self.schedule(), "not-a-date"
        ))

    def test_historical_exact_date_can_reuse_expired_official_schedule_cache(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            cname = "pw01iwtS3/CD"
            url = "https://sp.jra.jp/JRADB/accessJ.html"
            path = client._cache_path(url + "?POST_CNAME=" + cname)
            data = self.schedule()
            path.write_text(json.dumps({
                "fetched_at": time.time() - 3600,
                "data": data,
            }), encoding="utf-8")
            client.session.post = MagicMock(side_effect=AssertionError("network should not be called"))
            result = client.post_json_cname(
                "accessJ.html", cname, required_date="20261227",
                required_venue="中山", required_race_number=8,
            )
            self.assertEqual(result, data)
            client.session.post.assert_not_called()
            self.assertEqual(client.cache_hits, 1)

    def test_expired_schedule_cache_without_requested_date_is_not_reused(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            cname = "pw01iwtS3/CD"
            url = "https://sp.jra.jp/JRADB/accessJ.html"
            path = client._cache_path(url + "?POST_CNAME=" + cname)
            path.write_text(json.dumps({
                "fetched_at": time.time() - 3600,
                "data": self.schedule(date="20261220"),
            }), encoding="utf-8")
            response = MagicMock()
            response.json.return_value = self.schedule()
            response.raise_for_status.return_value = None
            client.session.post = MagicMock(return_value=response)
            result = client.post_json_cname(
                "accessJ.html", cname, required_date="20261227",
                required_venue="中山", required_race_number=8,
            )
            self.assertEqual(result, self.schedule())
            client.session.post.assert_called_once()
            self.assertEqual(client.network_requests, 1)

    def test_expired_schedule_without_race_card_cname_is_not_reused(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            cname = "pw01iwtS3/CD"
            url = "https://sp.jra.jp/JRADB/accessJ.html"
            path = client._cache_path(url + "?POST_CNAME=" + cname)
            path.write_text(json.dumps({
                "fetched_at": time.time() - 3600,
                "data": self.schedule(include_race=False),
            }), encoding="utf-8")
            response = MagicMock()
            response.json.return_value = self.schedule()
            response.raise_for_status.return_value = None
            client.session.post = MagicMock(return_value=response)
            client.post_json_cname(
                "accessJ.html", cname, required_date="20261227",
                required_venue="中山", required_race_number=8,
            )
            client.session.post.assert_called_once()

    def test_fresh_schedule_cache_remains_usable_for_normal_live_requests(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            cname = "pw01iwtS3/CD"
            url = "https://sp.jra.jp/JRADB/accessJ.html"
            path = client._cache_path(url + "?POST_CNAME=" + cname)
            data = self.schedule(date="20261220")
            path.write_text(json.dumps({
                "fetched_at": time.time(),
                "data": data,
            }), encoding="utf-8")
            client.session.post = MagicMock(side_effect=AssertionError("fresh cache should be used"))
            result = client.post_json_cname("accessJ.html", cname)
            self.assertEqual(result, data)
            client.session.post.assert_not_called()


    def test_fresh_historical_schedule_without_exact_target_race_is_not_reused(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            cname = "pw01iwtS3/CD"
            url = "https://sp.jra.jp/JRADB/accessJ.html"
            path = client._cache_path(url + "?POST_CNAME=" + cname)
            path.write_text(json.dumps({
                "fetched_at": time.time(),
                "data": self.schedule(race_number=7),
            }), encoding="utf-8")
            response = MagicMock()
            response.json.return_value = self.schedule(race_number=8)
            response.raise_for_status.return_value = None
            client.session.post = MagicMock(return_value=response)
            result = client.post_json_cname(
                "accessJ.html", cname, required_date="20261227",
                required_venue="中山", required_race_number=8,
            )
            self.assertEqual(result, self.schedule(race_number=8))
            client.session.post.assert_called_once()


if __name__ == "__main__":
    unittest.main()
