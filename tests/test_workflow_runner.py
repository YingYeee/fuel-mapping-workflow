from __future__ import annotations

import unittest
from types import SimpleNamespace

import yaml

from fuel_mapping.utils.paths import PROJECT_ROOT
from pipelines.run_workflow import WORKFLOW_STEPS, select_steps, step_commands, workflow_paths


class WorkflowRunnerTests(unittest.TestCase):
    def test_default_step_selection_uses_complete_order(self) -> None:
        self.assertEqual(select_steps(None, None), WORKFLOW_STEPS)
        args = SimpleNamespace(scene_id=None, limit=None, overwrite=False)
        paths = workflow_paths({})
        cases = (
            ({}, 2),
            ({"feature_extraction": {"min_observations": 1}}, 1),
            ({"feature_extraction": {"min_observations": 3}}, 3),
        )
        for settings, expected in cases:
            command = step_commands("feature_extraction", paths, settings, args)[0]
            self.assertEqual(command[command.index("--min-observations") + 1], str(expected))

    def test_run_outputs_are_isolated(self) -> None:
        outputs = PROJECT_ROOT / "data" / "outputs"
        self.assertEqual(workflow_paths({})["output_root"], outputs / "default")
        for config, run in (("project", "default"), ("demo", "demo"), ("nine_scenes_land", "nine_scenes")):
            with self.subTest(config=config):
                path = PROJECT_ROOT / "configs" / f"{config}.yml"
                paths = workflow_paths(yaml.safe_load(path.read_text()))
                self.assertEqual(paths["output_root"], outputs / run)
                self.assertEqual(paths["scene_catalogue"], outputs / run / "catalogues/catalogue_scenes.csv")
                self.assertEqual(paths["feature_dir"], outputs / run / "processed/planet/features")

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
