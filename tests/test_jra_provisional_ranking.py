import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import jra_provisional_ranking as ranking

class ProvisionalRankingTests(unittest.TestCase):
    def test_gap_parser(self):
        self.assertAlmostEqual(ranking.gap_lengths("1:34.5 (クビ) / 34.0"),0.15)
        self.assertAlmostEqual(ranking.gap_lengths("1:34.5 (１ 1/2) / 34.0"),0.3)
        self.assertIsNone(ranking.gap_lengths("1:34.5"))

    def test_run_score_uses_field_size_and_opponent_level(self):
        race={"race_summary":"ローズS GⅡ","runners":[
          {"finish":"1"},{"finish":"2"},{"finish":"3"},{"finish":"4"}]}
        winner={"finish":"1","result_detail":"1:46.0 (クビ) / 34.0"}
        fourth={"finish":"4","result_detail":"1:46.5 (１ 1/2) / 34.5"}
        win_score,_=ranking.score_past_run(winner,race,72.0)
        fourth_score,_=ranking.score_past_run(fourth,race,72.0)
        self.assertGreater(win_score,fourth_score)

    def test_missing_data_is_explicit(self):
        race={"race_summary":"1勝クラス","runners":[{"finish":"1"},{"finish":"2"}]}
        score,evidence=ranking.score_past_run({"finish":"1","result_detail":"1:34.0"},race,50)
        self.assertTrue(evidence["missing_evidence"])
        self.assertGreaterEqual(score,0)
        self.assertLessEqual(score,100)

if __name__=="__main__": unittest.main()
