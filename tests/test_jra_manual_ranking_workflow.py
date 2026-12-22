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
        self.assertNotIn("\\n        if:", base_block)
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


if __name__ == "__main__":
    unittest.main()
