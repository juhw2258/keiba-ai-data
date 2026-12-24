import unittest
from pathlib import Path


class ManualRankingWorkflowTests(unittest.TestCase):
    def test_base_ranking_is_built_unconditionally_before_workout_enrichment(self):
        workflow = (
            Path(__file__).resolve().parents[1]
            / ".github" / "workflows" / "jra-manual-ranking.yml"
        ).read_text(encoding="utf-8")
        base = workflow.index(
            "- name: Build reusable base ability ranking before workout finalization"
        )
        enrich = workflow.index(
            "- name: Enrich supplied workout partners from base ability"
        )
        score = workflow.index(
            "- name: Score supplied workout observations"
        )
        final = workflow.index(
            "- name: Build final provisional ability ranking"
        )
        base_block = workflow[base:enrich]
        final_block = workflow[final:]
        self.assertLess(base, enrich)
        self.assertLess(enrich, score)
        self.assertLess(score, final)
        self.assertNotIn("if:", base_block)
        self.assertIn("jra_base_provisional_ranking.json", base_block)
        self.assertIn("--base-ranking jra_base_provisional_ranking.json", final_block)
        self.assertIn("if [ -f jra_base_provisional_ranking.json ]; then", final_block)

    def test_workout_steps_remain_optional_without_disabling_base_reuse(self):
        workflow = (
            Path(__file__).resolve().parents[1]
            / ".github" / "workflows" / "jra-manual-ranking.yml"
        ).read_text(encoding="utf-8")
        enrich = workflow.index(
            "- name: Enrich supplied workout partners from base ability"
        )
        score = workflow.index(
            "- name: Score supplied workout observations"
        )
        self.assertIn("steps.mode.outputs.ranking_only != 'true' && hashFiles('jra_workout_observations_selected.json') != ''",
                      workflow[enrich:score])
        self.assertIn("--base-ranking jra_base_provisional_ranking.json", workflow)


    def test_manual_workflow_is_free_only_and_has_no_openai_api_dependency(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / ".github" / "workflows" / "jra-manual-ranking.yml").read_text(encoding="utf-8")
        requirements = (root / "requirements.txt").read_text(encoding="utf-8").lower()
        self.assertNotIn("OPENAI_API_KEY", workflow)
        self.assertNotIn("openai", workflow.lower())
        self.assertNotIn("openai", requirements)
        self.assertFalse((root / "scripts" / "openai_assistant_decisions.py").exists())
        self.assertFalse((root / "scripts" / "openai_api_smoke_test.py").exists())


    def test_paste_hot_path_prefers_warmed_cache_and_avoids_background_work(self):
        workflow = (
            Path(__file__).resolve().parents[1]
            / ".github" / "workflows" / "jra-manual-ranking.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("jra-pages-${{ runner.os }}-all-race-", workflow)
        self.assertIn("jra-pages-${{ runner.os }}-manual-", workflow)
        self.assertIn("JRA_EVENT_TIMESTAMP: ${{ github.event.head_commit.timestamp || '' }}", workflow)
        self.assertIn("JRA_PIPELINE_START_SOURCE={source}", workflow)
        self.assertIn("cancel-in-progress: false", workflow)
        for step_name in (
            "Create immutable pre-race snapshot",
            "Collect outcomes for previously saved snapshots",
            "Fit chronological probability calibration when sample threshold is met",
            "Persist prediction calibration history",
        ):
            start = workflow.index(f"- name: {step_name}")
            block = workflow[start:workflow.find("\n      - name:", start + 1)]
            self.assertIn("github.event_name != 'push'", block)

    def test_manual_pipeline_uses_156_second_target_and_keeps_120_compatibility(self):
        workflow = (
            Path(__file__).resolve().parents[1]
            / ".github" / "workflows" / "jra-manual-ranking.yml"
        ).read_text(encoding="utf-8")
        self.assertIn('"target_seconds": 156', workflow)
        self.assertIn('"machine_handoff_within_156_seconds"', workflow)
        self.assertIn('"machine_handoff_within_120_seconds"', workflow)
        self.assertIn("elapsed > 156", workflow)

    def test_chatgpt_handoff_records_the_paste_start_source(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "scripts" / "new_oakes_ai_assistant_handoff.py"
        ).read_text(encoding="utf-8")
        self.assertIn("JRA_PIPELINE_START_SOURCE", source)
        self.assertIn("os.environ.get(", source)


    def test_stage_one_receives_no_workout_file_and_stage_two_keeps_it_separate(self):
        workflow = (
            Path(__file__).resolve().parents[1]
            / ".github" / "workflows" / "jra-manual-ranking.yml"
        ).read_text(encoding="utf-8")
        final_start = workflow.index("- name: Build final provisional ability ranking")
        stage_two_start = workflow.index("- name: Run 新オークスAI stages 2-12")
        stage_one_block = workflow[final_start:stage_two_start]
        stage_two_block = workflow[stage_two_start:]
        self.assertNotIn("--workouts", stage_one_block)
        self.assertNotIn("WORKOUT_ARGS", stage_one_block)
        self.assertIn("PREDICTION_ARGS+=(--workouts jra_merged_workouts.json)", stage_two_block)
        self.assertIn("PREDICTION_ARGS+=(--workouts jra_workouts.json)", stage_two_block)
        self.assertIn("PREDICTION_ARGS+=(--workouts jra_manual_workouts.json)", stage_two_block)



if __name__ == "__main__":
    unittest.main()
