from __future__ import annotations

import argparse
import sys
from pathlib import Path
from time import perf_counter

import numpy as np
import rasterio

WORKFLOW_ROOT = Path(__file__).resolve().parents[2]
if str(WORKFLOW_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKFLOW_ROOT))

from fuel_mapping.utils.catalogue import append_csv, read_csv, write_csv
from fuel_mapping.utils.paths import PROJECT_ROOT, display_path, resolve_project_path
from fuel_mapping.utils.raster import build_overviews, copy_band_descriptions, set_scale_metadata
from fuel_mapping.utils.runtime import utc_run_id

DEFAULT_CATALOGUE_PATH = PROJECT_ROOT / "data" / "catalogues" / "catalogue_scenes.csv"
DEFAULT_VALIDATION_PATH = PROJECT_ROOT / "data" / "catalogues" / "validation_report.csv"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "data" / "intermediate" / "planet" / "01_radiometric_masked"
DEFAULT_OUTPUT_CATALOGUE = PROJECT_ROOT / "data" / "catalogues" / "radiometric_masked_catalogue.csv"
DEFAULT_RUN_LOG = PROJECT_ROOT / "data" / "catalogues" / "radiometric_processing_summary.csv"

OUTPUT_NODATA = 0
SR_SCALE_FACTOR = 0.0001

RUN_LOG_FIELDNAMES = [
    "run_id",
    "scene_id",
    "status",
    "reason",
    "output_path",
    "processing_seconds",
]

OUTPUT_CATALOGUE_FIELDNAMES = [
    "scene_id",
    "output_path",
]


def output_path_for_scene(scene_id: str, output_dir: Path) -> Path:
    """Return the standard masked reflectance output path for one scene."""
    return output_dir / f"{scene_id}_boa_reflectance_masked.tif"

# Use the UDM2 quality flags to identify clear, usable pixels.
def make_clear_mask(udm2: np.ndarray) -> np.ndarray:
    """Create a strict clear-pixel mask from Planet UDM2 bands."""
    clear = udm2[0] == 1
    snow = udm2[1] == 1
    shadow = udm2[2] == 1
    light_haze = udm2[3] == 1
    heavy_haze = udm2[4] == 1
    cloud = udm2[5] == 1
    unusable = udm2[7] != 0

    return clear & ~snow & ~shadow & ~light_haze & ~heavy_haze & ~cloud & ~unusable

# Check that each pixel has valid reflectance in all eight bands.
def sr_valid_mask(sr_raw: np.ndarray, nodata: float | int | None) -> np.ndarray:
    """Create a mask for pixels that are valid in every SR band."""
    if nodata is None:
        return np.ones(sr_raw.shape[1:], dtype=bool)
    return np.all(sr_raw != nodata, axis=0)


def output_profile(src: rasterio.io.DatasetReader) -> dict:
    """Create the output GeoTIFF profile for masked scaled reflectance."""
    profile = src.profile.copy()
    profile.update(dtype="uint16", count=src.count, nodata=OUTPUT_NODATA, compress="deflate", predictor=2)
    return profile


def print_step(scene_id: str, message: str) -> None:
    """Print one processing step for a scene."""
    print(f"    {scene_id}: {message}", flush=True)


def catalogue_row(scene_id: str, out_path: Path) -> dict:
    """Create one row for the masked reflectance output catalogue."""
    return {
        "scene_id": scene_id,
        "output_path": display_path(out_path),
    }


def inspect_existing_output(scene_id: str, output_dir: Path) -> dict | None:
    """Return a catalogue row if a masked output exists."""
    out_path = output_path_for_scene(scene_id, output_dir)
    if not out_path.exists():
        return None

    return catalogue_row(scene_id, out_path)


def process_scene(row: dict, output_dir: Path, overwrite: bool) -> dict:
    """Scale and mask one PlanetScope scene."""
    scene_id = row["scene_id"]
    sr_path = resolve_project_path(row["sr_path"])
    udm2_path = resolve_project_path(row["udm2_path"])

    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_path_for_scene(scene_id, output_dir)

    if out_path.exists() and not overwrite:
        return {
            "scene_id": scene_id,
            "status": "skipped_exists",
            "reason": "output already exists",
            "output_path": display_path(out_path),
        }

    print_step(scene_id, "reading SR and UDM2")
    with rasterio.open(sr_path) as sr, rasterio.open(udm2_path) as udm2:
        sr_raw = sr.read()
        udm2_data = udm2.read()

        # Set invalid pixels to 0 (NoData) and save the masked reflectance image.
        print_step(scene_id, "applying UDM2 mask")
        clear_mask = make_clear_mask(udm2_data)
        valid_mask = clear_mask & sr_valid_mask(sr_raw, sr.nodata)
        masked_sr = sr_raw.copy()
        masked_sr[:, ~valid_mask] = OUTPUT_NODATA

        overview_levels = sr.overviews(1)

        print_step(scene_id, "writing masked scaled reflectance GeoTIFF")
        with rasterio.open(out_path, "w", **output_profile(sr)) as dst:
            dst.write(masked_sr)
            copy_band_descriptions(sr, dst)
            set_scale_metadata(dst, SR_SCALE_FACTOR)

    if overview_levels:
        print_step(scene_id, "building overviews")
    build_overviews(out_path, overview_levels)

    return {
        "scene_id": scene_id,
        "status": "processed",
        "reason": "",
        "output_path": display_path(out_path),
    }


def existing_output_status(row: dict, output_dir: Path) -> dict:
    """Report whether a scene already has an output file."""
    scene_id = row["scene_id"]
    out_path = output_path_for_scene(scene_id, output_dir)
    if out_path.exists():
        return {
            "scene_id": scene_id,
            "status": "skipped_exists",
            "reason": "output already exists",
            "output_path": display_path(out_path),
        }
    return {
        "scene_id": scene_id,
        "status": "pending",
        "reason": "eligible but not processed in summary-only mode",
        "output_path": "",
    }


def rebuild_output_catalogue(catalogue_rows: list[dict], output_dir: Path) -> list[dict]:
    """Rebuild the masked output catalogue from files that currently exist."""
    rows = []
    for row in catalogue_rows:
        output_row = inspect_existing_output(row["scene_id"], output_dir)
        if output_row:
            rows.append(output_row)
    return rows


def print_progress(index: int, total: int, scene_id: str, status: str, reason: str, seconds: float) -> None:
    """Print one terminal progress line for a scene."""
    message = f"[{index}/{total}] {scene_id}: {status}"
    if reason:
        message += f" ({reason})"
    message += f" in {seconds:.1f}s"
    print(message)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Apply Planet SR radiometric scaling and UDM2 quality masking.")
    parser.add_argument("--catalogue", type=Path, default=DEFAULT_CATALOGUE_PATH)
    parser.add_argument("--validation", type=Path, default=DEFAULT_VALIDATION_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--output-catalogue", type=Path, default=DEFAULT_OUTPUT_CATALOGUE)
    parser.add_argument("--run-log", type=Path, default=DEFAULT_RUN_LOG)
    parser.add_argument("--scene-id", help="Process only one scene_id.")
    parser.add_argument("--limit", type=int, help="Process only the first N eligible scenes.")
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="Update logs/catalogue from current files without processing rasters.",
    )
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    catalogue_rows = read_csv(args.catalogue)
    validation_rows = read_csv(args.validation)

    valid_scene_ids = {row["scene_id"] for row in validation_rows if row["valid"] == "yes"}

    run_id = utc_run_id()
    run_log_rows = []
    selected_count = 0
    processed_count = 0
    total_count = len(catalogue_rows)
    run_start = perf_counter()

    print(f"Scenes in catalogue: {total_count}")

    for index, row in enumerate(catalogue_rows, start=1):
        scene_id = row["scene_id"]
        scene_start = perf_counter()

        if args.scene_id and scene_id != args.scene_id:
            result = {
                "scene_id": scene_id,
                "status": "skipped",
                "reason": "scene_id filter selected another scene",
                "output_path": "",
            }
        elif row["usable"] != "yes":
            result = {
                "scene_id": scene_id,
                "status": "skipped",
                "reason": "catalogue usable is not yes",
                "output_path": "",
            }
        elif scene_id not in valid_scene_ids:
            result = {
                "scene_id": scene_id,
                "status": "skipped",
                "reason": "validation valid is not yes",
                "output_path": "",
            }
        elif args.limit is not None and selected_count >= args.limit:
            result = {
                "scene_id": scene_id,
                "status": "skipped",
                "reason": "processing limit reached",
                "output_path": "",
            }
        else:
            if args.summary_only:
                print(f"[{index}/{total_count}] {scene_id}: checking existing output...")
                result = existing_output_status(row, args.output_dir)
            else:
                print(f"[{index}/{total_count}] {scene_id}: processing...")
                result = process_scene(row, args.output_dir, args.overwrite)
            selected_count += 1
            if result["status"] == "processed":
                processed_count += 1

        seconds = perf_counter() - scene_start
        run_log_rows.append(
            {
                "run_id": run_id,
                "scene_id": scene_id,
                "status": result["status"],
                "reason": result.get("reason", ""),
                "output_path": result.get("output_path", ""),
                "processing_seconds": int(round(seconds)),
            }
        )
        print_progress(index, total_count, scene_id, result["status"], result.get("reason", ""), seconds)

    append_csv(args.run_log, RUN_LOG_FIELDNAMES, run_log_rows)
    print("Rebuilding masked output catalogue from current GeoTIFF files...")
    output_catalogue = rebuild_output_catalogue(catalogue_rows, args.output_dir)
    write_csv(args.output_catalogue, OUTPUT_CATALOGUE_FIELDNAMES, output_catalogue)

    print(f"Processed scenes: {processed_count}")
    print(f"Total runtime: {perf_counter() - run_start:.1f}s")
    print(f"Wrote outputs to {display_path(args.output_dir)}")
    print(f"Wrote processing log to {display_path(args.run_log)}")
    print(f"Wrote masked catalogue to {display_path(args.output_catalogue)}")


if __name__ == "__main__":
    main()
