import unittest
from datetime import date
from oi_stage2.pipeline import build_reference_index, grade_reference, parse_pasted_card

class OiStage2Tests(unittest.TestCase):
    def test_json_parser_limits_history_to_four(self):
        raw='{"race":{"track":"大井","race_date":"2026-12-28","runners":[{"horse_number":1,"horse_name":"馬A","past_runs":['+','.join('{"date":"2026-12-%02d","finish":%d}'%(20-i,i+1) for i in range(5))+']},{"horse_number":2,"horse_name":"馬B","past_runs":[]}]}}'
        card=parse_pasted_card(raw)
        self.assertEqual(len(card["race"]["runners"]),2)
        self.assertEqual(len(card["race"]["runners"][0]["past_runs"]),4)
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

if __name__=="__main__": unittest.main()
