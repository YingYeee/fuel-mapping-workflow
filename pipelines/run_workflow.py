"""Run the Planet preprocessing and feature-extraction workflow in order."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import yaml

WORKFLOW_ROOT = Path(__file__).resolve().parents[1]

if str(WORKFLOW_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKFLOW_ROOT))

from fuel_mapping.utils.paths import DEFAULT_OUTPUT_ROOT

WORKFLOW_STEPS = [
    "catalogue",
    "validation",
    "radiometric_masking",
    "topographic_correction",
    "mosaicking",
    "temporal_composition",
    "feature_extraction",
]

SUMMARY_FIELDS = ["run_id", "step", "status", "command", "processing_seconds"]
LOGGER = logging.getLogger("fuel_mapping_workflow")


def resolve_path(value: str | Path) -> Path:
    """Resolve project configuration paths against the workflow root."""
    path = Path(value).expanduser()
    return path if path.is_absolute() else WORKFLOW_ROOT / path


def read_yaml(path: Path) -> dict:
    """Read one YAML configuration file."""
    with path.open(encoding="utf-8") as stream:
        return yaml.safe_load(stream) or {}



# Fixed method settings are declarations, not runtime algorithm switches.
FIXED_SETTINGS = {
    "radiometric": {"output_nodata": 0, "sr_scale_factor": 0.0001},
    "topographic": {"method": "scsc", "min_cos_i": 0.1736481777,
                    "slope_threshold_deg": 10, "max_correction_factor": 3.0},
    "same_date_mosaicking": {"output_nodata": 0, "overview_levels": [8]},
    "temporal_composition": {"method": "median", "input_nodata": 0,
                             "output_nodata": 0, "overview_levels": [8], "block_size": 512},
    "feature_extraction": {"output_nodata": -9999.0, "glcm_distance": 1,
                           "glcm_directions_deg": [0, 45, 90, 135], "overview_levels": [8]},
}
FEATURE_PARAMETERS = {
    "min_observations", "tile_size", "gray_levels", "nir_lower_percentile", "nir_upper_percentile",
    "glcm_window", "scgd_window", "allow_slow_fallback",
    "land_mask_layer", "land_mask_buffer_m", "land_mask_simplify_m",
}


def validate_processing_config(config: dict) -> None:
    if not isinstance(config, dict):
        raise ValueError("Processing configuration must be a mapping.")
    unknown = set(config) - {"fixed_settings", "feature_extraction"}
    if unknown:
        raise ValueError(f"Unknown processing sections {sorted(unknown)}. "
                         "Fixed declarations belong under fixed_settings; see configs/preprocessing.yml.")
    fixed = config.get("fixed_settings", {})
    if not isinstance(fixed, dict):
        raise ValueError("fixed_settings must be a mapping of fixed implementation settings.")
    for group, values in fixed.items():
        if group not in FIXED_SETTINGS or not isinstance(values, dict):
            raise ValueError(f"Unknown or invalid fixed_settings group: {group}")
        for key, value in values.items():
            if key not in FIXED_SETTINGS[group] or value != FIXED_SETTINGS[group][key]:
                raise ValueError(f"fixed_settings.{group}.{key} is not a runtime option. "
                                 "Restore the documented value; changing this method requires code changes.")
    feature = config.get("feature_extraction", {})
    if not isinstance(feature, dict) or set(feature) - FEATURE_PARAMETERS:
        raise ValueError("Unknown feature_extraction option; only documented runtime parameters are accepted.")
    for key in ("land_mask_buffer_m", "land_mask_simplify_m"):
        value = feature.get(key, 0.0)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"feature_extraction.{key} must be finite and >= 0 metres.")
    if "land_mask_layer" in feature and (not isinstance(feature["land_mask_layer"], str) or not feature["land_mask_layer"].strip()):
        raise ValueError("land_mask_layer must be a nonempty layer name.")


def load_configs(config_path: Path) -> tuple[dict, dict, Path | None]:
    """Load project paths and the optional processing-parameter file."""
    project_config = read_yaml(config_path)
    processing_value = project_config.get("processing_config")
    if processing_value:
        processing_path = resolve_path(processing_value)
    else:
        candidate = config_path.parent / "preprocessing.yml"
        processing_path = candidate if candidate.exists() else None
    processing_config = read_yaml(processing_path) if processing_path else {}
    validate_processing_config(processing_config)
    feature = processing_config.get("feature_extraction", {})
    if not project_config.get("paths", {}).get("land_mask") and (
        "land_mask_layer" in feature or feature.get("land_mask_buffer_m", 0) or feature.get("land_mask_simplify_m", 0)
    ):
        raise ValueError("Land mask settings require paths.land_mask in the project configuration.")
    return project_config, processing_config, processing_path


def workflow_paths(config: dict) -> dict[str, Path]:
    """Build the conventional inputs and outputs used by every stage."""
    configured = config.get("paths", {})
    output_root = resolve_path(configured.get("output_root", DEFAULT_OUTPUT_ROOT))
    catalogue_dir = output_root / "catalogues"
    intermediate_root = output_root / "intermediate"

    def configured_path(name: str, default: Path) -> Path:
        value = configured.get(name)
        return resolve_path(value) if value else default

    terrain_dir = configured_path("terrain_output_dir", intermediate_root / "dem")
    paths = {
        "output_root": output_root,
        "raw_planet_orders": configured_path(
            "raw_planet_orders", WORKFLOW_ROOT / "data" / "raw" / "planet" / "orders"
        ),
        "raw_dem": configured_path(
            "raw_dem", WORKFLOW_ROOT / "data" / "raw" / "dem" / "copernicus_glo30_sardinia_dsm.tif"
        ),
        "scene_catalogue": configured_path("scene_catalogue", catalogue_dir / "catalogue_scenes.csv"),
        "catalogue_metadata": configured_path("catalogue_metadata", catalogue_dir / "catalogue_metadata.json"),
        "validation_report": configured_path("validation_report", catalogue_dir / "validation_report.csv"),
        "terrain_dir": terrain_dir,
        "terrain_catalogue": configured_path("terrain_catalogue", catalogue_dir / "terrain_catalogue.csv"),
        "radiometric_dir": configured_path(
            "radiometric_output_dir", intermediate_root / "planet" / "01_radiometric_masked"
        ),
        "radiometric_catalogue": configured_path(
            "radiometric_catalogue", catalogue_dir / "radiometric_masked_catalogue.csv"
        ),
        "radiometric_summary": configured_path(
            "radiometric_summary", catalogue_dir / "radiometric_processing_summary.csv"
        ),
        "topographic_dir": configured_path(
            "topographic_output_dir", intermediate_root / "planet" / "02_topographic_corrected"
        ),
        "topographic_catalogue": configured_path(
            "topographic_catalogue", catalogue_dir / "topographic_corrected_catalogue.csv"
        ),
        "topographic_summary": configured_path(
            "topographic_summary", catalogue_dir / "topographic_processing_summary.csv"
        ),
        "mosaic_dir": configured_path(
            "mosaic_output_dir", intermediate_root / "planet" / "03_same_date_mosaic"
        ),
        "mosaic_catalogue": configured_path(
            "mosaic_catalogue", catalogue_dir / "same_date_mosaic_catalogue.csv"
        ),
        "mosaic_summary": configured_path(
            "mosaic_summary", catalogue_dir / "same_date_mosaic_processing_summary.csv"
        ),
        "composite_dir": configured_path(
            "composite_output_dir", intermediate_root / "planet" / "04_temporal_composite"
        ),
        "temporal_composite_catalogue": configured_path(
            "temporal_composite_catalogue", catalogue_dir / "temporal_composite_catalogue.csv"
        ),
        "temporal_summary": configured_path(
            "temporal_summary", catalogue_dir / "temporal_composite_processing_summary.csv"
        ),
        "feature_dir": configured_path(
            "feature_output_dir", output_root / "processed" / "planet" / "features"
        ),
        "feature_catalogue": configured_path("feature_catalogue", catalogue_dir / "feature_catalogue.csv"),
        "feature_summary": configured_path(
            "feature_summary", catalogue_dir / "feature_processing_summary.csv"
        ),
        "quantization_parameters": configured_path(
            "quantization_parameters", catalogue_dir / "feature_quantization_parameters.json"
        ),
        "workflow_summary": configured_path("workflow_summary", catalogue_dir / "workflow_summary.csv"),
    }
    if configured.get("land_mask"):
        paths["land_mask"] = resolve_path(configured["land_mask"])
    paths["slope"] = terrain_dir / "copernicus_glo30_sardinia_slope_deg_utm32632.tif"
    paths["aspect"] = terrain_dir / "copernicus_glo30_sardinia_aspect_deg_utm32632.tif"
    return paths


def select_steps(from_step: str | None, to_step: str | None) -> list[str]:
    """Return the inclusive workflow slice requested on the command line."""
    start = WORKFLOW_STEPS.index(from_step) if from_step else 0
    stop = WORKFLOW_STEPS.index(to_step) if to_step else len(WORKFLOW_STEPS) - 1
    if start > stop:
        raise ValueError("--from-step must not come after --to-step.")
    return WORKFLOW_STEPS[start : stop + 1]


def optional_filter_arguments(args: argparse.Namespace) -> list[str]:
    """Build the scene filters understood by catalogue and scene stages."""
    values: list[str] = []
    if args.scene_id:
        values.extend(["--scene-id", args.scene_id])
    if args.limit is not None:
        values.extend(["--limit", str(args.limit)])
    return values


def step_commands(
    step: str,
    paths: dict[str, Path],
    processing_config: dict,
    args: argparse.Namespace,
) -> list[list[str]]:
    """Build the existing script commands used by one workflow stage."""
    python = sys.executable
    filters = optional_filter_arguments(args)
    overwrite = ["--overwrite"] if args.overwrite else []

    if step == "catalogue":
        return [[
            python,
            "scripts/build_catalogue.py",
            "--orders-root",
            str(paths["raw_planet_orders"]),
            "--catalogue",
            str(paths["scene_catalogue"]),
            "--metadata",
            str(paths["catalogue_metadata"]),
            *filters,
        ]]
    if step == "validation":
        return [[
            python,
            "scripts/validate_planet_inputs.py",
            "--catalogue",
            str(paths["scene_catalogue"]),
            "--report",
            str(paths["validation_report"]),
        ]]
    if step == "radiometric_masking":
        return [[
            python,
            "pipelines/preprocess/run_radiometric_masking.py",
            "--catalogue",
            str(paths["scene_catalogue"]),
            "--validation",
            str(paths["validation_report"]),
            "--output-dir",
            str(paths["radiometric_dir"]),
            "--output-catalogue",
            str(paths["radiometric_catalogue"]),
            "--run-log",
            str(paths["radiometric_summary"]),
            *filters,
            *overwrite,
        ]]
    if step == "topographic_correction":
        return [
            [
                python,
                "scripts/prepare_dem_terrain.py",
                "--dem",
                str(paths["raw_dem"]),
                "--output-dir",
                str(paths["terrain_dir"]),
                "--catalogue",
                str(paths["terrain_catalogue"]),
                *overwrite,
            ],
            [
                python,
                "pipelines/preprocess/run_topographic_correction.py",
                "--radiometric-catalogue",
                str(paths["radiometric_catalogue"]),
                "--scene-catalogue",
                str(paths["scene_catalogue"]),
                "--slope",
                str(paths["slope"]),
                "--aspect",
                str(paths["aspect"]),
                "--output-dir",
                str(paths["topographic_dir"]),
                "--output-catalogue",
                str(paths["topographic_catalogue"]),
                "--processing-summary",
                str(paths["topographic_summary"]),
                *filters,
                *overwrite,
            ],
        ]
    if step == "mosaicking":
        return [[
            python,
            "pipelines/preprocess/run_same_date_mosaicking.py",
            "--topographic-catalogue",
            str(paths["topographic_catalogue"]),
            "--scene-catalogue",
            str(paths["scene_catalogue"]),
            "--output-dir",
            str(paths["mosaic_dir"]),
            "--output-catalogue",
            str(paths["mosaic_catalogue"]),
            "--processing-summary",
            str(paths["mosaic_summary"]),
            *overwrite,
        ]]
    if step == "temporal_composition":
        return [[
            python,
            "pipelines/preprocess/run_temporal_composition.py",
            "--input-catalogue",
            str(paths["mosaic_catalogue"]),
            "--output-dir",
            str(paths["composite_dir"]),
            "--output-catalogue",
            str(paths["temporal_composite_catalogue"]),
            "--processing-summary",
            str(paths["temporal_summary"]),
            *overwrite,
        ]]
    if step == "feature_extraction":
        feature = processing_config.get("feature_extraction", {})
        command = [
            python,
            "pipelines/feature_extraction/run_feature_extraction.py",
            "--input-catalogue",
            str(paths["temporal_composite_catalogue"]),
            "--output-dir",
            str(paths["feature_dir"]),
            "--output-catalogue",
            str(paths["feature_catalogue"]),
            "--processing-summary",
            str(paths["feature_summary"]),
            "--quantization-parameters",
            str(paths["quantization_parameters"]),
            "--tile-size",
            str(feature.get("tile_size", 1024)),
            "--gray-levels",
            str(feature.get("gray_levels", 16)),
            "--glcm-window",
            str(feature.get("glcm_window", 11)),
            "--scgd-window",
            str(feature.get("scgd_window", 5)),
            "--lower-percentile",
            str(feature.get("nir_lower_percentile", 2.0)),
            "--upper-percentile",
            str(feature.get("nir_upper_percentile", 98.0)),
            "--min-observations",
            str(feature.get("min_observations", 2)),
            *overwrite,
        ]
        if "land_mask" in paths:
            command.extend(["--land-mask", str(paths["land_mask"])])
        for key in ("land_mask_layer", "land_mask_buffer_m", "land_mask_simplify_m"):
            if key in feature:
                command.extend(["--" + key.replace("_", "-"), str(feature[key])])
        if feature.get("allow_slow_fallback", False):
            command.append("--allow-slow-fallback")
        return [command]
    raise ValueError(f"Unknown workflow step: {step}")


def discover_scene_ids(orders_root: Path) -> list[str]:
    """Read scene IDs from local Planet manifests without opening rasters."""
    scene_ids = set()
    for manifest_path in sorted(orders_root.glob("*/manifest.json")):
        with manifest_path.open(encoding="utf-8") as stream:
            manifest = json.load(stream)
        for file_info in manifest.get("files", []):
            annotations = file_info.get("annotations", {})
            if annotations.get("planet/asset_type") == "ortho_analytic_8b_sr":
                scene_id = annotations.get("planet/item_id")
                if scene_id:
                    scene_ids.add(scene_id)
    return sorted(scene_ids)


def selected_scene_ids(paths: dict[str, Path], args: argparse.Namespace) -> list[str]:
    """Apply the requested scene filters to locally available scene IDs."""
    scene_ids = discover_scene_ids(paths["raw_planet_orders"])
    if args.scene_id:
        scene_ids = [scene_id for scene_id in scene_ids if scene_id == args.scene_id]
    if args.limit is not None:
        scene_ids = scene_ids[: args.limit]
    return scene_ids


def append_summary(path: Path, row: dict) -> None:
    """Append one workflow-level step result."""
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=SUMMARY_FIELDS)
        if write_header:
            writer.writeheader()
        writer.writerow(row)


def run_step(
    step: str,
    commands: list[list[str]],
    summary_path: Path,
    run_id: str,
) -> None:
    """Execute one stage and record a concise workflow-level result."""
    start = perf_counter()
    command_text = " && ".join(shlex.join(command) for command in commands)
    LOGGER.info("Starting step: %s", step)
    try:
        for command in commands:
            LOGGER.info("Command: %s", shlex.join(command))
            subprocess.run(command, cwd=WORKFLOW_ROOT, check=True)
    except Exception:
        append_summary(
            summary_path,
            {
                "run_id": run_id,
                "step": step,
                "status": "failed",
                "command": command_text,
                "processing_seconds": round(perf_counter() - start, 2),
            },
        )
        LOGGER.exception("Workflow failed during step: %s", step)
        raise
    append_summary(
        summary_path,
        {
            "run_id": run_id,
            "step": step,
            "status": "completed",
            "command": command_text,
            "processing_seconds": round(perf_counter() - start, 2),
        },
    )
    LOGGER.info("Completed step: %s", step)


def print_dry_run(
    config_path: Path,
    processing_path: Path | None,
    paths: dict[str, Path],
    steps: list[str],
    processing_config: dict,
    args: argparse.Namespace,
) -> None:
    """Print the selected inputs, outputs, scenes, and commands without writing files."""
    print("Dry run - no processing commands will be executed")
    print(f"Project configuration: {config_path}")
    print(f"Processing configuration: {processing_path or 'built-in defaults'}")
    print(f"Selected steps: {' -> '.join(steps)}")
    scenes = selected_scene_ids(paths, args)
    print(f"Selected scenes ({len(scenes)}): {', '.join(scenes) if scenes else 'none discovered'}")
    print("Major locations:")
    for name in (
        "raw_planet_orders",
        "raw_dem",
        "scene_catalogue",
        "composite_dir",
        "feature_dir",
        "workflow_summary",
    ):
        print(f"  {name}: {paths[name]}")
    print("Commands:")
    for step in steps:
        print(f"  [{step}]")
        for command in step_commands(step, paths, processing_config, args):
            print(f"    {shlex.join(command)}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the Planet preprocessing and feature-extraction workflow.")
    parser.add_argument("--config", type=Path, default=Path("configs/project.yml"))
    parser.add_argument("--scene-id", help="Process one Planet scene where the selected stages support it.")
    parser.add_argument("--limit", type=int, help="Limit the catalogue to the first N sorted scenes.")
    parser.add_argument("--from-step", choices=WORKFLOW_STEPS)
    parser.add_argument("--to-step", choices=WORKFLOW_STEPS)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = parse_args()
    if args.limit is not None and args.limit < 1:
        raise ValueError("--limit must be at least 1.")

    config_path = resolve_path(args.config)
    project_config, processing_config, processing_path = load_configs(config_path)
    paths = workflow_paths(project_config)
    steps = select_steps(args.from_step, args.to_step)

    if "catalogue" in steps:
        scenes = selected_scene_ids(paths, args)
        if not scenes:
            raise ValueError("No Planet scenes match the requested orders root and scene filters.")

    if args.dry_run:
        print_dry_run(config_path, processing_path, paths, steps, processing_config, args)
        return

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    LOGGER.info("Workflow steps: %s", " -> ".join(steps))
    for step in steps:
        commands = step_commands(step, paths, processing_config, args)
        run_step(step, commands, paths["workflow_summary"], run_id)
    LOGGER.info("Workflow completed successfully")


if __name__ == "__main__":
    main()
