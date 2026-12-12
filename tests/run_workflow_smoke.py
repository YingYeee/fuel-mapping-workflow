"""Run and verify the complete workflow on the small Nuoro--Oliena dataset."""

from __future__ import annotations

import csv
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import rasterio
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNNER = PROJECT_ROOT / "pipelines" / "run_workflow.py"
SMOKE_INPUTS = PROJECT_ROOT / "tests" / "data" / "smoke"
SMOKE_PROCESSING_CONFIG = PROJECT_ROOT / "configs" / "smoke_preprocessing.yml"


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def write_config(path: Path, output_root: Path, dem_path: Path | None = None) -> None:
    """Write a temporary config so test outputs never change repository inputs."""
    config = {
        "project": {"name": "fuel_mapping_smoke_test", "crs": "EPSG:32632", "pixel_size_m": 3},
        "processing_config": str(SMOKE_PROCESSING_CONFIG),
        "paths": {
            "output_root": str(output_root),
            "raw_planet_orders": str(SMOKE_INPUTS / "planet" / "orders"),
            "raw_dem": str(dem_path or SMOKE_INPUTS / "dem" / "smoke_dem.tif"),
        },
    }
    with path.open("w", encoding="utf-8") as stream:
        yaml.safe_dump(config, stream, sort_keys=False)


def run_workflow(config_path: Path, *arguments: str, expect_success: bool = True) -> subprocess.CompletedProcess:
    command = [sys.executable, str(RUNNER), "--config", str(config_path), *arguments]
    result = subprocess.run(command, cwd=PROJECT_ROOT, text=True, capture_output=True)
    if expect_success and result.returncode != 0:
        print(result.stdout)
        print(result.stderr, file=sys.stderr)
        raise AssertionError(f"Workflow command failed: {' '.join(command)}")
    if not expect_success and result.returncode == 0:
        raise AssertionError("The deliberate failure test unexpectedly succeeded.")
    return result


def assert_stage_statuses(catalogue_dir: Path, expected_status: str) -> None:
    """Check the latest per-item status written by every expensive stage."""
    files_and_counts = {
        "radiometric_processing_summary.csv": 4,
        "topographic_processing_summary.csv": 4,
        "same_date_mosaic_processing_summary.csv": 3,
        "temporal_composite_processing_summary.csv": 1,
        "feature_processing_summary.csv": 1,
    }
    for name, count in files_and_counts.items():
        rows = read_csv(catalogue_dir / name)
        statuses = [row["status"] for row in rows[-count:]]
        assert statuses == [expected_status] * count, f"Unexpected latest status in {name}: {statuses}"


def verify_outputs(output_root: Path) -> None:
    """Verify catalogues, real spatial/temporal combination, and the feature stack."""
    catalogue_dir = output_root / "catalogues"
    scene_rows = read_csv(catalogue_dir / "catalogue_scenes.csv")
    validation_rows = read_csv(catalogue_dir / "validation_report.csv")
    mosaic_rows = read_csv(catalogue_dir / "same_date_mosaic_catalogue.csv")
    composite_rows = read_csv(catalogue_dir / "temporal_composite_catalogue.csv")
    feature_rows = read_csv(catalogue_dir / "feature_catalogue.csv")

    assert len(scene_rows) == 4
    assert len(validation_rows) == 4 and all(row["valid"] == "yes" for row in validation_rows)
    assert len(read_csv(catalogue_dir / "radiometric_masked_catalogue.csv")) == 4
    assert len(read_csv(catalogue_dir / "topographic_corrected_catalogue.csv")) == 4
    assert len(mosaic_rows) == 3
    june_28 = next(row for row in mosaic_rows if row["date"] == "2026-06-28")
    assert int(june_28["contributing_scene_count"]) == 2

    assert len(composite_rows) == 1
    temporal_summary = read_csv(catalogue_dir / "temporal_composite_processing_summary.csv")[-1]
    assert int(temporal_summary["input_mosaic_count"]) == 3
    count_path = Path(composite_rows[0]["observation_count_path"])
    if not count_path.is_absolute():
        count_path = PROJECT_ROOT / count_path
    with rasterio.open(count_path) as source:
        counts = source.read()
    assert {1, 2, 3}.issubset(set(np.unique(counts))), "Observation count should reflect variable temporal depth."

    feature_dir = output_root / "processed" / "planet" / "features"
    with rasterio.open(feature_dir / "derived_features.tif") as source:
        assert source.count == 6
        assert source.tags()["min_observations"] == "2"
        feature_data = source.read()
        index_validity = feature_data[0] != source.nodata
        assert index_validity.any(), "Threshold 2 should retain some valid feature pixels."
        assert not index_validity[counts.min(axis=0) < 2].any(), "Single-date pixels must be excluded."
        common_feature_validity = np.all(feature_data != source.nodata, axis=0)
    with rasterio.open(feature_dir / "feature_stack.vrt") as source:
        assert source.count == 14
        assert np.array_equal(source.dataset_mask() > 0, common_feature_validity)
    assert len(feature_rows) == 14
    assert (catalogue_dir / "catalogue_metadata.json").exists()
    assert (catalogue_dir / "feature_quantization_parameters.json").exists()
    assert (catalogue_dir / "workflow_summary.csv").exists()


def main() -> None:
    if not (SMOKE_INPUTS / "planet" / "orders").exists():
        raise FileNotFoundError("Smoke inputs are missing. Run: python scripts/create_smoke_test_data.py")

    with tempfile.TemporaryDirectory(prefix="fuelmap_smoke_") as temporary:
        temporary_root = Path(temporary)
        output_root = temporary_root / "workflow_output"
        config_path = temporary_root / "smoke.yml"
        write_config(config_path, output_root)

        print("[1/5] Checking dry-run planning...")
        dry_run = run_workflow(config_path, "--dry-run")
        assert "Selected scenes (4)" in dry_run.stdout
        assert not output_root.exists(), "Dry-run created an output directory."

        print("[2/5] Running catalogue through feature extraction...")
        run_workflow(config_path)
        verify_outputs(output_root)
        assert_stage_statuses(output_root / "catalogues", "processed")

        print("[3/5] Rerunning without overwrite to verify safe reuse...")
        run_workflow(config_path)
        assert_stage_statuses(output_root / "catalogues", "skipped_exists")

        print("[4/5] Rerunning with overwrite to verify regeneration...")
        run_workflow(config_path, "--overwrite")
        assert_stage_statuses(output_root / "catalogues", "processed")
        verify_outputs(output_root)

        print("[5/5] Verifying that a genuine step failure stops and is logged...")
        failed_output = temporary_root / "failure_output"
        failed_config = temporary_root / "failure.yml"
        write_config(failed_config, failed_output, temporary_root / "missing_dem.tif")
        failure = run_workflow(
            failed_config,
            "--from-step",
            "topographic_correction",
            "--to-step",
            "topographic_correction",
            expect_success=False,
        )
        assert "Workflow failed during step: topographic_correction" in failure.stderr
        failed_rows = read_csv(failed_output / "catalogues" / "workflow_summary.csv")
        assert failed_rows[-1]["step"] == "topographic_correction"
        assert failed_rows[-1]["status"] == "failed"

    print("Smoke test passed: all seven stages, reuse, overwrite, failure logging, and outputs verified.")


if __name__ == "__main__":
    main()
