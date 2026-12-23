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
        self.assertIn("if: hashFiles('jra_workout_observations_selected.json') != ''",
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


if __name__ == "__main__":
    unittest.main()
