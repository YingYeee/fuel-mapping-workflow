from __future__ import annotations

import argparse
import sys
import warnings
import tempfile
from pathlib import Path
from time import perf_counter

import numpy as np
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT

WORKFLOW_ROOT = Path(__file__).resolve().parents[2]
if str(WORKFLOW_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKFLOW_ROOT))

from fuel_mapping.utils.catalogue import append_csv, read_csv, write_csv
from fuel_mapping.utils.paths import PROJECT_ROOT, display_path, resolve_project_path
from fuel_mapping.utils.raster import build_overviews
from fuel_mapping.utils.runtime import utc_run_id
from fuel_mapping.utils.products import check_readable, publish, request_record, reusable

DEFAULT_INPUT_CATALOGUE = (
    PROJECT_ROOT
    / "data"
    / "catalogues"
    / "same_date_mosaic_catalogue.csv"
)
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "data" / "intermediate" / "planet" / "04_temporal_composite"
DEFAULT_OUTPUT_CATALOGUE = PROJECT_ROOT / "data" / "catalogues" / "temporal_composite_catalogue.csv"
DEFAULT_PROCESSING_SUMMARY = PROJECT_ROOT / "data" / "catalogues" / "temporal_composite_processing_summary.csv"

INPUT_NODATA = 0
OUTPUT_NODATA = 0
SR_SCALE_FACTOR = 0.0001
OVERVIEW_LEVELS = [8]
BLOCK_SIZE = 512
COMPOSITE_METHOD = "median"

OUTPUT_CATALOGUE_FIELDNAMES = [
    "composite_id",
    "start_date",
    "end_date",
    "method",
    "output_path",
    "observation_count_path",
]

PROCESSING_SUMMARY_FIELDNAMES = [
    "run_id",
    "composite_id",
    "status",
    "reason",
    "output_path",
    "observation_count_path",
    "input_mosaic_count",
    "average_observations_per_pixel",
    "processing_seconds",
]


def sorted_mosaic_rows(catalogue_path: Path) -> list[dict]:
    """Read same-date mosaic catalogue rows sorted by date."""
    rows = read_csv(catalogue_path)
    rows = sorted(rows, key=lambda row: row["date"])
    for row in rows:
        row["resolved_output_path"] = resolve_project_path(row["output_path"])
    return rows

# Verify that the daily mosaics share the same band count, CRS, pixel size, and data types, then build a common 3 m grid covering their combined extent.
# def validate_sources, def union_grid
def validate_sources(paths: list[Path]) -> None:
    """Confirm all temporal inputs share band count, CRS, resolution, and band types."""
    if not paths:
        raise ValueError("No same-date mosaics found in input catalogue.")
    missing = [path for path in paths if not path.exists()]
    if missing:
        raise FileNotFoundError(f"Missing same-date mosaic(s): {', '.join(str(path) for path in missing)}")

    with rasterio.open(paths[0]) as reference:
        ref_count = reference.count
        ref_crs = reference.crs
        ref_res = reference.res
        ref_dtypes = reference.dtypes

    for path in paths[1:]:
        with rasterio.open(path) as src:
            if src.count != ref_count:
                raise ValueError(f"{path} has {src.count} bands; expected {ref_count}.")
            if src.crs != ref_crs:
                raise ValueError(f"{path} has CRS {src.crs}; expected {ref_crs}.")
            if src.res != ref_res:
                raise ValueError(f"{path} has resolution {src.res}; expected {ref_res}.")
            if src.dtypes != ref_dtypes:
                raise ValueError(f"{path} has dtypes {src.dtypes}; expected {ref_dtypes}.")

def union_grid(paths: list[Path]) -> tuple[Affine, int, int]:
    """Build a target grid covering the union of all source bounds."""
    with rasterio.open(paths[0]) as first:
        xres, yres = first.res
        left = first.bounds.left
        right = first.bounds.right
        bottom = first.bounds.bottom
        top = first.bounds.top

    for path in paths[1:]:
        with rasterio.open(path) as src:
            left = min(left, src.bounds.left)
            right = max(right, src.bounds.right)
            bottom = min(bottom, src.bounds.bottom)
            top = max(top, src.bounds.top)

    width = int(round((right - left) / xres))
    height = int(round((top - bottom) / yres))
    transform = Affine(xres, 0.0, left, 0.0, -yres, top)
    return transform, width, height


def output_paths(rows: list[dict], output_dir: Path) -> tuple[str, Path, Path]:
    """Create deterministic temporal composite output names."""
    start_date = rows[0]["date"]
    end_date = rows[-1]["date"]
    composite_id = f"{start_date}_{end_date}_{COMPOSITE_METHOD}"
    composite_path = output_dir / f"{composite_id}_temporal_composite.tif"
    count_path = output_dir / f"{start_date}_{end_date}_observation_count.tif"
    return composite_id, composite_path, count_path


def base_profile(reference_path: Path, transform: Affine, width: int, height: int) -> dict:
    """Create a tiled compressed output profile for the target grid."""
    with rasterio.open(reference_path) as reference:
        profile = reference.profile.copy()
    profile.update(
        driver="GTiff",
        height=height,
        width=width,
        transform=transform,
        nodata=OUTPUT_NODATA,
        compress="deflate",
        predictor=2,
        tiled=True,
        blockxsize=BLOCK_SIZE,
        blockysize=BLOCK_SIZE,
        BIGTIFF="IF_SAFER",
    )
    return profile


def count_profile(reference_profile: dict) -> dict:
    """Create the observation-count raster profile."""
    profile = reference_profile.copy()
    profile.update(dtype="uint16", nodata=0, predictor=2)
    return profile


def set_reflectance_metadata(path: Path, reference_path: Path) -> None:
    """Set scale metadata and band descriptions on the median composite."""
    with rasterio.open(reference_path) as reference, rasterio.open(path, "r+") as dst:
        dst.scales = tuple([SR_SCALE_FACTOR] * dst.count)
        dst.offsets = tuple([0.0] * dst.count)
        dst.update_tags(scale_factor=SR_SCALE_FACTOR, temporal_composite="median", input_nodata=INPUT_NODATA)
        for band_index, description in enumerate(reference.descriptions, start=1):
            if description:
                dst.set_band_description(band_index, description)


def set_count_metadata(path: Path, reference_path: Path) -> None:
    """Copy band descriptions and label the observation-count raster."""
    with rasterio.open(reference_path) as reference, rasterio.open(path, "r+") as dst:
        dst.update_tags(description="Valid temporal observations per pixel and band", input_nodata=INPUT_NODATA)
        for band_index, description in enumerate(reference.descriptions, start=1):
            if description:
                dst.set_band_description(band_index, f"{description}_observation_count")

# Skip zero-valued NoData when computing the temporal median and valid-date count for each pixel and band.
def median_ignore_zero(data: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Calculate median and valid-observation count along the temporal axis."""
    valid = data != INPUT_NODATA
    count = valid.sum(axis=0).astype("uint16")
    float_data = data.astype("float32")
    float_data[~valid] = np.nan
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        median = np.nanmedian(float_data, axis=0)
    median = np.where(count == 0, OUTPUT_NODATA, np.rint(median)).astype("uint16")
    return median, count


def empty_quality_metrics() -> dict:
    """Create empty quality metric fields for runs without completed outputs."""
    return {
        "average_observations_per_pixel": "",
    }


def count_raster_quality_metrics(path: Path) -> dict:
    """Summarize temporal depth from the observation-count raster."""
    with rasterio.open(path) as src:
        pixel_band_cell_count = src.width * src.height * src.count
        valid_pixel_band_observation_count = 0

        for _, window in src.block_windows(1):
            count = src.read(window=window)
            valid_pixel_band_observation_count += int(count.sum())

        average_observations_per_pixel = valid_pixel_band_observation_count / pixel_band_cell_count

    return {
        "average_observations_per_pixel": f"{average_observations_per_pixel:.2f}",
    }


def _write_temporal_composite(rows: list[dict], output_dir: Path, overwrite: bool) -> dict:
    """Build the median temporal composite and observation-count raster."""
    paths = [row["resolved_output_path"] for row in rows]
    validate_sources(paths)
    composite_id, composite_path, count_path = output_paths(rows, output_dir)

    output_dir.mkdir(parents=True, exist_ok=True)
    transform, width, height = union_grid(paths)
    profile = base_profile(paths[0], transform, width, height)
    count_raster_profile = count_profile(profile)

    print(f"Target grid: {width} x {height} pixels, {profile['count']} bands", flush=True)
    print(f"Writing median composite: {display_path(composite_path)}", flush=True)
    print(f"Writing observation count: {display_path(count_path)}", flush=True)

    sources = [rasterio.open(path) for path in paths]

    ## Align the daily mosaics to the common grid using nearest-neighbor resampling and stack matching 512-by-512 windows along the date axis.
    vrts = [
        WarpedVRT(
            src,
            crs=profile["crs"],
            transform=transform,
            width=width,
            height=height,
            nodata=INPUT_NODATA,
            src_nodata=INPUT_NODATA,
            resampling=Resampling.nearest,
        )
        for src in sources
    ]

    try:
        with rasterio.open(composite_path, "w", **profile) as composite, rasterio.open(
            count_path, "w", **count_raster_profile
        ) as count_dst:
            total_blocks = sum(1 for _ in composite.block_windows(1))
            for block_index, (_, window) in enumerate(composite.block_windows(1), start=1):
                stack = np.stack([vrt.read(window=window) for vrt in vrts], axis=0)
                median, count = median_ignore_zero(stack)
                composite.write(median, window=window)
                count_dst.write(count, window=window)
                if block_index == 1 or block_index % 100 == 0 or block_index == total_blocks:
                    print(f"    block {block_index}/{total_blocks}", flush=True)
    finally:
        for vrt in vrts:
            vrt.close()
        for src in sources:
            src.close()

    set_reflectance_metadata(composite_path, paths[0])
    set_count_metadata(count_path, paths[0])
    build_overviews(composite_path, OVERVIEW_LEVELS)
    build_overviews(count_path, OVERVIEW_LEVELS)
    metrics = count_raster_quality_metrics(count_path)

    return {
        "composite_id": composite_id,
        "status": "processed",
        "reason": "",
        "output_path": display_path(composite_path),
        "observation_count_path": display_path(count_path),
        **metrics,
    }



def temporal_request(rows: list[dict]) -> dict:
    return request_record([row["resolved_output_path"] for row in rows], {
        "method": COMPOSITE_METHOD, "nodata": OUTPUT_NODATA, "scale": SR_SCALE_FACTOR,
        "block_size": BLOCK_SIZE, "overviews": OVERVIEW_LEVELS,
        "dates": [row["date"] for row in rows],
    })


def process_temporal_composite(rows: list[dict], output_dir: Path, overwrite: bool) -> dict:
    paths = [row["resolved_output_path"] for row in rows]
    validate_sources(paths)
    composite_id, composite_path, count_path = output_paths(rows, output_dir)
    outputs = [composite_path, count_path]
    marker = output_dir / f"{composite_id}_complete.json"
    request = temporal_request(rows)
    if reusable(outputs, marker, request, overwrite):
        return {"composite_id": composite_id, "status": "skipped_exists",
                "reason": "complete outputs match inputs and parameters",
                "output_path": display_path(composite_path),
                "observation_count_path": display_path(count_path),
                **count_raster_quality_metrics(count_path)}
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".temporal-", dir=output_dir) as directory:
        staging = Path(directory)
        result = _write_temporal_composite(rows, staging, True)
        _, staged_composite, staged_count = output_paths(rows, staging)
        check_readable([staged_composite, staged_count])
        publish([staged_composite, staged_count], outputs, marker, request)
    result.update(output_path=display_path(composite_path), observation_count_path=display_path(count_path))
    return result


def catalogue_row(rows: list[dict], result: dict) -> dict:
    """Create the output catalogue row for the current temporal composite."""
    return {
        "composite_id": result["composite_id"],
        "start_date": rows[0]["date"],
        "end_date": rows[-1]["date"],
        "method": COMPOSITE_METHOD,
        "output_path": result["output_path"],
        "observation_count_path": result["observation_count_path"],
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a median temporal composite from same-date PlanetScope mosaics."
    )
    parser.add_argument("--input-catalogue", type=Path, default=DEFAULT_INPUT_CATALOGUE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--output-catalogue", type=Path, default=DEFAULT_OUTPUT_CATALOGUE)
    parser.add_argument("--processing-summary", type=Path, default=DEFAULT_PROCESSING_SUMMARY)
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="Update catalogue/summary without processing rasters.",
    )
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    rows = sorted_mosaic_rows(args.input_catalogue)
    run_id = utc_run_id()
    start = perf_counter()

    composite_id, composite_path, count_path = output_paths(rows, args.output_dir)
    if args.summary_only:
        complete = reusable(
            [composite_path, count_path],
            args.output_dir / f"{composite_id}_complete.json", temporal_request(rows), False,
        )
        result = {
            "composite_id": composite_id,
            "status": "skipped_exists" if complete else "pending",
            "reason": "verified complete outputs" if complete else "summary-only mode",
            "output_path": display_path(composite_path) if complete else "",
            "observation_count_path": display_path(count_path) if complete else "",
            **(count_raster_quality_metrics(count_path) if complete else empty_quality_metrics()),
        }
    else:
        result = process_temporal_composite(rows, args.output_dir, args.overwrite)

    seconds = int(round(perf_counter() - start))
    if result["output_path"] and result["observation_count_path"]:
        write_csv(args.output_catalogue, OUTPUT_CATALOGUE_FIELDNAMES, [catalogue_row(rows, result)])

    append_csv(
        args.processing_summary,
        PROCESSING_SUMMARY_FIELDNAMES,
        [
            {
                "run_id": run_id,
                "composite_id": result["composite_id"],
                "status": result["status"],
                "reason": result["reason"],
                "output_path": result["output_path"],
                "observation_count_path": result["observation_count_path"],
                "input_mosaic_count": len(rows),
                "average_observations_per_pixel": result["average_observations_per_pixel"],
                "processing_seconds": seconds,
            }
        ],
    )

    print(f"Temporal composite: {result['status']}")
    if result["reason"]:
        print(f"Reason: {result['reason']}")
    print(f"Input mosaics: {len(rows)}")
    if result["output_path"] and result["observation_count_path"]:
        print(f"Wrote catalogue to {display_path(args.output_catalogue)}")
    else:
        print("Catalogue not updated because composite outputs do not exist yet")
    print(f"Wrote summary to {display_path(args.processing_summary)}")


if __name__ == "__main__":
    main()
