import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "windows"))
import jvlink_workout_export as exporter


class JVLinkWorkoutExportTests(unittest.TestCase):
    def test_se_record_maps_target_horse_id_and_name(self):
        raw = bytearray(555)
        raw[0:2] = b"SE"
        raw[11:15] = b"2026"
        raw[15:19] = b"1227"
        raw[19:21] = b"06"
        raw[25:27] = b"09"
        raw[28:30] = b"03"
        raw[30:40] = b"2023101234"
        raw[40:76] = "テストホース".encode("cp932").ljust(36, b" ")
        row = exporter.parse_se_record(bytes(raw))
        self.assertEqual(row["date"], "20261227")
        self.assertEqual(row["venue_code"], "06")
        self.assertEqual(row["race_number"], 9)
        self.assertEqual(row["horse_number"], 3)
        self.assertEqual(row["horse_id"], "2023101234")
        self.assertEqual(row["horse_name"], "テストホース")

    def test_hc_record_extracts_slope_lap_times(self):
        raw = bytearray(60)
        raw[0:2] = b"HC"
        raw[2:3] = b"1"
        raw[11:12] = b"0"
        raw[12:20] = b"20261224"
        raw[20:24] = b"0630"
        raw[24:34] = b"2023101234"
        raw[34:38] = b"0500"
        raw[41:45] = b"0380"
        raw[48:52] = b"0250"
        raw[55:58] = b"125"
        row = exporter.parse_hc_record(bytes(raw))
        self.assertEqual(row["center"], "美浦")
        self.assertEqual(row["course"], "坂路")
        self.assertEqual(row["total_4f_seconds"], 50.0)
        self.assertEqual(row["total_3f_seconds"], 38.0)
        self.assertEqual(row["total_2f_seconds"], 25.0)
        self.assertEqual(row["last_1f_seconds"], 12.5)

    def test_wc_record_extracts_wood_course_and_lap_times(self):
        raw = bytearray(105)
        raw[0:2] = b"WC"
        raw[2:3] = b"1"
        raw[11:12] = b"1"
        raw[12:20] = b"20261224"
        raw[20:24] = b"0645"
        raw[24:34] = b"2023101234"
        raw[34:35] = b"0"
        raw[35:36] = b"1"
        raw[79:83] = b"0520"
        raw[86:90] = b"0390"
        raw[93:97] = b"0260"
        raw[100:103] = b"128"
        row = exporter.parse_wc_record(bytes(raw))
        self.assertEqual(row["center"], "栗東")
        self.assertEqual(row["course"], "ウッドA")
        self.assertEqual(row["direction"], "左")
        self.assertEqual(row["total_4f_seconds"], 52.0)
        self.assertEqual(row["total_3f_seconds"], 39.0)
        self.assertEqual(row["total_2f_seconds"], 26.0)
        self.assertEqual(row["last_1f_seconds"], 12.8)

    def test_deleted_records_are_ignored(self):
        raw = bytearray(60)
        raw[0:2] = b"HC"
        raw[2:3] = b"0"
        self.assertIsNone(exporter.parse_hc_record(bytes(raw)))


if __name__ == "__main__":
    unittest.main()
