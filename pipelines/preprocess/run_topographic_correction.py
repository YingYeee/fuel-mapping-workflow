from __future__ import annotations

import argparse
import sys
from contextlib import ExitStack
from math import ceil
from pathlib import Path
from time import perf_counter

import numpy as np
import rasterio
from affine import Affine
from rasterio.crs import CRS
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.warp import calculate_default_transform, reproject

WORKFLOW_ROOT = Path(__file__).resolve().parents[2]
if str(WORKFLOW_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKFLOW_ROOT))

from fuel_mapping.utils.catalogue import append_csv, read_csv, write_csv
from fuel_mapping.utils.paths import DEFAULT_OUTPUT_ROOT, display_path, resolve_project_path
from fuel_mapping.utils.raster import build_overviews, copy_band_descriptions, set_scale_metadata
from fuel_mapping.utils.runtime import utc_run_id

DEFAULT_RADIOMETRIC_CATALOGUE = (
    DEFAULT_OUTPUT_ROOT / "catalogues"
    / "radiometric_masked_catalogue.csv"
)
DEFAULT_SCENE_CATALOGUE = DEFAULT_OUTPUT_ROOT / "catalogues" / "catalogue_scenes.csv"
DEFAULT_TERRAIN_DIR = DEFAULT_OUTPUT_ROOT / "intermediate" / "dem"
DEFAULT_SLOPE_PATH = DEFAULT_TERRAIN_DIR / "copernicus_glo30_sardinia_slope_deg_utm32632.tif"
DEFAULT_ASPECT_PATH = DEFAULT_TERRAIN_DIR / "copernicus_glo30_sardinia_aspect_deg_utm32632.tif"
DEFAULT_OUTPUT_DIR = DEFAULT_OUTPUT_ROOT / "intermediate" / "planet" / "02_topographic_corrected"
DEFAULT_OUTPUT_CATALOGUE = DEFAULT_OUTPUT_ROOT / "catalogues" / "topographic_corrected_catalogue.csv"
DEFAULT_PROCESSING_SUMMARY = DEFAULT_OUTPUT_ROOT / "catalogues" / "topographic_processing_summary.csv"

OUTPUT_NODATA = 0
SR_SCALE_FACTOR = 0.0001
SLOPE_THRESHOLD_DEGREES = 10.0
MIN_COS_I = np.cos(np.deg2rad(80.0))
MAX_CORRECTION_FACTOR = 3.0
SCENE_CRS = CRS.from_epsg(32632)
SCENE_RESOLUTION = 3.0
TERRAIN_RESOLUTION = 30.0

OVERVIEW_LEVELS = [8]

OUTPUT_CATALOGUE_FIELDNAMES = ["scene_id", "output_path"]
PROCESSING_SUMMARY_FIELDNAMES = ["run_id", "scene_id", "status", "reason", "output_path", "processing_seconds"]


def output_path_for_scene(scene_id: str, output_dir: Path) -> Path:
    """Return the standard topographic correction output path for one scene."""
    return output_dir / f"{scene_id}_boa_reflectance_topocorrected.tif"


def output_profile(src: rasterio.io.DatasetReader) -> dict:
    """Create the output GeoTIFF profile for scaled topographically corrected reflectance."""
    profile = src.profile.copy()
    profile.update(
        driver="GTiff",
        dtype="uint16",
        nodata=OUTPUT_NODATA,
        compress="deflate",
        predictor=2,
        tiled=True,
        blockxsize=512,
        blockysize=512,
        bigtiff="IF_SAFER",
    )
    return profile


def print_step(scene_id: str, message: str) -> None:
    """Print one processing step for a scene."""
    print(f"    {scene_id}: {message}", flush=True)


def terrain_grid_for_scene(scene: rasterio.io.DatasetReader) -> tuple[Affine, int, int]:
    """Create a 30 m grid aligned to the Planet scene upper-left corner."""
    scale_x = TERRAIN_RESOLUTION / abs(scene.transform.a)
    scale_y = TERRAIN_RESOLUTION / abs(scene.transform.e)
    width = ceil(scene.width / scale_x)
    height = ceil(scene.height / scale_y)
    transform = scene.transform * Affine.scale(scale_x, scale_y)
    return transform, width, height


def reproject_array_to_grid(
    array: np.ndarray,
    src_transform: Affine,
    src_crs: rasterio.crs.CRS,
    dst_transform: Affine,
    dst_crs: rasterio.crs.CRS,
    dst_width: int,
    dst_height: int,
    resampling: Resampling,
) -> np.ndarray:
    """Reproject an in-memory array to a target grid."""
    destination = np.full((dst_height, dst_width), np.nan, dtype="float32")
    reproject(
        source=array,
        destination=destination,
        src_transform=src_transform,
        src_crs=src_crs,
        src_nodata=np.nan,
        dst_transform=dst_transform,
        dst_crs=dst_crs,
        dst_nodata=np.nan,
        resampling=resampling,
    )
    return destination


def terrain_illumination_30m(
    slope_path: Path,
    aspect_path: Path,
    scene: rasterio.io.DatasetReader,
    sun_elevation: float,
    sun_azimuth: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, Affine]:
    """Calculate 30 m terrain illumination variables on a scene-aligned grid."""
    terrain_transform, terrain_width, terrain_height = terrain_grid_for_scene(scene)

    with rasterio.open(slope_path) as slope_src, rasterio.open(aspect_path) as aspect_src:
        slope_deg_native = slope_src.read(1).astype("float32")
        aspect_deg_native = aspect_src.read(1).astype("float32")
        slope_deg_native = np.where(slope_deg_native == slope_src.nodata, np.nan, slope_deg_native)
        aspect_deg_native = np.where(aspect_deg_native == aspect_src.nodata, np.nan, aspect_deg_native)

        slope_rad = np.deg2rad(slope_deg_native)
        aspect_rad = np.deg2rad(aspect_deg_native)
        sun_zenith = np.deg2rad(90.0 - sun_elevation)
        sun_azimuth_rad = np.deg2rad(sun_azimuth)

        # Compute the cosine of the incidence angle (cos(i)) and the numerator base for SCS+C correction.
        cos_slope = np.cos(slope_rad)
        cos_sun_zenith = np.cos(sun_zenith)
        cos_i_native = (
            cos_slope * cos_sun_zenith
            + np.sin(slope_rad) * np.sin(sun_zenith) * np.cos(sun_azimuth_rad - aspect_rad)
        )
        numerator_base_native = cos_slope * cos_sun_zenith

        cos_i = reproject_array_to_grid(
            cos_i_native.astype("float32"),
            slope_src.transform,
            slope_src.crs,
            terrain_transform,
            scene.crs,
            terrain_width,
            terrain_height,
            Resampling.bilinear,
        )
        numerator_base = reproject_array_to_grid(
            numerator_base_native.astype("float32"),
            slope_src.transform,
            slope_src.crs,
            terrain_transform,
            scene.crs,
            terrain_width,
            terrain_height,
            Resampling.bilinear,
        )
        slope_deg = reproject_array_to_grid(
            slope_deg_native.astype("float32"),
            slope_src.transform,
            slope_src.crs,
            terrain_transform,
            scene.crs,
            terrain_width,
            terrain_height,
            Resampling.bilinear,
        )

    return cos_i, numerator_base, slope_deg, terrain_transform


def terrain_illumination_3m(
    scene: rasterio.io.DatasetReader,
    terrain_transform: Affine,
    cos_i_30m: np.ndarray,
    numerator_base_30m: np.ndarray,
    slope_30m: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Resample continuous 30 m illumination variables to the 3 m scene grid."""
    cos_i_3m = reproject_array_to_grid(
        cos_i_30m,
        terrain_transform,
        scene.crs,
        scene.transform,
        scene.crs,
        scene.width,
        scene.height,
        Resampling.bilinear,
    )
    numerator_base_3m = reproject_array_to_grid(
        numerator_base_30m,
        terrain_transform,
        scene.crs,
        scene.transform,
        scene.crs,
        scene.width,
        scene.height,
        Resampling.bilinear,
    )
    slope_3m = reproject_array_to_grid(
        slope_30m,
        terrain_transform,
        scene.crs,
        scene.transform,
        scene.crs,
        scene.width,
        scene.height,
        Resampling.bilinear,
    )
    return cos_i_3m, numerator_base_3m, slope_3m


def resample_reflectance_to_30m(
    src: rasterio.io.DatasetReader,
    band_index: int,
    terrain_transform: Affine,
    terrain_width: int,
    terrain_height: int,
) -> np.ndarray:
    # Average-downsample a 3 m reflectance band to the 30 m terrain grid.
    destination = np.full((terrain_height, terrain_width), np.nan, dtype="float32")
    reproject(
        source=rasterio.band(src, band_index),
        destination=destination,
        src_transform=src.transform,
        src_crs=src.crs,
        src_nodata=src.nodata,
        dst_transform=terrain_transform,
        dst_crs=src.crs,
        dst_nodata=np.nan,
        resampling=Resampling.average,
    )
    return destination * SR_SCALE_FACTOR

# Estimate the semi-empirical C factor for one band at 30 m scale.
def c_factor(reflectance_band_30m: np.ndarray, cos_i_30m: np.ndarray, slope_30m: np.ndarray) -> float:
    """Estimate the semi-empirical C factor for one band at 30 m scale."""
    mask = (
        np.isfinite(reflectance_band_30m)
        & np.isfinite(cos_i_30m)
        & np.isfinite(slope_30m)
        & (slope_30m > SLOPE_THRESHOLD_DEGREES)
        & (cos_i_30m >= MIN_COS_I)
    )
    if int(mask.sum()) < 1000:
        return 0.0

    x = cos_i_30m[mask].astype("float64")
    y = reflectance_band_30m[mask].astype("float64")
    # Constant illumination cannot identify a slope; constant reflectance has slope zero.
    if np.ptp(x) == 0 or np.ptp(y) == 0:
        return 0.0
    regression_slope, intercept = np.polyfit(x, y, 1)

    # If the empirical fit is unstable or physically implausible, fall back to
    # standard SCS by setting C = 0.
    if regression_slope <= 0:
        return 0.0

    c_value = intercept / regression_slope
    if not np.isfinite(c_value) or c_value <= 0:
        return 0.0
    return float(c_value)


def correct_band(
    band: np.ndarray,
    valid_mask: np.ndarray,
    correction_mask: np.ndarray,
    cos_i_3m: np.ndarray,
    numerator_base_3m: np.ndarray,
    c_value: float,
) -> np.ndarray:
    """Apply SCS+C correction to one 3 m reflectance band."""
    corrected = band.copy()
    denominator = cos_i_3m[correction_mask] + c_value
    numerator = numerator_base_3m[correction_mask] + c_value
    safe = np.isfinite(denominator) & (denominator != 0)
    corrected_values = band[correction_mask]
    correction_factor = numerator[safe] / denominator[safe]
    correction_factor = np.clip(correction_factor, 0.0, MAX_CORRECTION_FACTOR)
    corrected_values[safe] = corrected_values[safe] * correction_factor
    corrected[correction_mask] = corrected_values
    corrected[~np.isfinite(corrected)] = np.nan
    corrected[~valid_mask] = np.nan
    return corrected.astype("float32")


def scaled_reflectance(stored_band: np.ndarray, nodata: float | int | None) -> np.ndarray:
    """Convert stored uint16 scaled reflectance to float32 reflectance."""
    reflectance = stored_band.astype("float32") * SR_SCALE_FACTOR
    if nodata is not None:
        reflectance[stored_band == nodata] = np.nan
    return reflectance


def store_scaled_reflectance(reflectance: np.ndarray, valid_mask: np.ndarray) -> np.ndarray:
    """Convert float32 reflectance back to uint16 scaled reflectance."""
    stored = np.full(reflectance.shape, OUTPUT_NODATA, dtype="uint16")
    valid = valid_mask & np.isfinite(reflectance) & (reflectance > 0)
    scaled = np.rint(reflectance[valid] / SR_SCALE_FACTOR)
    stored[valid] = np.clip(scaled, 1, np.iinfo("uint16").max).astype("uint16")
    return stored


def process_scene(row: dict, scene_metadata: dict, slope_path: Path, aspect_path: Path, output_dir: Path) -> str:
    """Apply mixed-scale SCS+C topographic correction to one scene."""
    scene_id = row["scene_id"]
    input_path = resolve_project_path(row["output_path"])
    out_path = output_path_for_scene(scene_id, output_dir)

    sun_elevation = float(scene_metadata["sun_elevation"])
    sun_azimuth = float(scene_metadata["sun_azimuth"])

    with rasterio.open(input_path) as source, ExitStack() as stack:
        if source.crs is None:
            raise ValueError(f"Masked scene {scene_id} has no declared CRS: {input_path}")
        src = source
        if source.crs != SCENE_CRS:
            print_step(scene_id, f"reprojecting masked reflectance to {SCENE_CRS} at {SCENE_RESOLUTION:g} m")
            transform, width, height = calculate_default_transform(
                source.crs, SCENE_CRS, source.width, source.height, *source.bounds,
                resolution=SCENE_RESOLUTION,
            )
            src = stack.enter_context(
                WarpedVRT(
                    source,
                    crs=SCENE_CRS,
                    transform=transform,
                    width=width,
                    height=height,
                    src_nodata=source.nodata if source.nodata is not None else OUTPUT_NODATA,
                    nodata=OUTPUT_NODATA,
                    resampling=Resampling.nearest,
                )
            )

        print_step(scene_id, "calculating 30 m terrain illumination")
        cos_i_30m, numerator_base_30m, slope_30m, terrain_transform = terrain_illumination_30m(
            slope_path,
            aspect_path,
            src,
            sun_elevation,
            sun_azimuth,
        )
        terrain_height, terrain_width = cos_i_30m.shape

        print_step(scene_id, "resampling terrain variables to 3 m scene grid")
        cos_i_3m, numerator_base_3m, slope_3m = terrain_illumination_3m(
            src,
            terrain_transform,
            cos_i_30m,
            numerator_base_30m,
            slope_30m,
        )

        print_step(scene_id, "building correction mask")
        input_nodata = src.nodata if src.nodata is not None else OUTPUT_NODATA
        first_stored_band = src.read(1)
        valid_mask = first_stored_band != input_nodata
        first_band = scaled_reflectance(first_stored_band, input_nodata)
        correction_mask = (
            valid_mask
            & np.isfinite(cos_i_3m)
            & np.isfinite(numerator_base_3m)
            & np.isfinite(slope_3m)
            & (slope_3m > SLOPE_THRESHOLD_DEGREES)
            & (cos_i_3m >= MIN_COS_I)
        )

        with rasterio.open(out_path, "w", **output_profile(src)) as dst:
            copy_band_descriptions(source, dst)
            set_scale_metadata(dst, SR_SCALE_FACTOR)
            for band_index in range(1, src.count + 1):
                print_step(scene_id, f"correcting band {band_index}/{src.count}")
                if band_index == 1:
                    band = first_band
                else:
                    band = scaled_reflectance(src.read(band_index), input_nodata)

                band_30m = resample_reflectance_to_30m(
                    src,
                    band_index,
                    terrain_transform,
                    terrain_width,
                    terrain_height,
                )
                c_value = c_factor(band_30m, cos_i_30m, slope_30m)
                corrected = correct_band(band, valid_mask, correction_mask, cos_i_3m, numerator_base_3m, c_value)
                dst.write(store_scaled_reflectance(corrected, valid_mask), band_index)

    print_step(scene_id, "building overview")
    build_overviews(out_path, OVERVIEW_LEVELS)
    return display_path(out_path)


def output_catalogue_rows(radiometric_rows: list[dict], output_dir: Path) -> list[dict]:
    """List topographically corrected files that currently exist."""
    rows = []
    for row in radiometric_rows:
        out_path = output_path_for_scene(row["scene_id"], output_dir)
        if out_path.exists():
            rows.append({"scene_id": row["scene_id"], "output_path": display_path(out_path)})
    return rows


def print_progress(index: int, total: int, scene_id: str, status: str, reason: str, seconds: int) -> None:
    """Print one terminal progress line for a scene."""
    message = f"[{index}/{total}] {scene_id}: {status}"
    if reason:
        message += f" ({reason})"
    message += f" in {seconds}s"
    print(message)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Apply mixed-scale ARPS-inspired SCS+C topographic correction.")
    parser.add_argument("--radiometric-catalogue", type=Path, default=DEFAULT_RADIOMETRIC_CATALOGUE)
    parser.add_argument("--scene-catalogue", type=Path, default=DEFAULT_SCENE_CATALOGUE)
    parser.add_argument("--slope", type=Path, default=DEFAULT_SLOPE_PATH)
    parser.add_argument("--aspect", type=Path, default=DEFAULT_ASPECT_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--output-catalogue", type=Path, default=DEFAULT_OUTPUT_CATALOGUE)
    parser.add_argument("--processing-summary", type=Path, default=DEFAULT_PROCESSING_SUMMARY)
    parser.add_argument("--scene-id", help="Process only one scene_id.")
    parser.add_argument("--limit", type=int, help="Process only the first N eligible scenes.")
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="Update summary/catalogue without processing rasters.",
    )
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    radiometric_rows = read_csv(args.radiometric_catalogue)
    scene_rows = {row["scene_id"]: row for row in read_csv(args.scene_catalogue)}

    summary_rows = []
    processed_count = 0
    selected_count = 0
    run_id = utc_run_id()

    print(f"Scenes in radiometric catalogue: {len(radiometric_rows)}")

    for index, row in enumerate(radiometric_rows, start=1):
        scene_id = row["scene_id"]
        out_path = output_path_for_scene(scene_id, args.output_dir)

        if args.scene_id and scene_id != args.scene_id:
            continue
        if args.limit is not None and selected_count >= args.limit:
            break

        scene_start = perf_counter()
        selected_count += 1
        status = ""
        reason = ""
        output_path = ""

        if scene_id not in scene_rows:
            status = "skipped"
            reason = "missing scene metadata"
            summary_rows.append(
                {
                    "run_id": run_id,
                    "scene_id": scene_id,
                    "status": status,
                    "reason": reason,
                    "output_path": output_path,
                    "processing_seconds": 0,
                }
            )
            print_progress(index, len(radiometric_rows), scene_id, status, reason, 0)
            continue
        if out_path.exists() and (args.summary_only or not args.overwrite):
            with rasterio.open(out_path) as existing:
                if existing.crs != SCENE_CRS:
                    raise ValueError(
                        f"Existing corrected scene {out_path} has CRS {existing.crs}; "
                        f"expected {SCENE_CRS}. Rerun topographic correction with --overwrite "
                        "or use a new output directory."
                    )
        if args.summary_only:
            output_path = display_path(out_path) if out_path.exists() else ""
            status = "skipped_exists" if out_path.exists() else "pending"
            reason = "output already exists" if out_path.exists() else "summary-only mode"
            summary_rows.append(
                {
                    "run_id": run_id,
                    "scene_id": scene_id,
                    "status": status,
                    "reason": reason,
                    "output_path": output_path,
                    "processing_seconds": 0,
                }
            )
            print_progress(index, len(radiometric_rows), scene_id, status, reason, 0)
            continue
        if out_path.exists() and not args.overwrite:
            output_path = display_path(out_path)
            status = "skipped_exists"
            reason = "output already exists"
            summary_rows.append(
                {
                    "run_id": run_id,
                    "scene_id": scene_id,
                    "status": status,
                    "reason": reason,
                    "output_path": output_path,
                    "processing_seconds": 0,
                }
            )
            print_progress(index, len(radiometric_rows), scene_id, status, reason, 0)
            continue

        print(f"[{index}/{len(radiometric_rows)}] Processing {scene_id}...")
        output_path = process_scene(row, scene_rows[scene_id], args.slope, args.aspect, args.output_dir)
        seconds = int(round(perf_counter() - scene_start))
        processed_count += 1
        status = "processed"
        reason = ""
        summary_rows.append(
            {
                "run_id": run_id,
                "scene_id": scene_id,
                "status": status,
                "reason": reason,
                "output_path": output_path,
                "processing_seconds": seconds,
            }
        )
        print_progress(index, len(radiometric_rows), scene_id, status, reason, seconds)

    catalogue_rows = output_catalogue_rows(radiometric_rows, args.output_dir)
    append_csv(args.processing_summary, PROCESSING_SUMMARY_FIELDNAMES, summary_rows)
    write_csv(args.output_catalogue, OUTPUT_CATALOGUE_FIELDNAMES, catalogue_rows)

    print(f"Processed scenes: {processed_count}")
    print(f"Wrote summary to {display_path(args.processing_summary)}")
    print(f"Wrote catalogue to {display_path(args.output_catalogue)}")


if __name__ == "__main__":
    main()
