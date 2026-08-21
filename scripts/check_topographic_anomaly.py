"""Reproduce the local QA investigation of a red topographic artefact.

This optional development diagnostic compares the full-scene radiometric and
topographically corrected products around one fixed location. It is not a
workflow stage or an automatic pass/fail test.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import from_bounds

WORKFLOW_ROOT = Path(__file__).resolve().parents[1]
if str(WORKFLOW_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKFLOW_ROOT))

from fuel_mapping.utils.catalogue import read_csv
from fuel_mapping.utils.paths import PROJECT_ROOT, display_path

DEFAULT_SCENE_ID = "20260626_104438_70_253a"
DEFAULT_CENTER_X = 540190.0
DEFAULT_CENTER_Y = 4457446.0
DEFAULT_HALF_SIZE = 90.0
DEFAULT_RADIOMETRIC_DIR = PROJECT_ROOT / "data" / "intermediate" / "planet" / "01_radiometric_masked"
DEFAULT_TOPOGRAPHIC_DIR = PROJECT_ROOT / "data" / "intermediate" / "planet" / "02_topographic_corrected"
DEFAULT_SCENE_CATALOGUE = PROJECT_ROOT / "data" / "catalogues" / "catalogue_scenes.csv"
DEFAULT_SLOPE_PATH = PROJECT_ROOT / "data" / "intermediate" / "dem" / "copernicus_glo30_sardinia_slope_deg_utm32632.tif"
DEFAULT_ASPECT_PATH = (
    PROJECT_ROOT / "data" / "intermediate" / "dem" / "copernicus_glo30_sardinia_aspect_deg_utm32632.tif"
)
DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "data" / "catalogues" / "topographic_anomaly_check.csv"

SCALE_FACTOR = 0.0001
UINT16_MAX = np.iinfo("uint16").max


def radiometric_path(scene_id: str, directory: Path) -> Path:
    """Return the masked radiometric path for a scene."""
    return directory / f"{scene_id}_boa_reflectance_masked.tif"


def topographic_path(scene_id: str, directory: Path) -> Path:
    """Return the topographically corrected path for a scene."""
    return directory / f"{scene_id}_boa_reflectance_topocorrected.tif"


def bounds_from_center(x: float, y: float, half_size: float) -> tuple[float, float, float, float]:
    """Create a square projected-coordinate box around a center point."""
    return x - half_size, y - half_size, x + half_size, y + half_size


def scene_metadata(scene_id: str, catalogue_path: Path) -> dict:
    """Read one scene metadata row from catalogue_scenes.csv."""
    for row in read_csv(catalogue_path):
        if row["scene_id"] == scene_id:
            return row
    raise ValueError(f"scene_id not found in catalogue: {scene_id}")


def read_box(src: rasterio.io.DatasetReader, bounds: tuple[float, float, float, float]) -> np.ndarray:
    """Read all bands inside a projected coordinate box."""
    window = from_bounds(*bounds, transform=src.transform).round_offsets().round_lengths()
    return src.read(window=window)


def read_reflectance(src: rasterio.io.DatasetReader, bounds: tuple[float, float, float, float]) -> np.ndarray:
    """Read a scaled-reflectance raster window as float32 reflectance."""
    data = read_box(src, bounds).astype("float32")
    nodata = src.nodata
    if nodata is not None:
        data[data == nodata] = np.nan
    scale = src.scales[0] if src.scales and src.scales[0] else SCALE_FACTOR
    return data * scale


def single_pixel_values(src: rasterio.io.DatasetReader, x: float, y: float) -> np.ndarray:
    """Sample all bands at one projected coordinate."""
    return np.array(list(src.sample([(x, y)]))[0])


def terrain_box(path: Path, bounds: tuple[float, float, float, float]) -> np.ndarray:
    """Read one terrain raster inside a projected coordinate box."""
    with rasterio.open(path) as src:
        data = read_box(src, bounds)[0].astype("float32")
        if src.nodata is not None:
            data[data == src.nodata] = np.nan
        return data


def illumination(slope_deg: np.ndarray, aspect_deg: np.ndarray, sun_elevation: float, sun_azimuth: float) -> np.ndarray:
    """Calculate local solar illumination cos_i."""
    slope_rad = np.deg2rad(slope_deg)
    aspect_rad = np.deg2rad(aspect_deg)
    sun_zenith = np.deg2rad(90.0 - sun_elevation)
    sun_azimuth_rad = np.deg2rad(sun_azimuth)
    return (
        np.cos(slope_rad) * np.cos(sun_zenith)
        + np.sin(slope_rad) * np.sin(sun_zenith) * np.cos(sun_azimuth_rad - aspect_rad)
    )


def finite_stats(values: np.ndarray) -> tuple[float, float, float, float]:
    """Return min, max, mean, and standard deviation for finite values."""
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return np.nan, np.nan, np.nan, np.nan
    return float(np.min(finite)), float(np.max(finite)), float(np.mean(finite)), float(np.std(finite))


def band_rows(
    scene_id: str,
    before_src: rasterio.io.DatasetReader,
    before_reflectance: np.ndarray,
    after_reflectance: np.ndarray,
    before_dn: np.ndarray,
    after_dn: np.ndarray,
) -> list[dict]:
    """Build per-band anomaly comparison rows."""
    rows = []
    for band_index in range(before_src.count):
        before = before_reflectance[band_index]
        after = after_reflectance[band_index]
        valid = np.isfinite(before) & np.isfinite(after)
        ratio = np.full(before.shape, np.nan, dtype="float32")
        ratio[valid & (before != 0)] = after[valid & (before != 0)] / before[valid & (before != 0)]

        before_min, before_max, before_mean, before_std = finite_stats(before)
        after_min, after_max, after_mean, after_std = finite_stats(after)
        ratio_min, ratio_max, ratio_mean, ratio_std = finite_stats(ratio)
        band_name = before_src.descriptions[band_index] or f"band_{band_index + 1}"

        rows.append(
            {
                "scene_id": scene_id,
                "band": band_index + 1,
                "band_name": band_name,
                "valid_pixels": int(valid.sum()),
                "before_reflectance_min": f"{before_min:.6f}",
                "before_reflectance_max": f"{before_max:.6f}",
                "before_reflectance_mean": f"{before_mean:.6f}",
                "before_reflectance_std": f"{before_std:.6f}",
                "after_reflectance_min": f"{after_min:.6f}",
                "after_reflectance_max": f"{after_max:.6f}",
                "after_reflectance_mean": f"{after_mean:.6f}",
                "after_reflectance_std": f"{after_std:.6f}",
                "ratio_min": f"{ratio_min:.3f}",
                "ratio_max": f"{ratio_max:.3f}",
                "ratio_mean": f"{ratio_mean:.3f}",
                "ratio_std": f"{ratio_std:.3f}",
                "before_dn_max": int(np.nanmax(before_dn[band_index])),
                "after_dn_max": int(np.nanmax(after_dn[band_index])),
                "after_saturated_pixels": int((after_dn[band_index] == UINT16_MAX).sum()),
                "after_nodata_pixels": int((after_dn[band_index] == 0).sum()),
            }
        )
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    """Write anomaly rows to CSV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def print_compact_summary(rows: list[dict], terrain: dict, before_pixel: np.ndarray, after_pixel: np.ndarray) -> None:
    """Print the most relevant anomaly diagnostics."""
    print("Topographic anomaly check")
    print(
        "Terrain: "
        f"slope mean={terrain['slope_mean']:.2f} deg, "
        f"aspect mean={terrain['aspect_mean']:.2f} deg, "
        f"cos_i min={terrain['cos_i_min']:.3f}, "
        f"cos_i mean={terrain['cos_i_mean']:.3f}"
    )
    print("Center pixel stored DN before:", before_pixel.tolist())
    print("Center pixel stored DN after: ", after_pixel.tolist())
    for row in rows:
        if row["band_name"] in {"blue", "green", "red", "nir"}:
            print(
                f"{row['band_name']}: "
                f"before mean {row['before_reflectance_mean']}, "
                f"after mean {row['after_reflectance_mean']}, "
                f"ratio mean {row['ratio_mean']}, "
                f"ratio max {row['ratio_max']}, "
                f"saturated {row['after_saturated_pixels']}"
            )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Reproduce the optional local QA check of a suspected topographic correction anomaly."
    )
    parser.add_argument("--scene-id", default=DEFAULT_SCENE_ID)
    parser.add_argument("--x", type=float, default=DEFAULT_CENTER_X)
    parser.add_argument("--y", type=float, default=DEFAULT_CENTER_Y)
    parser.add_argument(
        "--half-size",
        type=float,
        default=DEFAULT_HALF_SIZE,
        help="Half size of the square box in meters.",
    )
    parser.add_argument("--radiometric-dir", type=Path, default=DEFAULT_RADIOMETRIC_DIR)
    parser.add_argument("--topographic-dir", type=Path, default=DEFAULT_TOPOGRAPHIC_DIR)
    parser.add_argument("--scene-catalogue", type=Path, default=DEFAULT_SCENE_CATALOGUE)
    parser.add_argument("--slope", type=Path, default=DEFAULT_SLOPE_PATH)
    parser.add_argument("--aspect", type=Path, default=DEFAULT_ASPECT_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    bounds = bounds_from_center(args.x, args.y, args.half_size)
    metadata = scene_metadata(args.scene_id, args.scene_catalogue)
    sun_elevation = float(metadata["sun_elevation"])
    sun_azimuth = float(metadata["sun_azimuth"])

    before_path = radiometric_path(args.scene_id, args.radiometric_dir)
    after_path = topographic_path(args.scene_id, args.topographic_dir)

    slope = terrain_box(args.slope, bounds)
    aspect = terrain_box(args.aspect, bounds)
    cos_i = illumination(slope, aspect, sun_elevation, sun_azimuth)
    terrain = {
        "slope_mean": float(np.nanmean(slope)),
        "aspect_mean": float(np.nanmean(aspect)),
        "cos_i_min": float(np.nanmin(cos_i)),
        "cos_i_mean": float(np.nanmean(cos_i)),
    }

    with rasterio.open(before_path) as before_src, rasterio.open(after_path) as after_src:
        before_dn = read_box(before_src, bounds)
        after_dn = read_box(after_src, bounds)
        before_reflectance = read_reflectance(before_src, bounds)
        after_reflectance = read_reflectance(after_src, bounds)
        before_pixel = single_pixel_values(before_src, args.x, args.y)
        after_pixel = single_pixel_values(after_src, args.x, args.y)
        rows = band_rows(args.scene_id, before_src, before_reflectance, after_reflectance, before_dn, after_dn)

    write_csv(args.output, rows)
    print_compact_summary(rows, terrain, before_pixel, after_pixel)
    print(f"Wrote anomaly table to {display_path(args.output)}")


if __name__ == "__main__":
    main()
