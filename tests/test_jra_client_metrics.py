import sys
import unittest
from unittest.mock import MagicMock
from tempfile import TemporaryDirectory
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from jra_client import JRAClient, parse_corner_order, parse_race_metrics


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

    def test_meeting_menu_cname_uses_official_post_navigation(self):
        with TemporaryDirectory() as cache:
            client = JRAClient(delay_seconds=0, cache_dir=cache)
            response = MagicMock()
            response.text = "<html><body>JRA selector</body></html>"
            response.raise_for_status.return_value = None
            client.session.post = MagicMock(return_value=response)
            page = client.post_cname("sw01drl10062026050620261220/4B")
            client.session.post.assert_called_once_with(
                "https://sp.jra.jp/JRADB/accessD.html",
                data={"CNAME": "sw01drl10062026050620261220/4B"},
                timeout=(10, 25),
            )
            self.assertIn("JRA selector", page.get_text())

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
