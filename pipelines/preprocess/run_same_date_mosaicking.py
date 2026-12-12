from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from time import perf_counter

import rasterio

WORKFLOW_ROOT = Path(__file__).resolve().parents[2]
if str(WORKFLOW_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKFLOW_ROOT))

from fuel_mapping.utils.catalogue import append_csv, read_csv, write_csv
from fuel_mapping.utils.paths import PROJECT_ROOT, display_path, resolve_project_path
from fuel_mapping.utils.raster import build_overviews
from fuel_mapping.utils.runtime import utc_run_id

DEFAULT_TOPOGRAPHIC_CATALOGUE = (
    PROJECT_ROOT
    / "data"
    / "catalogues"
    / "topographic_corrected_catalogue.csv"
)
DEFAULT_SCENE_CATALOGUE = PROJECT_ROOT / "data" / "catalogues" / "catalogue_scenes.csv"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "data" / "intermediate" / "planet" / "03_same_date_mosaic"
DEFAULT_OUTPUT_CATALOGUE = PROJECT_ROOT / "data" / "catalogues" / "same_date_mosaic_catalogue.csv"
DEFAULT_PROCESSING_SUMMARY = PROJECT_ROOT / "data" / "catalogues" / "same_date_mosaic_processing_summary.csv"

OUTPUT_NODATA = 0
SR_SCALE_FACTOR = 0.0001
OVERVIEW_LEVELS = [8]

TEMP_DIR_NAME = "_tmp"

OUTPUT_CATALOGUE_FIELDNAMES = [
    "date",
    "output_path",
    "contributing_scene_count",
    "scene_ids",
]

PROCESSING_SUMMARY_FIELDNAMES = [
    "run_id",
    "date",
    "status",
    "reason",
    "output_path",
    "contributing_scene_count",
    "processing_seconds",
]


def scene_groups(topographic_rows: list[dict], scene_rows: dict[str, dict]) -> dict[str, list[dict]]:
    """Group topographically corrected scene outputs by acquisition date."""
    groups: dict[str, list[dict]] = {}
    for row in topographic_rows:
        scene_id = row["scene_id"]
        if scene_id not in scene_rows:
            continue

        metadata = scene_rows[scene_id]
        date = metadata["acquired"][:10]
        groups.setdefault(date, []).append(
            {
                "scene_id": scene_id,
                "output_path": resolve_project_path(row["output_path"]),
                "clear_percent": float(metadata["clear_percent"]),
                "cloud_cover": float(metadata["cloud_cover"]),
            }
        )
    return groups


def sort_for_painter_algorithm(rows: list[dict]) -> list[dict]:
    """Sort lower-quality scenes first and higher-quality scenes last."""
    return sorted(rows, key=lambda row: (row["clear_percent"], -row["cloud_cover"]))


def write_input_list(path: Path, rows: list[dict]) -> None:
    """Write one absolute input path per line for GDAL."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(str(row["output_path"].resolve()) + "\n")


def set_output_metadata(path: Path, reference_path: Path) -> None:
    """Set scale metadata and band descriptions on the mosaic output."""
    with rasterio.open(reference_path) as reference, rasterio.open(path, "r+") as dst:
        dst.scales = tuple([SR_SCALE_FACTOR] * dst.count)
        dst.offsets = tuple([0.0] * dst.count)
        dst.update_tags(scale_factor=SR_SCALE_FACTOR)
        for band_index, description in enumerate(reference.descriptions, start=1):
            if description:
                dst.set_band_description(band_index, description)


def process_date(date: str, rows: list[dict], output_dir: Path, overwrite: bool) -> dict:
    """Build one same-date mosaic with GDAL VRT and GeoTIFF translation."""
    out_path = output_dir / f"{date}_sardinia_topocorrected_mosaic.tif"

    # Reuse the daily mosaic if it already exists and overwriting is disabled.
    if out_path.exists() and not overwrite:
        return {
            "date": date,
            "status": "skipped_exists",
            "reason": "output already exists",
            "output_path": display_path(out_path),
            "contributing_scene_count": len(rows),
        }

    # Sort the scenes from lowest to highest priority for overlap handling.
    sorted_rows = sort_for_painter_algorithm(rows)

    # Prepare the temporary paths and write the ordered list of source rasters.
    temp_dir = output_dir / TEMP_DIR_NAME
    input_list = temp_dir / f"inputs_{date}.txt"
    vrt_path = temp_dir / f"temp_mosaic_{date}.vrt"

    write_input_list(input_list, sorted_rows)
    # Build a virtual mosaic that takes the last valid source value at each pixel and band.
    print(f"    {date}: building VRT from {len(sorted_rows)} scenes", flush=True)
    subprocess.run(
        [
            "gdalbuildvrt",
            "-overwrite",
            "-srcnodata",
            str(OUTPUT_NODATA),
            "-vrtnodata",
            str(OUTPUT_NODATA),
            str(vrt_path),
            "-input_file_list",
            str(input_list),
        ],
        check=True,
    )
    # Export the virtual mosaic as a compressed, tiled UInt16 GeoTIFF.
    print(f"    {date}: translating VRT to compressed GeoTIFF", flush=True)
    subprocess.run(
        [
            "gdal_translate",
            str(vrt_path),
            str(out_path),
            "-ot",
            "UInt16",
            "-a_nodata",
            str(OUTPUT_NODATA),
            "-co",
            "COMPRESS=DEFLATE",
            "-co",
            "PREDICTOR=2",
            "-co",
            "TILED=YES",
            "-co",
            "BLOCKXSIZE=512",
            "-co",
            "BLOCKYSIZE=512",
            "-co",
            "BIGTIFF=IF_SAFER",
            "-co",
            "NUM_THREADS=ALL_CPUS",
        ],
        check=True,
    )
    # Set the reflectance scale and copy band descriptions from the highest-priority scene.
    print(f"    {date}: setting scale metadata and band names", flush=True)
    set_output_metadata(out_path, sorted_rows[-1]["output_path"])

    # Build a lower-resolution overview for faster display.
    print(f"    {date}: building overview", flush=True)
    build_overviews(out_path, OVERVIEW_LEVELS)

    # Return the processing result, output path, and number of contributing scenes.
    return {
        "date": date,
        "status": "processed",
        "reason": "",
        "output_path": display_path(out_path),
        "contributing_scene_count": len(rows),
    }


def catalogue_rows(groups: dict[str, list[dict]], output_dir: Path) -> list[dict]:
    """List same-date mosaics that currently exist."""
    rows = []
    for date, group_rows in sorted(groups.items()):
        out_path = output_dir / f"{date}_sardinia_topocorrected_mosaic.tif"
        if not out_path.exists():
            continue
        sorted_rows = sort_for_painter_algorithm(group_rows)
        rows.append(
            {
                "date": date,
                "output_path": display_path(out_path),
                "contributing_scene_count": len(sorted_rows),
                "scene_ids": " | ".join(row["scene_id"] for row in sorted_rows),
            }
        )
    return rows


def require_gdal() -> None:
    """Fail early if GDAL command-line tools are not available."""
    missing = [name for name in ["gdalbuildvrt", "gdal_translate"] if shutil.which(name) is None]
    if missing:
        raise RuntimeError(f"Missing GDAL command-line tools: {', '.join(missing)}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build same-date mosaics from topographically corrected PlanetScope scenes."
    )
    parser.add_argument("--topographic-catalogue", type=Path, default=DEFAULT_TOPOGRAPHIC_CATALOGUE)
    parser.add_argument("--scene-catalogue", type=Path, default=DEFAULT_SCENE_CATALOGUE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--output-catalogue", type=Path, default=DEFAULT_OUTPUT_CATALOGUE)
    parser.add_argument("--processing-summary", type=Path, default=DEFAULT_PROCESSING_SUMMARY)
    parser.add_argument("--date", help="Process only one acquisition date, e.g. 2026-06-29.")
    parser.add_argument("--limit", type=int, help="Process only the first N available date groups.")
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="Update summary/catalogue without processing rasters.",
    )
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not args.summary_only:
        require_gdal()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    topographic_rows = read_csv(args.topographic_catalogue)
    scene_rows = {row["scene_id"]: row for row in read_csv(args.scene_catalogue)}
    groups = scene_groups(topographic_rows, scene_rows)
    selected_dates = [date for date in sorted(groups) if args.date is None or date == args.date]
    if args.limit is not None:
        selected_dates = selected_dates[: args.limit]

    run_id = utc_run_id()
    summary_rows = []
    processed_count = 0
    failed_dates = []

    print(f"Available same-date groups: {len(groups)}")

    for index, date in enumerate(selected_dates, start=1):
        start = perf_counter()
        rows = groups[date]
        out_path = args.output_dir / f"{date}_sardinia_topocorrected_mosaic.tif"

        if args.summary_only:
            result = {
                "date": date,
                "status": "skipped_exists" if out_path.exists() else "pending",
                "reason": "output already exists" if out_path.exists() else "summary-only mode",
                "output_path": display_path(out_path) if out_path.exists() else "",
                "contributing_scene_count": len(rows),
            }
        else:
            print(f"[{index}/{len(selected_dates)}] Processing {date}...")
            try:
                result = process_date(date, rows, args.output_dir, args.overwrite)
                if result["status"] == "processed":
                    processed_count += 1
            except subprocess.CalledProcessError as error:
                failed_dates.append(date)
                result = {
                    "date": date,
                    "status": "failed",
                    "reason": f"GDAL command failed with exit code {error.returncode}",
                    "output_path": "",
                    "contributing_scene_count": len(rows),
                }

        seconds = int(round(perf_counter() - start))
        summary_rows.append(
            {
                "run_id": run_id,
                "date": date,
                "status": result["status"],
                "reason": result["reason"],
                "output_path": result["output_path"],
                "contributing_scene_count": result["contributing_scene_count"],
                "processing_seconds": seconds,
            }
        )
        message = f"[{index}/{len(selected_dates)}] {date}: {result['status']}"
        if result["reason"]:
            message += f" ({result['reason']})"
        print(f"{message} in {seconds}s")

    write_csv(args.output_catalogue, OUTPUT_CATALOGUE_FIELDNAMES, catalogue_rows(groups, args.output_dir))
    append_csv(args.processing_summary, PROCESSING_SUMMARY_FIELDNAMES, summary_rows)

    print(f"Processed date groups: {processed_count}")
    print(f"Wrote catalogue to {display_path(args.output_catalogue)}")
    print(f"Wrote summary to {display_path(args.processing_summary)}")
    if failed_dates:
        raise RuntimeError(f"Mosaicking failed for date(s): {', '.join(failed_dates)}")


if __name__ == "__main__":
    main()
