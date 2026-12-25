import unittest
from pathlib import Path


class ManualRankingWorkflowTests(unittest.TestCase):
    def workflow(self):
        return (
            Path(__file__).resolve().parents[1]
            / ".github" / "workflows" / "jra-manual-ranking.yml"
        ).read_text(encoding="utf-8")

    def test_base_ranking_is_built_before_workout_enrichment_and_reused(self):
        workflow = self.workflow()
        base = workflow.index("- name: Build reusable base ability ranking before workout finalization")
        enrich = workflow.index("- name: Enrich supplied workout partners from base ability")
        score = workflow.index("- name: Score supplied workout observations")
        final = workflow.index("- name: Build final provisional ability ranking")
        self.assertLess(base, enrich)
        self.assertLess(enrich, score)
        self.assertLess(score, final)
        base_block = workflow[base:enrich]
        final_block = workflow[final:workflow.index("- name: Build independent qualitative Stage 2", final)]
        self.assertIn("if: steps.mode.outputs.ranking_only != 'true'", base_block)
        self.assertIn("jra_base_provisional_ranking.json", base_block)
        self.assertIn("--base-ranking jra_base_provisional_ranking.json", final_block)
        self.assertNotIn("--workouts", final_block)
        self.assertNotIn("--opponents", base_block + final_block)


    def test_stage2_is_independent_of_stage1_and_runs_before_analysis_packet(self):
        workflow = self.workflow()
        stage1 = workflow.index("- name: Build final provisional ability ranking")
        stage2 = workflow.index("- name: Build independent qualitative Stage 2 opponent-level table")
        packet = workflow.index("- name: Prepare independent 12-stage analysis packet")
        self.assertLess(stage1, stage2)
        self.assertLess(stage2, packet)
        self.assertNotIn("Reuse exact Stage 1 base ranking in ranking-only mode", workflow)
        stage2_block = workflow[stage2:packet]
        self.assertIn("scripts/jra_qualitative_opponent_levels.py", stage2_block)
        self.assertIn("--source jra_week_data.json", stage2_block)
        self.assertNotIn("--ranking jra_provisional_ranking.json", stage2_block)
        self.assertIn("--opponent-data jra_opponent_data.json", stage2_block)
        self.assertNotIn("workflow_dispatch", stage2_block)
        self.assertNotIn("repository_dispatch", stage2_block)
        self.assertIn("Publish independent Stage 2 opponent levels", workflow)

    def test_legacy_numeric_opponent_ranking_and_old_oakes_pipeline_are_not_invoked(self):
        workflow = self.workflow()
        for forbidden in (
            "jra_opponent_scoring.py",
            "jra_opponent_scored.json",
            "new_oakes_ai.py",
            "new_oakes_ai_assistant_handoff.py",
            "jra_classic_prediction.py",
            "jra_probability_calibration.py",
            "jra_prediction_snapshot.py",
            "jra_probability_backtest.py",
        ):
            self.assertNotIn(forbidden, workflow)
        self.assertIn("legacy_opponent_numeric_ranking_used", workflow)
        self.assertIn("legacy_new_oakes_ai_invoked", workflow)

    def test_workout_steps_remain_optional_and_independent_from_stage1_score(self):
        workflow = self.workflow()
        enrich = workflow.index("- name: Enrich supplied workout partners from base ability")
        score = workflow.index("- name: Score supplied workout observations")
        self.assertIn("hashFiles('jra_workout_observations_selected.json') != ''",
                      workflow[enrich:score])
        final_start = workflow.index("- name: Build final provisional ability ranking")
        final_end = workflow.index("- name: Prepare independent 12-stage analysis packet", final_start)
        stage1_block = workflow[final_start:final_end]
        self.assertNotIn("--workouts", stage1_block)
        self.assertIn("jra_merged_workouts.json", workflow)

    def test_manual_workflow_is_free_only_and_has_no_openai_api_dependency(self):
        root = Path(__file__).resolve().parents[1]
        workflow = self.workflow()
        requirements = (root / "requirements.txt").read_text(encoding="utf-8").lower()
        self.assertNotIn("OPENAI_API_KEY", workflow)
        self.assertNotIn("openai", workflow.lower())
        self.assertNotIn("openai", requirements)

    def test_stage1_ranking_timer_and_publish_are_independent_method_only(self):
        workflow = self.workflow()
        self.assertIn("JRA_EVENT_TIMESTAMP", workflow)
        self.assertIn('"target_seconds": 156', workflow)
        self.assertIn("independent_prediction_method", workflow)
        self.assertIn("Publish independent Stage 1 ranking", workflow)
        self.assertIn("data/independent_provisional_ranking.json", workflow)
        self.assertNotIn("ChatGPT handoff", workflow)


if __name__ == "__main__":
    unittest.main()
