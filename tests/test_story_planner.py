import unittest

from video_templates.core.story_planner import (
    build_story_plan,
    clean_narration,
    narration_metrics,
    text_alignment,
)


class StoryPlannerTests(unittest.TestCase):
    def _recipe(self):
        return {
            "name": "Migration story",
            "voiceover_speed": 1.0,
            "editorial": {
                "target_duration_seconds": 20,
                "hook": {"primary": "The hardest part came after landing."},
                "payoff": "The silence became space to rebuild my identity.",
            },
            "shots": [
                {
                    "file": "one.mp4",
                    "start": 0,
                    "end": 4,
                    "caption": "Arrival",
                    "voiceover": "The hardest part came after landing. [pause 500ms] Everything was quiet.",
                },
                {
                    "file": "two.mp4",
                    "start": 0,
                    "end": 5,
                    "caption": "Adjustment",
                    "voiceover": "The silence slowly became space to rebuild my identity.",
                },
            ],
        }

    def test_narration_metrics_remove_control_tokens_and_count_pauses(self):
        text = "Loughborough[[Luff-bruh]] felt quiet. [pause 500ms] Then it felt familiar."
        self.assertEqual(clean_narration(text), "Loughborough felt quiet.  Then it felt familiar.")
        metrics = narration_metrics(text)
        self.assertEqual(metrics["word_count"], 7)
        self.assertEqual(metrics["explicit_pause_seconds"], 0.5)

    def test_alignment_is_transparent_token_overlap(self):
        score = text_alignment("The hardest part came after landing", "After landing, the hardest part was silence")
        self.assertGreater(score, 0.4)
        self.assertEqual(text_alignment("", "anything"), 0.0)

    def test_build_plan_reports_timing_words_and_alignment(self):
        plan = build_story_plan(self._recipe())
        self.assertEqual(len(plan.beats), 2)
        self.assertGreater(plan.actual_word_count, 10)
        self.assertGreater(plan.hook_alignment, 0.5)
        self.assertGreater(plan.payoff_alignment, 0.3)
        self.assertEqual(plan.beats[0].role, "hook")

    def test_over_budget_plan_produces_actionable_warning(self):
        recipe = self._recipe()
        recipe["editorial"]["target_duration_seconds"] = 5
        plan = build_story_plan(recipe)
        self.assertTrue(any("over" in warning for warning in plan.warnings))
        self.assertTrue(any("approximately" in item for item in plan.recommendations))

    def test_photo_recipe_receives_visual_story_beats(self):
        recipe = self._recipe()
        recipe.pop("shots")
        recipe["photos"] = ["one.jpg", "two.jpg", "three.jpg", "four.jpg"]
        recipe["photo_duration"] = 1.0
        plan = build_story_plan(recipe)
        self.assertEqual(len(plan.beats), 4)
        self.assertEqual(plan.actual_word_count, 0)
        self.assertFalse(any("voiceover" in warning.casefold() for warning in plan.warnings))


if __name__ == "__main__":
    unittest.main()
