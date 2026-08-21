from __future__ import annotations

import unittest

from pipelines.run_workflow import WORKFLOW_STEPS, select_steps, workflow_paths


class WorkflowRunnerTests(unittest.TestCase):
    def test_default_step_selection_uses_complete_order(self) -> None:
        self.assertEqual(select_steps(None, None), WORKFLOW_STEPS)

    def test_from_and_to_steps_are_inclusive(self) -> None:
        self.assertEqual(
            select_steps("radiometric_masking", "mosaicking"),
            ["radiometric_masking", "topographic_correction", "mosaicking"],
        )

    def test_reverse_step_range_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            select_steps("feature_extraction", "catalogue")

    def test_output_root_controls_conventional_stage_paths(self) -> None:
        paths = workflow_paths({"paths": {"output_root": "tests/output/example"}})
        self.assertEqual(paths["scene_catalogue"].name, "catalogue_scenes.csv")
        self.assertIn("tests/output/example", str(paths["feature_dir"]))


if __name__ == "__main__":
    unittest.main()
