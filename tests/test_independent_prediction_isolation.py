import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import jra_classification


class IndependentPredictionIsolationTests(unittest.TestCase):
    def test_stage1_has_no_legacy_numeric_opponent_dependency(self):
        source = (ROOT / "scripts" / "jra_provisional_ranking.py").read_text(encoding="utf-8")
        self.assertNotIn("jra_opponent_scoring", source)
        self.assertIn('p.add_argument("--opponents",default=None,help="Legacy compatibility only; ignored and never loaded")', source)
        self.assertNotIn("strength_score", source)
        self.assertIn("opponent_level_average", source)  # legacy cached fields are explicitly stripped
        self.assertIn("obsolete_key", source)
        self.assertIn("jra_classification as classification", source)

    def test_classification_helper_contains_no_opponent_scoring(self):
        source = (ROOT / "scripts" / "jra_classification.py").read_text(encoding="utf-8")
        self.assertIn("def class_tier", source)
        self.assertNotIn("strength_score", source)
        self.assertNotIn("score_reference_race", source)
        self.assertNotIn("opponent_level_average", source)

    def test_manual_workflow_does_not_run_legacy_predictors(self):
        workflow = (ROOT / ".github" / "workflows" / "jra-manual-ranking.yml").read_text(encoding="utf-8")
        for legacy in (
            "jra_opponent_scoring.py",
            "jra_opponent_scored.json",
            "new_oakes_ai.py",
            "jra_classic_prediction.py",
            "jra_probability_calibration.py",
        ):
            self.assertNotIn(legacy, workflow)
        self.assertIn("independent_prediction_method", workflow)
        self.assertIn("jra_provisional_ranking.json", workflow)
        self.assertIn("independent_prediction_handoff.py", workflow)
        self.assertIn("independent_prediction_packet.json", workflow)

    def test_canonical_spec_uses_qualitative_opponent_levels_only(self):
        spec = (ROOT / "docs" / "INDEPENDENT_PREDICTION_METHOD_2026-12-24.md").read_text(encoding="utf-8")
        for label in ("最上位", "かなり高い", "高い", "標準", "低い", "とても低い", "評価材料不足"):
            self.assertIn(label, spec)
        self.assertIn("点数、平均値、最高値、順位、数値ランキングは作らない", spec)
        self.assertIn("過去対戦レベルの数値・順位・平均・最高は能力点に一切反映しない", spec)

    def test_independent_stage2_workflow_has_repeatable_trigger_and_bounded_top_five_tracking(self):
        workflow = (ROOT / ".github" / "workflows" / "independent-stage2.yml").read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("data/stage2_requests/*.json", workflow)
        self.assertIn("diff-filter=A", workflow)
        self.assertIn("REQUEST_FILE", workflow)
        self.assertNotIn('Path("data/stage2_request.json")', workflow)
        self.assertIn("request_id", workflow)
        self.assertIn("for attempt in 1 2 3", workflow)  # target/history collection retry
        self.assertIn("timeout-minutes: 40", workflow)
        self.assertIn("Track reference races and top-five follow-ups", workflow)
        self.assertIn("timeout --signal=TERM --kill-after=15s 15m", workflow)
        self.assertNotIn("timeout --signal=TERM --kill-after=15s 10m", workflow)
        self.assertIn("PASS_WITH_EVIDENCE_GAPS", workflow)
        self.assertIn("actions/cache/restore@v4", workflow)
        self.assertIn("actions/cache/save@v4", workflow)
        self.assertIn("if: always() && steps.jra-cache-restore.outcome == 'success' && steps.jra-cache-restore.outputs.cache-hit != 'true'", workflow)
        self.assertNotIn("save-always: true", workflow)
        self.assertIn("top5_followup", workflow)
        self.assertIn("jra_profile_history_verified", workflow)
        self.assertIn('re.search(r"\\d+", str(value or ""))', workflow)
        self.assertNotIn('re.search(r"\\\\d+", str(value or ""))', workflow)
        self.assertNotIn("jra-manual-ranking.yml", workflow)

    def test_class_tier_mapping_is_preserved_for_past_run_class_dimension(self):
        for summary, expected in (
            ("G1", "G1"),
            ("G2", "G2"),
            ("G3", "G3"),
            ("3勝クラス", "3WIN"),
            ("2勝クラス", "2WIN"),
            ("1勝クラス", "1WIN"),
            ("未勝利", "MAIDEN"),
            ("新馬", "DEBUT"),
        ):
            self.assertEqual(jra_classification.class_tier(summary), expected)


if __name__ == "__main__":
    unittest.main()
