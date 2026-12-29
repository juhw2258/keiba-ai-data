import os
import re
import unittest
import requests
from bs4 import BeautifulSoup

from oi_stage2.pipeline import NARClient, fetch_rakuten_card, fetch_rakuten_day_race_urls, parse_date, parse_pasted_card, parse_rakuten_html, rakuten_card_url, run_pipeline

@unittest.skipUnless(os.getenv("OI_LIVE_TEST") == "1", "set OI_LIVE_TEST=1 to access NAR live pages")
class NARLiveSmokeTests(unittest.TestCase):
    def test_rakuten_pasted_table_extracts_all_fourteen_runners(self):
        page="https://keiba.rakuten.co.jp/race_card/list/RACEID/202612282015140301"
        response=requests.get(page,headers={"User-Agent":"Mozilla/5.0"},timeout=25)
        response.raise_for_status()
        soup=BeautifulSoup(response.text,"html.parser")
        tables=[t for t in soup.find_all("table") if "前5走" in t.get_text(" ",strip=True)]
        table=tables[0]
        rows=[]
        for tr in table.find_all("tr"):
            cells=[x.get_text(chr(10),strip=True) for x in tr.find_all(["th","td"],recursive=False)]
            if not cells: continue
            if len(cells)>1 and cells[0].strip().isdigit() and not cells[1].strip().isdigit():
                cells=["^",cells[0]]+cells[1:]
            rows.append(" | ".join(cells))
        raw="大井 1 R"+chr(10)+"2026年12月28日"+chr(10)+"前5走"+chr(10)+chr(10).join(rows)
        card=parse_pasted_card(raw)
        self.assertEqual(len(card["race"]["runners"]),14)
        self.assertTrue(all(x["horse_name"] for x in card["race"]["runners"]))
        self.assertGreaterEqual(len(card["race"]["runners"][0]["past_runs"]),4)
        html_card=parse_rakuten_html(response.text)
        html_soup=BeautifulSoup(response.text,"html.parser")
        sample_row=next(tr for tr in html_soup.find_all("tr") if "マキズシトイナ" in tr.get_text(" ",strip=True))
        self.assertEqual(len(html_card["race"]["runners"]),14)
        first_run=html_card["race"]["runners"][0]["past_runs"][0]
        self.assertIn("keiba.go.jp",first_run["result_url"])
        self.assertEqual(first_run["race_no"],1)
        self.assertEqual(first_run["date"],"2026-12-01")
        self.assertEqual(first_run["distance"],1600)
        resolver=NARClient(cache_dir="/tmp/oi-stage2-race-list-cache",delay=0.8,timeout=25)
        resolved=resolver.resolve_result_url(first_run)
        self.assertTrue(resolved)
        past_result=resolver.race_result(resolved)
        self.assertTrue(past_result["top5_complete"])
        self.assertEqual(past_result["field"][2]["horse_name"],"マキズシトイナ")
        full=NARClient(cache_dir="/tmp/oi-stage2-full-pipeline-cache",delay=0.2,timeout=25)
        report=run_pipeline(html_card,full,parse_date(html_card["race"]["race_date"]))
        print("FULL_OI_PIPELINE",report["status"],report["reference_race_count"],report["reference_races_researched"],report["profile_count"],len(report["failures"]))
        print("FULL_OI_FAILURES",report["failures"])
        print("FULL_OI_TOP5_FOLLOWUP_GAPS",[(x["run"],[(e["horse_name"],e["followup_status"]) for e in x["top5_followup"] if e["followup_status"]=="profile_unverified"]) for x in report["reference_races"]])
        print("FULL_OI_UNKNOWN_RUNS",[(h["horse_number"],h["horse_name"],x["race"]) for h in report["all_runner_table"] for x in h["past_runs"] if x["opponent_level"]=="評価材料不足"])
        self.assertEqual(len(report["all_runner_table"]),14)
        self.assertTrue(all(len(x["past_runs"])==4 for x in report["all_runner_table"]))
        self.assertGreater(report["reference_race_count"],0)
        self.assertGreater(report["reference_races_researched"],0)
        self.assertEqual(report["reference_race_count"],report["reference_races_researched"])
        self.assertEqual(len(report["failures"]),0)
        self.assertEqual(report["status"],"complete")
        self.assertEqual(report["assessment_status"],"partial")
        self.assertTrue(any(x["opponent_level"]=="評価材料不足" for h in report["all_runner_table"] for x in h["past_runs"] if x["race"] and x["race"].get("finish") is None))
        print("FULL_OI_PIPELINE",report["status"],report["reference_race_count"],report["reference_races_researched"],report["profile_count"],len(report["failures"]))
        print("FULL_OI_FAILURES",report["failures"])
    def test_resolves_previously_missing_nar_reference_races_across_venues(self):
        client=NARClient(cache_dir="/tmp/oi-stage2-cross-venue-resolution",delay=0.2,timeout=25)
        cases=[
            # Hokkaido/Mombetsu transfer-horse references that previously
            # returned empty result fields in the live Oi 2R artifact.
            {"date":"2026-11-12","track":"門別","race_no":7,"distance":1200,
             "race_name":"ビアパーティ","field_size":13},
            {"date":"2026-11-03","track":"門別","race_no":7,"distance":1000,
             "race_name":"積み重ねた日","field_size":12},
            {"date":"2026-10-29","track":"門別","race_no":7,"distance":1200,
             "race_name":"3歳以上C3","field_size":12},
            {"date":"2026-10-15","track":"門別","race_no":9,"distance":1200,
             "race_name":"がんばれ!A","field_size":12},
            {"date":"2026-11-02","track":"船橋","distance":1500,
             "race_name":"船橋デビュー馬限定未勝利選抜2歳"},
            {"date":"2026-10-29","track":"大井","distance":1200,
             "race_name":"夢と誇りあるふるさと2歳四五"},
            {"date":"2026-10-30","track":"大井","distance":1600,
             "race_name":"駆け抜けろ粋な街中央2歳二三"},
        ]
        for run in cases:
            with self.subTest(run=run):
                resolved=client.resolve_result_url(run)
                self.assertTrue(resolved, f"NAR公式開催一覧から一意に解決できない: {run}")
                result=client.race_result(resolved)
                if not result["top5_complete"]:
                    page=client.soup(resolved)
                    print("DEBUG_NAR_RESULT",run,"TITLE",page.title.get_text(" ",strip=True) if page.title else "")
                    print("DEBUG_NAR_TEXT",page.get_text(" ",strip=True)[:1600])
                    for ti,table in enumerate(page.find_all("table")[:8]):
                        sample=[[x.get_text(" ",strip=True) for x in tr.find_all(["th","td"],recursive=False)]
                                for tr in table.find_all("tr")[:5]]
                        print("DEBUG_NAR_TABLE",ti,sample)
                    print("DEBUG_NAR_RACELIST",client.race_list(run))
                self.assertTrue(result["top5_complete"], f"上位5頭の結果不足: {run} -> {resolved}")

    def test_profile_lookup_finds_horse_transferred_from_another_nar_venue(self):
        client=NARClient(cache_dir="/tmp/oi-stage2-transfer-profile",delay=0.2,timeout=25)
        # アルレーヴは笠松で出走した後に大井へ移籍した実データ。
        # 公式の笠松成績表にある馬プロフィールリンクから履歴を検証する。
        result_url=("https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?"
                    "k_babaCode=23&k_raceDate=2026%2F10%2F23&k_raceNo=10")
        result=client.race_result(result_url)
        horse=next(x for x in result["field"] if x["horse_name"]=="アルレーヴ")
        self.assertTrue(horse.get("profile_url"), "笠松公式成績表の転入馬プロフィールリンク未取得")
        profile=client.horse_profile(horse["profile_url"])
        dates={x["date"] for x in profile["history"]}
        self.assertIn("2026-10-23",dates)
        self.assertIn("2026-10-08",dates)

    def test_mombetsu_transfer_horses_have_full_official_nar_histories(self):
        client=NARClient(cache_dir="/tmp/oi-stage2-mombetsu-transfer-history",delay=0.2,timeout=25)
        # Both horses were transferred from Mombetsu to Oi. Verify the national
        # NAR profile lookup returns the original Mombetsu starts, not only Oi.
        expected={
            "ジェイソンバローズ":{"2026-11-12","2026-11-03","2026-10-29","2026-10-15"},
            "キングスメッセージ":{"2026-10-07","2026-09-24","2026-09-10","2026-08-27"},
        }
        for name,dates_expected in expected.items():
            with self.subTest(horse=name):
                url=client.horse_profile_url(name,"2026-12-30",None,"大井")
                if not url:
                    from urllib.parse import urlencode
                    params={"k_activeCode":"-1","k_birthYear":"","k_dataKind":"1",
                            "k_fatherHorse":"","k_fatherHorseCondition":"start","k_flag":"-1",
                            "k_horseName":name,"k_horseNameCondition":"start",
                            "k_motherHorse":"","k_motherHorseCondition":"start","k_pageNum":"1"}
                    page=client.soup("https://www.keiba.go.jp/KeibaWeb/DataRoom/RaceHorseList?"+urlencode(params))
                    print("DEBUG_NAR_SEARCH",name,"FINAL_URL",getattr(client._local,"last_url",None),"TITLE",page.title.get_text(" ",strip=True) if page.title else "")
                    print("DEBUG_NAR_SEARCH_TEXT",page.get_text(" ",strip=True)[:1800])
                    print("DEBUG_NAR_SEARCH_LINKS",[(a.get_text(" ",strip=True),a.get("href")) for a in page.find_all("a",href=re.compile("HorseMarkInfo|RaceMarkTable"))][:40])
                self.assertTrue(url,f"NAR全国検索で転入馬プロフィールを取得できない: {name}")
                profile=client.horse_profile(url)
                dates={x["date"] for x in profile["history"]}
                self.assertTrue(dates_expected.issubset(dates),
                                f"{name}の門別過去走が不足: missing={sorted(dates_expected-dates)}")

    def test_official_ooi_result_and_horse_profile(self):
        client=NARClient(cache_dir="/tmp/oi-stage2-live-cache",delay=0.8,timeout=25)
        url=("https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?"
             "k_babaCode=20&k_raceDate=2026%2F07%2F20&k_raceNo=1")
        urls=[
            url,
            "https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_babaCode=18&k_raceDate=2026%2F09%2F25&k_raceNo=2",
            "https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_babaCode=19&k_raceDate=2026%2F09%2F28&k_raceNo=1",
            "https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_babaCode=21&k_raceDate=2026%2F12%2F17&k_raceNo=1",
        ]
        results=[client.race_result(x) for x in urls]
        for result in results:
            self.assertGreaterEqual(len(result["field"]),5)
            self.assertTrue(result["top5_complete"])
        profile_url=results[0]["field"][0]["profile_url"]
        self.assertTrue(profile_url)
        profile=client.horse_profile(profile_url)
        self.assertGreater(len(profile["history"]),0)
        winner_run=next(x for x in profile["history"] if x["date"]=="2026-07-20")
        self.assertEqual(winner_run["finish"],1)


    def test_official_horse_search_resolves_top_five_profiles(self):
        client=NARClient(cache_dir="/tmp/oi-stage2-top-five-search-cache",delay=0.2,timeout=25)
        url=("https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?"
             "k_babaCode=20&k_raceDate=2026%2F12%2F01&k_raceNo=1")
        result=client.race_result(url)
        self.assertTrue(result["top5_complete"])
        resolved=[]
        for horse in result["field"]:
            profile_url=horse.get("profile_url") or client.horse_profile_url(
                horse["horse_name"],"2026-12-01",horse.get("sex_age"),horse.get("affiliation"))
            self.assertTrue(profile_url, f"official NAR horse search failed: {horse}")
            profile=client.horse_profile(profile_url)
            self.assertGreater(len(profile["history"]),0,horse["horse_name"])
            resolved.append((horse["horse_name"],profile_url))
        self.assertEqual(len({x[1] for x in resolved}),len(result["field"]))
        self.assertEqual(len(resolved),len(result["field"]))


    def test_all_scheduled_rakuten_race_cards_resolve(self):
        urls=fetch_rakuten_day_race_urls("2026-12-28","大井")
        self.assertEqual(sorted(urls),list(range(1,11)))
        from concurrent.futures import ThreadPoolExecutor
        def load(item):
            race_no,url=item
            try:
                return race_no,fetch_rakuten_card(url)
            except Exception as exc:
                raise AssertionError(f"大井{race_no}Rの出馬表取得・解析失敗: {url}: {exc}") from exc
        with ThreadPoolExecutor(max_workers=4) as pool:
            cards=list(pool.map(load,sorted(urls.items())))
        for race_no,card in cards:
            with self.subTest(race_no=race_no):
                self.assertEqual(card["race"]["race_no"],race_no)
                self.assertEqual(card["race"]["race_date"],"2026-12-28")
                self.assertGreater(len(card["race"]["runners"]),0)
                self.assertEqual(len({x["horse_number"] for x in card["race"]["runners"]}),
                                 len(card["race"]["runners"]))

if __name__=="__main__":
    unittest.main()
