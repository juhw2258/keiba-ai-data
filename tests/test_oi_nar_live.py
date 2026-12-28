import os
import unittest

from oi_stage2.pipeline import NARClient

@unittest.skipUnless(os.getenv("OI_LIVE_TEST") == "1", "set OI_LIVE_TEST=1 to access NAR live pages")
class NARLiveSmokeTests(unittest.TestCase):
    def test_official_ooi_result_and_horse_profile(self):
        client=NARClient(cache_dir="/tmp/oi-stage2-live-cache",delay=0.8,timeout=25)
        url=("https://www.keiba.go.jp/KeibaWeb/TodayRaceInfo/RaceMarkTable?"
             "k_babaCode=20&k_raceDate=2026%2F07%2F20&k_raceNo=1")
        result=client.race_result(url)
        self.assertGreaterEqual(len(result["field"]),5)
        self.assertTrue(result["top5_complete"])
        profile_url=result["field"][0]["profile_url"]
        self.assertTrue(profile_url)
        profile=client.horse_profile(profile_url)
        self.assertGreater(len(profile["history"]),0)

if __name__=="__main__":
    unittest.main()
