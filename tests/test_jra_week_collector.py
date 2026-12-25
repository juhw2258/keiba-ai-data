import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from bs4 import BeautifulSoup
import jra_week_collector as collector
from jra_week_collector import (cname_from_tag, race_number_from_cname, meeting_from_cname, race_meta_from_cname, race_seed_meetings_from_schedule)


class JRAWeekCollectorTests(unittest.TestCase):
    def test_entry_field_coverage_counts_only_verified_values(self):
        coverage = collector.entry_field_coverage([
            {"gate_number": 1, "carried_weight": 56.0, "jockey": "J", "horse_weight": 480, "horse_weight_change": 2, "win_odds": 3.2},
            {"gate_number": None, "carried_weight": 55.0, "jockey": "", "horse_weight": None, "horse_weight_change": None, "win_odds": None},
        ])
        self.assertEqual(coverage["gate_number"]["coverage"], 0.5)
        self.assertEqual(coverage["carried_weight"]["coverage"], 1.0)
        self.assertEqual(coverage["jockey"]["coverage"], 0.5)
        self.assertEqual(coverage["horse_weight"]["coverage"], 0.5)
        self.assertEqual(coverage["win_odds"]["count"], 1)

    def test_race_card_extracts_odds_frame_jockey_and_weights(self):
        html = """
        <table>
          <tr><th>枠</th><th>馬番</th><th>馬名 / 単勝オッズ</th></tr>
          <tr>
            <td rowspan="2" class="wban">1</td><td class="uban">1</td>
            <td class="uma">
              <a href="https://app.jra.jp/JRADB/accessU.html?CNAME=horse1"><span class="bamei">テストホースA</span></a>
              <span class="tanOz">3.4 (2番人気)</span>
              <span>牡2 / 鹿 <span class="batai">476kg(-4)</span></span>
              <a href="#">石橋脩</a>(56.0)<a href="#">調教師A</a>
            </td>
          </tr>
          <tr class="tr_kako"><td>前４走成績</td><td>なし</td></tr>
          <tr>
            <td class="uban">2</td>
            <td class="uma">
              <a href="https://app.jra.jp/JRADB/accessU.html?CNAME=horse2"><span class="bamei">テストホースB</span></a>
              <span class="tanOz">12.5 (5番人気)</span>
              <span>牝3 / 鹿 <span class="batai">440kg(+6)</span></span>
              <a href="#">横山武史</a>(54.0)<a href="#">調教師B</a>
            </td>
          </tr>
        </table>
        """
        rows = collector.parse_runners(BeautifulSoup(html, "html.parser"), "https://app.jra.jp/JRADB/accessD.html")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["gate_number"], 1)
        self.assertEqual(rows[1]["gate_number"], 1)
        self.assertEqual(rows[0]["win_odds"], 3.4)
        self.assertEqual(rows[1]["popularity"], 5)
        self.assertEqual(rows[0]["horse_weight"], 476)
        self.assertEqual(rows[0]["horse_weight_change"], -4)
        self.assertEqual(rows[0]["jockey"], "石橋脩")
        self.assertEqual(rows[0]["carried_weight"], 56.0)
        self.assertEqual(rows[0]["trainer"], "調教師A")

    def test_race_card_extracts_profile_link_from_doaction(self):
        html = """
        <table>
          <tr><th>枠</th><th>馬番</th><th>馬名</th></tr>
          <tr><td>1</td><td>1</td><td class="uma">
            <a href="javascript:void(0)"
               onclick="doAction('/JRADB/accessU.html','sj01ude010123456789')">JSリンク馬</a>
          </td></tr>
        </table>
        """
        rows = collector.parse_runners(
            BeautifulSoup(html, "html.parser"),
            "https://sp.jra.jp/JRADB/accessD.html?CNAME=card",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0]["horse_profile_url"],
            "https://sp.jra.jp/JRADB/accessU.html?CNAME=sj01ude010123456789",
        )

    def test_ended_card_result_link_supports_doaction(self):
        html = """<a href="#" onclick="doAction('/JRADB/accessS.html','sw01sde1007202604060620261220/7E')">レース結果はこちら</a>"""
        soup = BeautifulSoup(html, "html.parser")
        url = collector.result_url_from_ended_card(
            soup, "https://www.jra.go.jp/JRADB/accessD.html?CNAME=card"
        )
        self.assertEqual(
            url,
            "https://www.jra.go.jp/JRADB/accessS.html?CNAME=sw01sde1007202604060620261220/7E",
        )

    def test_result_cname_decodes_official_date_venue_and_race(self):
        meta = collector.race_meta_from_result_cname(
            "pw01sde1007202604060720261220/62"
        )
        self.assertEqual(meta["date"], "20261220")
        self.assertEqual(meta["venue"], "中京")
        self.assertEqual(meta["race_number"], 7)

    def test_official_result_identity_uses_exact_server_issued_result_cname(self):
        result = {
            "url": "https://www.jra.go.jp/JRADB/accessS.html?CNAME=pw01sde1007202604060720261220/62",
            "race_summary": "JRA result body",
            "runners": [{"horse_number": 1}],
        }
        target = {"date": "20261220", "venue": "中京", "race_number": 7}
        self.assertTrue(collector.official_result_matches_target(result, target))
        wrong = {**result, "url": "https://www.jra.go.jp/JRADB/accessS.html?CNAME=pw01sde1007202604060820261220/38"}
        self.assertFalse(collector.official_result_matches_target(wrong, target))

    def test_official_result_identity_requires_exact_date_venue_and_race_number(self):
        result = {
            "race_summary": "2026年12月20日（日曜）4回中京6日 7レース 3歳以上1勝クラス",
            "runners": [{"horse_number": 1, "horse_name": "対象馬"}],
        }
        target = {"date": "20261220", "venue": "中京", "race_number": 7}
        self.assertTrue(collector.official_result_matches_target(result, target))
        self.assertFalse(collector.official_result_matches_target(
            {**result, "race_number": 6}, target
        ))
        self.assertFalse(collector.official_result_matches_target(
            result, {**target, "race_number": 8}
        ))
        self.assertFalse(collector.official_result_matches_target(
            result, {**target, "venue": "阪神"}
        ))
        self.assertFalse(collector.official_result_matches_target(
            result, {**target, "date": "20261221"}
        ))

    def test_race_cname_does_not_invent_result_url_without_jra_link(self):
        urls = collector.result_urls_from_race_cname(
            "sw01dde1007202604060620261220/7E"
        )
        self.assertEqual(urls, [])

    def test_ended_card_ignores_generic_results_menu_cname(self):
        html = """<a href="#" onclick="doAction('/JRADB/accessS.html','pw01sli00/AF')">レース結果</a>"""
        soup = BeautifulSoup(html, "html.parser")
        self.assertIsNone(
            collector.result_url_from_ended_card(
                soup, "https://www.jra.go.jp/JRADB/accessD.html?CNAME=card"
            )
        )

    def test_race_cname_has_no_guessed_result_mapping(self):
        url = collector.result_url_from_race_cname(
            "sw01dde1007202604060620261220/7E"
        )
        self.assertIsNone(url)

    def test_historical_result_fallback_keeps_identity_only(self):
        rows = collector.runners_from_official_result_identity({
            "runners": [{
                "horse_number": 3, "horse_name": "対象馬", "frame": "2",
                "horse_profile_url": "https://app.jra.jp/JRADB/accessU.html?CNAME=horse3",
                "finish": "1", "race_time": "1:52.3", "final_3f": 36.1,
                "result_detail": "1:52.3 (0.0) / 36.1",
            }]
        })
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["horse_number"], 3)
        self.assertEqual(rows[0]["gate_number"], 2)
        self.assertEqual(rows[0]["entry_identity_source"], "JRA_official_result_field_only")
        self.assertNotIn("finish", rows[0])
        self.assertNotIn("race_time", rows[0])
        self.assertNotIn("final_3f", rows[0])

    def test_history_rows_without_result_links_are_preserved_for_validation(self):
        html = """
        <table>
          <tr><th>枠</th><th>馬番</th><th>馬名</th></tr>
          <tr><td>1</td><td>1</td><td class="uma">
            <a href="https://app.jra.jp/JRADB/accessU.html?CNAME=horse1">履歴テスト馬</a>
          </td></tr>
          <tr class="tr_kako"><td>前４走成績</td><td>
            <ul><li>2026年12月1日 中山 芝2000m 1着</li></ul>
          </td></tr>
        </table>
        """
        rows = collector.parse_runners(
            BeautifulSoup(html, "html.parser"),
            "https://app.jra.jp/JRADB/accessD.html",
        )
        self.assertEqual(len(rows[0]["recent_history"]), 1)
        self.assertIsNone(rows[0]["recent_history"][0]["race_result_url"])
        self.assertEqual(rows[0]["history_card_count"], 1)

    def test_history_rows_before_target_excludes_target_day_and_future(self):
        rows = [
            {"race_summary": "2026年12月19日 中山 芝2000m"},
            {"race_summary": "2026年12月20日 中山 芝2000m"},
            {"race_summary": "2026年12月21日 中山 芝2000m"},
        ]
        past = collector.history_rows_before_target(rows, "20261220")
        self.assertEqual(len(past), 1)
        self.assertIn("12月19日", past[0]["race_summary"])

    def test_history_rows_before_target_accepts_spacing_and_sorts_newest_first(self):
        rows = [
            {"race_summary": "2026年 11月 1日 東京 芝1800m"},
            {"race_summary": "2026年 12月 19日 中山 芝2000m"},
            {"race_summary": "2026年 10月 1日 東京 芝1800m"},
        ]
        past = collector.history_rows_before_target(rows, "20261220")
        self.assertEqual(
            [row["race_summary"] for row in past],
            ["2026年 12月 19日 中山 芝2000m",
             "2026年 11月 1日 東京 芝1800m",
             "2026年 10月 1日 東京 芝1800m"],
        )

    def test_history_rows_without_urls_deduplicates_normalized_summary(self):
        rows = [
            {"race_summary": "2026年12月19日 中山 芝2000m"},
            {"race_summary": "2026年12月19日  中山 芝2000m"},
        ]
        past = collector.history_rows_before_target(rows, "20261220")
        self.assertEqual(len(past), 1)

    def test_history_rows_before_target_deduplicates_same_result_url(self):
        rows = [
            {"race_summary": "2026年12月19日 中山 芝2000m", "race_result_url": "https://jra.jp/race/1"},
            {"race_summary": "2026年12月19日 中山 芝2000m duplicate", "race_result_url": "https://jra.jp/race/1"},
            {"race_summary": "2026年12月18日 中山 芝1800m", "race_result_url": "https://jra.jp/race/2"},
        ]
        past = collector.history_rows_before_target(rows, "20261220")
        self.assertEqual(len(past), 2)

    def test_actual_history_skips_excluded_and_cancelled_entries(self):
        rows = [
            {"race_summary": "2026年12月1日 中山 芝2000m 1着"},
            {"race_summary": "2026年11月1日 中山 芝2000m", "result_summary": "除 440kg"},
            {"race_summary": "2026年10月1日 東京 芝1800m 3着"},
            {"race_summary": "2026年9月1日 東京 芝1800m 取消"},
            {"race_summary": "2026年8月1日 新潟 芝1600m 2着"},
        ]
        actual = collector.actual_start_history(rows)
        self.assertEqual(len(actual), 3)
        self.assertTrue(all(not collector.is_non_start_history(row) for row in actual))

    def test_jra_history_filter_excludes_local_races_and_transfer_notices(self):
        rows = [
            {"race_summary": "2026年12月3日 JRAへ転入", "race_result_url": None},
            {"race_summary": "2026年11月15日 水沢 B1 ダ1400", "race_result_url": None},
            {"race_summary": "2026年10月1日 中山 1勝クラス ダ1800",
             "race_result_url": "https://app.jra.jp/JRADB/accessS.html?CNAME=sw01sde1006202604010120261001/AA"},
        ]
        selected = [row for row in rows if collector.is_jra_official_result_history(row)]
        self.assertEqual(len(selected), 1)
        self.assertIn("中山", selected[0]["race_summary"])

    def test_sp_jra_official_result_history_is_accepted(self):
        row = {
            "race_summary": "2026年12月6日 中京 1勝クラス ダ1400",
            "race_result_url": "https://sp.jra.jp/JRADB/accessS.html?CNAME=sw01sde1007202604060620261206/EF",
        }
        self.assertTrue(collector.is_jra_official_result_history(row))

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
                {"para_sp": "sw01dde1006202605080320261227/AA", "race_no": "3"},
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

    def test_historical_card_url_uses_jra_app_host(self):
        url = collector.card_url("sw01dde1007202604060620261220/7E")
        self.assertTrue(url.startswith("https://sp.jra.jp/JRADB/accessD.html?CNAME="))
        self.assertIn("sw01dde1007202604060620261220/7E", url)

    def test_race_meta_decodes_only_real_race_cnames(self):
        meta = race_meta_from_cname("sw01dde1006202605080120261227/BB")
        self.assertEqual(meta["date"], "20261227")
        self.assertEqual(meta["venue"], "中山")
        self.assertEqual(meta["race_number"], 1)
        self.assertIsNone(race_meta_from_cname("sw01drl10062026050820261227/4B"))

    def test_official_schedule_json_extracts_exact_requested_race_cnames(self):
        schedule = {"kaisai_info": [
            {"race": [
                {"para_sp": "sw01dde1006202605080120261227/BB", "race_no": "1"},
                {"para_sp": "sw01dde1006202605080220261227/BC", "race_no": "2"},
                {"para_sp": "sw01dde1009202605080120261227/CC", "race_no": "1"},
                {"para_sp": "sw01dde1006202605080120261220/BD", "race_no": "1"},
            ]}
        ]}
        cards = collector.race_cards_from_schedule(
            schedule, target_date="20261227", venue_filter="中山", race_number=1
        )
        self.assertEqual(list(cards), ["sw01dde1006202605080120261227/BB"])
        self.assertEqual(cards["sw01dde1006202605080120261227/BB"]["venue"], "中山")
        self.assertEqual(
            cards["sw01dde1006202605080120261227/BB"]["schedule_source"],
            "JRA_official_accessJ_para_sp",
        )

    def test_current_official_cname_prefix_00_is_decoded(self):
        meeting = meeting_from_cname("sw01drl00062026050720261226/B9")
        self.assertEqual(meeting, {
            "label": "中山", "date": "20261226", "track_code": "06",
            "meeting_no": 5, "day_no": 7,
        })
        race = race_meta_from_cname("sw01dde0006202605070120261226/AA")
        self.assertEqual(race["venue"], "中山")
        self.assertEqual(race["date"], "20261226")
        self.assertEqual(race["race_number"], 1)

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


    def test_all_ten_jra_track_codes_decode_to_the_correct_venue(self):
        expected = {
            "札幌": "01", "函館": "02", "福島": "03", "新潟": "04",
            "東京": "05", "中山": "06", "中京": "07", "京都": "08",
            "阪神": "09", "小倉": "10",
        }
        self.assertEqual(collector.TRACK_CODES, expected)
        for venue, code in expected.items():
            cname = f"sw01dde10{code}202605080120261227/BB"
            meta = race_meta_from_cname(cname)
            self.assertIsNotNone(meta, venue)
            self.assertEqual(meta["venue"], venue)
            self.assertEqual(meta["track_code"], code)


if __name__ == "__main__":
    unittest.main()
