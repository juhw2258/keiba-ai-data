import unittest
from oi_stage2.qualitative import assess, tier

class OiQualitativeAdapterTests(unittest.TestCase):
    def setUp(self):
        self.ref_date="2026-10-01"
        self.cutoff="2026-12-01"
        self.field=[{"finish":i,"horse_name":f"馬{i}","profile_url":f"p{i}"} for i in range(1,7)]
        self.profiles={}
        for i in range(1,7):
            self.profiles[f"p{i}"]={"history":[
                {"date":"2026-09-01","finish":1,"raw_cells":["2026/09/01","大井","1","C1","C1"]},
                {"date":"2026-10-20","finish":2,"raw_cells":["2026/10/20","大井","2","C1","C1"]},
                {"date":"2026-12-15","finish":1,"raw_cells":["2026/12/15","大井","3","C1","C1"]},
            ]}

    def test_assesses_runner_outside_top_five_and_returns_all_top_five_followups(self):
        out=assess({"run":{"date":self.ref_date},"field":self.field},
                   "馬6",{"finish":2,"raw":"2着 (0.1)"},self.profiles,self.cutoff)
        self.assertEqual(out["evidence_status"],"assessed")
        self.assertEqual(out["subject_finish"],6)
        self.assertEqual([x["finish"] for x in out["top5_followup"]],[1,2,3,4,5])
        self.assertTrue(all(x["followup_status"]=="verified" for x in out["top5_followup"]))
        self.assertIsNone(out["numeric_score"])

    def test_future_after_target_date_is_excluded(self):
        out=assess({"run":{"date":self.ref_date},"field":self.field},
                   "馬6",{"finish":6},self.profiles,"2026-11-01")
        self.assertTrue(all(not x["verified_next_starts"] or
                            all(x["date"] <= "2026-11-01" for x in x["verified_next_starts"])
                            for x in out["top5_followup"]))
        self.assertTrue(all(x["next_start_date"]=="2026-10-20" for x in out["top5_followup"]))

    def test_identity_mismatch_fails_closed(self):
        out=assess({"run":{"date":self.ref_date},"field":self.field},
                   "別の馬",{"finish":1},self.profiles,self.cutoff)
        self.assertEqual(out["grade"],"評価材料不足")
        self.assertEqual(out["evidence_status"],"identity_unverified")

    def test_nar_class_tiers_map_to_central_ordinal_evidence_bands(self):
        self.assertEqual(tier({"raw_cells":["2026/10/01","大井","1","A1"]}),"strong")
        self.assertEqual(tier({"raw_cells":["2026/10/01","大井","1","B2"]}),"strong")
        self.assertEqual(tier({"raw_cells":["2026/10/01","大井","1","C3"]}),"ordinary")
        self.assertEqual(tier({"raw_cells":["2026/10/01","大井","1","G3"]}),"elite")
        self.assertEqual(tier({"raw_cells":["2026/10/01","大井","1","JpnII"]}),"elite")\n        self.assertEqual(tier({"raw_cells":["2026/10/01","大井","1","S3"]}),"elite")
        self.assertEqual(tier({"raw_cells":["2026/10/01","大井","1","JpnI"]}),"elite")

if __name__=="__main__":
    unittest.main()
