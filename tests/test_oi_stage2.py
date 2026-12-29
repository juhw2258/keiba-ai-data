import unittest
from datetime import date
from bs4 import BeautifulSoup
from oi_stage2.pipeline import (NARClient, _extract_runs, build_reference_index, grade_reference, parse_pasted_card, race_key, race_result_url, rakuten_card_url, render_markdown, run_pipeline, main, _result_points, reference_integrity)

class OiStage2Tests(unittest.TestCase):
    def test_reference_integrity_requires_all_top_five_profiles_and_followups(self):
        # Official dead-heats can skip a placing (e.g. 1, 1, 3, 4, 5).
        places=[1,1,3,4,5]
        field=[{"finish":place,"horse_name":f"馬{i}","profile_url":f"url{i}"}
               for i,place in enumerate(places,1)]
        follow=[{"finish":place,"horse_name":f"馬{i}","followup_status":"verified"}
                for i,place in enumerate(places,1)]
        ref={"key":"race-1","result":{"top5_complete":True,"field":field},
             "top5_followup":follow}
        complete=reference_integrity([ref],{f"url{i}":{"history":[]} for i in range(1,6)})
        self.assertTrue(complete["complete"])
        incomplete=reference_integrity([ref],{f"url{i}":{"history":[]} for i in range(1,5)})
        self.assertFalse(incomplete["complete"])
        self.assertEqual(len(incomplete["top5_profiles_missing"]),1)
        broken=dict(ref)
        broken["top5_followup"]=follow[:4]
        incomplete_followup=reference_integrity([broken],{f"url{i}":{"history":[]} for i in range(1,6)})
        self.assertFalse(incomplete_followup["complete"])
        self.assertEqual(incomplete_followup["followup_records_incomplete"],["race-1"])

    def test_rakuten_url_uses_eighteen_digit_race_id(self):
        self.assertEqual(rakuten_card_url({"race_date":"2026-12-28","track":"大井","race_no":1,"race_id_prefix":"20151403"}),
                         "https://keiba.rakuten.co.jp/race_card/list/RACEID/202612282015140301")
    def test_render_markdown_includes_reference_evidence(self):
        result={"race":{"race_date":"2026-12-28","race_no":1,"runners":[{"horse_number":1,"horse_name":"馬A"}]},
                "reference_race_count":1,"reference_races_researched":1,"profile_count":5,"status":"complete","assessment_status":"complete",
                "all_runner_table":[{"horse_number":1,"horse_name":"馬A","past_runs":[{"race":{"date":"2026-12-01","race_name":"C3","finish":2},"opponent_level":"高い"},{"race":None,"opponent_level":"評価材料不足"},{"race":None,"opponent_level":"評価材料不足"},{"race":None,"opponent_level":"評価材料不足"}]}],
                "reference_races":[{"run":{"date":"2026-12-01","track":"大井","race_name":"C3"},"appearances":[],"grade":{"grade":"高い","score":70,"coverage":"5/5頭","evidence":[{"finish":1,"horse_name":"上位馬","later_results":[{"date":"2026-12-10","finish":2,"raw_cells":["2026/12/10","大井","1","C3"]}]}]}}],
                "failures":[]}
        md=render_markdown(result)
        self.assertIn("参考レース上位1〜5着馬",md)
        self.assertIn("上位馬",md)
        self.assertIn("高い",md)
    def test_json_parser_limits_history_to_four(self):
        raw='{"race":{"track":"大井","race_date":"2026-12-28","runners":[{"horse_number":1,"horse_name":"馬A","past_runs":['+','.join('{"date":"2026-12-%02d","finish":%d}'%(20-i,i+1) for i in range(5))+']},{"horse_number":2,"horse_name":"馬B","past_runs":[]}]}}'
        card=parse_pasted_card(raw)
        self.assertEqual(len(card["race"]["runners"]),2)
        self.assertEqual(len(card["race"]["runners"][0]["past_runs"]),4)
    def test_nar_url_query_order_does_not_duplicate_reference(self):
        a={"result_url":"https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_babaCode=20&k_raceDate=2026%2F12%2F01&k_raceNo=1"}
        b={"result_url":"https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_raceDate=2026%2F12%2F01&k_raceNo=1&k_babaCode=20"}
        self.assertEqual(race_key(a),race_key(b))
    def test_reference_races_deduplicate(self):
        runs=[{"date":"2026-11-01","track":"大井","race_no":3,"distance":1600,"race_name":"C3","finish":2}]
        runners=[{"horse_number":1,"horse_name":"A","past_runs":runs},{"horse_number":2,"horse_name":"B","past_runs":runs}]
        refs=build_reference_index(runners,date(2026,11,10))
        self.assertEqual(len(refs),1)
        self.assertEqual(len(next(iter(refs.values()))["appearances"]),2)
    def test_unresolved_races_do_not_merge_on_date_only(self):
        runners=[{"horse_number":1,"horse_name":"A","past_runs":[{"date":"2026-11-01","raw":"1R 1600m"}]},
                 {"horse_number":2,"horse_name":"B","past_runs":[{"date":"2026-11-01","raw":"2R 1400m"}]}]
        refs=build_reference_index(runners,date(2026,11,10))
        self.assertEqual(len(refs),2)
    def test_rakuten_multiline_card_parser(self):
        raw="""大井 1 R
2026年12月28日
ダ1,600m(内) 発走時刻15:25
Ｃ３一二
前5走
枠番 | 馬番 | | 父馬 馬名 母馬 | 性齢 | 連対時馬体重 | 馬体重増減 | 前走 | 前々走 | 3走前
1 | 1 | [Select] | 父A
馬A
母A | 牡5 | 476 | 497 | 3 稍 13頭 過去映像 大井 26.12.01
Ｃ３一二
Ｃ３一二
内1600右ダ 11人
騎手 56.0
1:45.4 (0.2)
41.0 502k 11番
4-4-4-4
ブッコワース | 2 重 15頭 過去映像 大井 26.11.17
Ｃ３一二
Ｃ３一二
外1200右ダ 10人
騎手 56.0 | 11 稍 14頭 過去映像 大井 26.10.30
Ｃ３一二
内1600右ダ
2 | 2 | [Select] | 父B
馬B
母B | 牝4 | 452 | 463 | 5 稍 13頭 過去映像 大井 26.12.01
Ｃ３一二
Ｃ３一二
内1600右ダ 4人
騎手 54.0
1:45.6 (0.4)
"""
        card=parse_pasted_card(raw)
        self.assertEqual(card["source_format"],"rakuten_pasted_text")
        self.assertEqual(card["race"]["race_date"],"2026-12-28")
        self.assertEqual(card["race"]["race_no"],1)
        self.assertEqual([x["horse_name"] for x in card["race"]["runners"]],["馬A","馬B"])
        self.assertEqual(card["race"]["runners"][0]["past_runs"][0]["date"],"2026-12-01")
        self.assertEqual(card["race"]["runners"][0]["past_runs"][0]["finish"],3)
        self.assertEqual(card["race"]["runners"][0]["past_runs"][0]["distance"],1600)
        self.assertEqual(card["race"]["runners"][0]["past_runs"][0]["field_size"],13)
    def test_nar_race_list_resolves_name_distance_and_field_size(self):
        client=NARClient(cache_dir="/tmp/oi-stage2-test-cache")
        url="https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_babaCode=20&k_raceDate=2026%2F12%2F01&k_raceNo=1"
        client.race_list=lambda run:[
            {"url":"wrong","text":"C3一 二 1600m 10","distance":1600,"field_size":10},
            {"url":url,"text":"C3一 二 1600m 13","distance":1600,"field_size":13}]
        run={"date":"2026-12-01","track":"大井","race_name":"Ｃ３一二","distance":1600,"field_size":13}
        self.assertEqual(client.resolve_result_url(run),url)

    def test_nar_race_list_resolves_abbreviated_title_with_inserted_official_suffix(self):
        client=NARClient(cache_dir="/tmp/oi-stage2-test-cache")
        expected="https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_babaCode=20&k_raceDate=2026%2F10%2F29&k_raceNo=3"
        client.race_list=lambda run:[
            {"url":expected,"text":"3R 夢と誇りあるふるさと中央区賞2歳四五 1200m 11頭","distance":1200,"field_size":11},
            {"url":"other","text":"7R C2選抜 1200m 11頭","distance":1200,"field_size":11}]
        run={"date":"2026-10-29","track":"大井","race_name":"夢と誇りあるふるさと2歳四五","distance":1200}
        self.assertEqual(client.resolve_result_url(run),expected)

    def test_nar_race_list_does_not_guess_between_same_distance_races(self):
        client=NARClient(cache_dir="/tmp/oi-stage2-test-cache")
        client.race_list=lambda run:[
            {"url":"one","text":"1R 2歳未勝利 1200m 10頭","distance":1200,"field_size":10},
            {"url":"two","text":"2R 2歳未勝利 1200m 10頭","distance":1200,"field_size":10}]
        run={"date":"2026-10-29","track":"大井","race_name":"存在しない競走名","distance":1200}
        self.assertIsNone(client.resolve_result_url(run))

    def test_transfer_horse_search_includes_all_venues_and_retired_records(self):
        from urllib.parse import parse_qs, urlparse
        client=NARClient(cache_dir="/tmp/oi-stage2-test-cache")
        html=BeautifulSoup('<table><tr><td>2024</td><td>牡2</td><td>大井</td><td><a href="/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode=30000000001">転入馬テスト</a></td></tr></table>',"html.parser")
        seen=[]
        client.soup=lambda url: (seen.append(url) or html)
        profile=client.horse_profile_url("転入馬テスト","2026-12-01","牡2","大井")
        self.assertIn("HorseMarkInfo",profile)
        params=parse_qs(urlparse(seen[0]).query)
        self.assertEqual(params["k_activeCode"],["-1"])
        self.assertNotIn("k_horsebelong",params)  # omitted means nationwide on the NAR site
        self.assertEqual(params["k_birthYear"],["2024"])
    def test_pasted_history_extracts_venue_race_and_distance(self):
        runs=_extract_runs("2026/12/01 大井 1R 1600m C3 2着 2026/11/20 浦和 4R 1400m C2 3着")
        self.assertEqual([(x["track"],x["race_no"],x["distance"]) for x in runs],
                         [("大井",1,1600),("浦和",4,1400)])
        self.assertIn("k_babaCode=20",race_result_url(runs[0]))
        self.assertIn("k_babaCode=18",race_result_url(runs[1]))
    def test_nar_result_parser_reads_top_five_and_profile_links(self):
        html="""<table><tr><th>着順</th><th>枠</th><th>馬番</th><th>馬名</th><th>所属</th></tr>
        <tr><td>1</td><td>3</td><td>3</td><td><a href="/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode=30000000001">馬A</a></td><td>大井</td></tr>
        <tr><td>2</td><td>1</td><td>1</td><td><a href="/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode=30000000002">馬B</a></td><td>大井</td></tr>
        <tr><td>3</td><td>2</td><td>2</td><td><a href="/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode=30000000003">馬C</a></td><td>大井</td></tr>
        <tr><td>4</td><td>4</td><td>4</td><td><a href="/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode=30000000004">馬D</a></td><td>大井</td></tr>
        <tr><td>5</td><td>5</td><td>5</td><td><a href="/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode=30000000005">馬E</a></td><td>大井</td></tr></table>"""
        client=NARClient(cache_dir="/tmp/oi-stage2-test-cache")
        client.soup=lambda url: BeautifulSoup(html,"html.parser")
        result=client.race_result("https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?x=1")
        self.assertTrue(result["top5_complete"])
        self.assertEqual([x["horse_name"] for x in result["field"]],["馬A","馬B","馬C","馬D","馬E"])
        self.assertIn("k_lineageLoginCode=30000000001",result["field"][0]["profile_url"])
    def test_incomplete_followup_coverage_is_unknown(self):
        race={"field":[{"finish":i,"horse_name":str(i),"profile_url":str(i)} for i in range(1,6)]}
        profiles={"1":{"history":[{"date":"2026-11-10","finish":1}]},
                  "2":{"history":[{"date":"2026-11-10","finish":2}]}}
        out=grade_reference({"run":{"date":"2026-11-01"}},race,profiles)
        self.assertEqual(out["grade"],"評価材料不足")
    def test_incomplete_top_five_result_is_unknown(self):
        race={"field":[{"finish":i,"horse_name":str(i),"profile_url":str(i)} for i in range(1,5)]}
        out=grade_reference({"run":{"date":"2026-11-01"}},race,{})
        self.assertEqual(out["grade"],"評価材料不足")
        self.assertIn("4/5",out["coverage"])
    def test_missing_reference_is_unknown_not_low(self):
        out=grade_reference({"run":{"date":"2026-11-01"}},None,{})
        self.assertEqual(out["grade"],"評価材料不足")
        self.assertIsNone(out["score"])
    def test_single_standout_does_not_make_race_elite(self):
        race={"field":[{"finish":i,"horse_name":str(i),"profile_url":str(i)} for i in range(1,6)]}
        profiles={str(i):{"history":[{"date":"2026-11-10","finish":1 if i==1 else 12}]} for i in range(1,6)}
        out=grade_reference({"run":{"date":"2026-11-01"}},race,profiles)
        self.assertNotIn(out["grade"],("最上位","かなり高い"))
    def test_tab_separated_pasted_card(self):
        card=parse_pasted_card("馬番" + chr(9) + "馬名" + chr(9) + "過去走" + chr(10) + "1" + chr(9) + "テストホース" + chr(9) + "2026/12/01 大井 1R 2着 C3" + chr(10) + "2" + chr(9) + "別ホース" + chr(9) + "2026/11/30 大井 2R 1着 C3")
        self.assertEqual([x["horse_name"] for x in card["race"]["runners"]],["テストホース","別ホース"])
        self.assertEqual(card["race"]["runners"][0]["past_runs"][0]["finish"],2)


    def test_horse_profile_search_uses_exact_name_and_birth_year(self):
        client=NARClient(cache_dir="/tmp/oi-stage2-test-cache")
        html="""<table>
        <tr><td>1</td><td><a href="/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode=30000000001">ファインデイ</a></td><td>牝5</td><td>2021</td><td>大井</td></tr>
        <tr><td>2</td><td><a href="/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode=30000000002">ファインデイ</a></td><td>牝8</td><td>2018</td><td>大井</td></tr>
        </table>"""
        seen=[]
        def fake_soup(url):
            seen.append(url)
            return BeautifulSoup(html,"html.parser")
        client.soup=fake_soup
        url=client.horse_profile_url("ファインデイ","2026-12-01","牝5","大井")
        self.assertTrue(url.endswith("k_lineageLoginCode=30000000001"))
        self.assertIn("k_birthYear=2021",seen[0])
        self.assertIn("k_horseName=",seen[0])

    def test_pipeline_resolves_missing_top_five_profile_links(self):
        class FakeClient:
            def resolve_result_url(self,run): return run.get("result_url")
            def race_result(self,url):
                return {"field":[{"finish":i,"horse_name":f"馬{i}",
                                  "profile_url":"https://www.keiba.go.jp/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode=30000000001" if i==1 else None,
                                  "sex_age":"牡5","affiliation":"大井"} for i in range(1,6)]}
            def horse_profile_url(self,name,race_date,sex_age,affiliation):
                return f"https://www.keiba.go.jp/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode={name}"
            def horse_profile(self,url):
                return {"history":[{"date":"2026-11-01","finish":1,"raw_cells":["2026/11/01","大井","1","C2"]},
                                   {"date":"2026-11-15","finish":2,"raw_cells":["2026/11/15","大井","1","C1"]}]}
        card={"race":{"race_date":"2026-12-01","runners":[{"horse_number":1,"horse_name":"対象馬",
              "past_runs":[{"date":"2026-11-01","track":"大井","race_no":1,"race_name":"C2",
                            "result_url":"https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_babaCode=20&k_raceDate=2026%2F11%2F01&k_raceNo=1"}]}]}}
        result=run_pipeline(card,FakeClient(),date(2026,12,1))
        self.assertEqual(result["profile_count"],5)
        self.assertEqual(len(result["reference_races"][0]["top5_followup"]),5)
        self.assertTrue(all(x["followup_status"]=="verified" for x in result["reference_races"][0]["top5_followup"]))

    def test_grade_reports_confirmed_no_followup_separately(self):
        race={"field":[{"finish":i,"horse_name":str(i),"profile_url":str(i)} for i in range(1,6)]}
        profiles={"1":{"history":[{"date":"2026-11-10","finish":1}]},
                  "2":{"history":[{"date":"2026-11-01","finish":2}]},
                  "3":{"history":[{"date":"2026-11-01","finish":3}]},
                  "4":{"history":[{"date":"2026-11-01","finish":4}]},
                  "5":{"history":[{"date":"2026-11-01","finish":5}]}}
        out=grade_reference({"run":{"date":"2026-11-01"}},race,profiles)
        self.assertIn("後続出走なし4頭",out["coverage"])
        self.assertIn("採点対象3頭未満",out["coverage"])


    def test_cli_accepts_rakuten_url(self):
        import tempfile
        from unittest.mock import patch
        card={"race":{"track":"大井","race_date":"2026-12-28","race_no":1,
                      "runners":[{"horse_number":1,"horse_name":"テスト馬","past_runs":[]}]}}
        report={"race":card["race"],"reference_race_count":0,"reference_races_researched":0,
                "profile_count":0,"failures":[],"status":"complete","assessment_status":"complete",
                "all_runner_table":[{"horse_number":1,"horse_name":"テスト馬",
                    "past_runs":[{"race":None},{"race":None},{"race":None},{"race":None}]}],
                "reference_races":[]}
        with tempfile.TemporaryDirectory() as tmp:
            argv=["oi-stage2","--rakuten-url",
                  "https://keiba.rakuten.co.jp/race_card/list/RACEID/202612282000000001",
                  "--json-out",tmp+"/out.json","--md-out",tmp+"/out.md"]
            with patch("sys.argv",argv), \
                 patch("oi_stage2.pipeline.fetch_rakuten_card",return_value=card) as fetch, \
                 patch("oi_stage2.pipeline.run_pipeline",return_value=report):
                main()
                fetch.assert_called_once_with(argv[2])
            from pathlib import Path
            self.assertTrue(Path(tmp+"/out.json").exists())
            self.assertTrue(Path(tmp+"/out.md").exists())


    def test_grade_marks_incomplete_profile_coverage_as_partial(self):
        race={"field":[{"finish":i,"horse_name":str(i),"profile_url":str(i)} for i in range(1,6)]}
        profiles={str(i):{"history":[{"date":"2026-11-10","finish":1}]} for i in range(1,4)}
        out=grade_reference({"run":{"date":"2026-11-01"}},race,profiles)
        self.assertIsNotNone(out["score"])
        self.assertFalse(out["coverage_complete"])
        self.assertIn("プロフィール等未確認2頭",out["coverage"])


    def test_pipeline_rejects_non_oi_racecards(self):
        class NeverCalled:
            def resolve_result_url(self,run): raise AssertionError("must reject before data access")
        card={"race":{"track":"川崎","runners":[]}}
        with self.assertRaisesRegex(ValueError,"大井専用"):
            run_pipeline(card,NeverCalled())


    def test_official_dnf_is_counted_as_a_real_poor_result(self):
        self.assertEqual(_result_points({"finish":None,"raw_cells":["2026/11/17","大井","1","C3","中止"]}),0)

    def test_withdrawal_is_not_counted_as_a_subsequent_start(self):
        race={"field":[{"finish":i,"horse_name":str(i),"profile_url":str(i)} for i in range(1,6)]}
        profiles={str(i):{"history":[{"date":"2026-11-10","finish":None,
                  "raw_cells":["2026/11/10","大井","1","C3","取消"]}]} for i in range(1,6)}
        out=grade_reference({"run":{"date":"2026-11-01"}},race,profiles)
        self.assertEqual(out["evidence"][0]["later_starts_found"],0)
        self.assertIn("後続出走なし5頭",out["coverage"])

    def test_rakuten_url_generation_supports_all_twelve_race_numbers(self):
        urls=[rakuten_card_url({"race_date":"2026-12-28","track":"大井","race_no":n,
                                "race_id_prefix":"20151403"}) for n in range(1,13)]
        self.assertEqual(len(set(urls)),12)
        self.assertTrue(all(url.endswith(f"2026122820151403{n:02d}") for n,url in enumerate(urls,1)))
        self.assertIsNone(rakuten_card_url({"race_date":"2026-12-28","track":"大井","race_no":2}))


    def test_pipeline_reuses_unique_profile_link_across_reference_races(self):
        class FakeClient:
            def __init__(self):
                self.lookups=[]
            def resolve_result_url(self,run): return run.get("result_url")
            def race_result(self,url):
                common_url=("https://www.keiba.go.jp/KeibaWeb/DataRoom/HorseMarkInfo?"
                            "k_lineageLoginCode=30000000009")
                field=[]
                for i,name in enumerate(("対象馬","共有馬","相手C","相手D","相手E"),1):
                    field.append({"finish":i,"horse_name":name,
                                  "profile_url":common_url if name=="共有馬" and "raceNo=1" in url else None,
                                  "sex_age":"牡5","affiliation":"大井"})
                return {"field":field,"top5_complete":True}
            def horse_profile_url(self,name,race_date,sex_age,affiliation):
                self.lookups.append(name)
                return "https://www.keiba.go.jp/KeibaWeb/DataRoom/HorseMarkInfo?horse="+name
            def horse_profile(self,url):
                return {"history":[{"date":"2026-11-20","finish":2,
                                    "raw_cells":["2026/11/20","大井","1","C1"]}]}
        client=FakeClient()
        card={"race":{"track":"大井","race_date":"2026-12-01","runners":[
            {"horse_number":1,"horse_name":"対象馬","past_runs":[
                {"date":"2026-11-01","track":"大井","race_no":1,"race_name":"C2",
                 "result_url":"https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?raceNo=1"},
                {"date":"2026-11-02","track":"大井","race_no":2,"race_name":"C2",
                 "result_url":"https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?raceNo=2"}]}]}}
        result=run_pipeline(card,client,date(2026,12,1))
        self.assertNotIn("共有馬",client.lookups)
        self.assertEqual(result["profile_count"],5)
        self.assertEqual(len(result["reference_races"]),2)


    def test_nar_result_parser_accepts_compact_td_headers_and_four_column_rows(self):
        rows=[]
        for i in range(1,6):
            rows.append(
                f'<tr><td>{i}</td><td>{i}</td><td><a href="/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode=3000000000{i}">門別馬{i}</a></td><td>門別</td></tr>'
            )
        html='<table><tr><td>着順</td><td>馬番</td><td>馬名</td><td>所属</td></tr>'+''.join(rows)+'</table>'
        client=NARClient(cache_dir="/tmp/oi-stage2-test-cache")
        client.soup=lambda url: BeautifulSoup(html,"html.parser")
        result=client.race_result("https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_babaCode=6")
        self.assertTrue(result["top5_complete"])
        self.assertEqual([x["horse_name"] for x in result["field"]],
                         ["門別馬1","門別馬2","門別馬3","門別馬4","門別馬5"])
        self.assertTrue(all(x["profile_url"] for x in result["field"]))


    def test_mombetsu_uses_official_nar_baba_code_36(self):
        run={"date":"2026-11-12","track":"門別","race_no":7}
        self.assertIn("k_babaCode=36",race_result_url(run))
        client=NARClient(cache_dir="/tmp/oi-stage2-test-cache")
        seen=[]
        client.soup=lambda url: (seen.append(url) or BeautifulSoup(
            '<table><tr><td><a href="/KeibaWeb/TodayRaceInfo/RaceMarkTable?k_babaCode=36&k_raceDate=2026%2F11%2F12&k_raceNo=7">7R</a></td></tr></table>',
            "html.parser"))
        client.race_list(run)
        self.assertIn("k_babaCode=36",seen[0])

    def test_horse_profile_url_accepts_nationwide_search_redirect(self):
        client=NARClient(cache_dir="/tmp/oi-stage2-test-cache")
        profile_url="https://www.keiba.go.jp/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode=30000000001"
        def fake_soup(url):
            client._local.last_url=profile_url
            return BeautifulSoup("<html><title>地方競馬 データ情報</title></html>","html.parser")
        client.soup=fake_soup
        self.assertEqual(client.horse_profile_url("転入馬テスト","2026-12-01"),profile_url)

    def test_horse_profile_uses_header_finish_column_not_time_column(self):
        headers=["年月日","競馬場","R","競走名","格組","距離","天候","馬場","頭数","枠","馬番","人気","着順","タイム","着差","上3F","馬体重","騎手"]
        values=["2026/11/12","門別","7","ビアパーティー","C3","1200","雨","稍重","13","8","12","2","2","1:15.9","0.8","39.7","502","小野楓"]
        html="<table><tr>"+ "".join(f"<th>{x}</th>" for x in headers)+"</tr><tr>"+ "".join(f"<td>{x}</td>" for x in values)+"</tr></table>"
        client=NARClient(cache_dir="/tmp/oi-stage2-test-cache")
        client.soup=lambda url: BeautifulSoup(html,"html.parser")
        profile=client.horse_profile("https://www.keiba.go.jp/KeibaWeb/DataRoom/HorseMarkInfo?k_lineageLoginCode=30000000001")
        self.assertEqual(len(profile["history"]),1)
        self.assertEqual(profile["history"][0]["finish"],2)
        self.assertEqual(profile["history"][0]["track"],"門別")
        self.assertEqual(profile["history"][0]["race_no"],7)
        self.assertEqual(profile["history"][0]["distance"],1200)

if __name__=="__main__": unittest.main()
