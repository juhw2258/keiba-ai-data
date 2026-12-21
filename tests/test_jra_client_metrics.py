import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from jra_client import parse_corner_order, parse_race_metrics


class JRARaceMetricsTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
