"""Compare local before/after topographic-correction variability.

This optional descriptive QA script uses two fixed development boxes. It does
not provide an independent validation result or a universal pass/fail test, and
it is not part of the unified workflow.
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

from fuel_mapping.utils.paths import PROJECT_ROOT, display_path

DEFAULT_SCENE_ID = "20260629_101056_36_255c"
DEFAULT_RADIOMETRIC_DIR = PROJECT_ROOT / "data" / "intermediate" / "planet" / "01_radiometric_masked"
DEFAULT_TOPOGRAPHIC_DIR = PROJECT_ROOT / "data" / "intermediate" / "planet" / "02_topographic_corrected"
DEFAULT_SLOPE_PATH = PROJECT_ROOT / "data" / "intermediate" / "dem" / "copernicus_glo30_sardinia_slope_deg_utm32632.tif"
DEFAULT_ASPECT_PATH = (
    PROJECT_ROOT / "data" / "intermediate" / "dem" / "copernicus_glo30_sardinia_aspect_deg_utm32632.tif"
)
DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "data" / "catalogues" / "topographic_cv_check.csv"
DEFAULT_SCALE_FACTOR = 0.0001

BOXES = {
    "shaded_bare_ground": (528621.0, 4466333.0, 528788.0, 4466463.0),
    "sunlit_forest": (528539.0, 4467297.0, 528645.0, 4467384.0),
}


def radiometric_path(scene_id: str, directory: Path) -> Path:
    """Return the masked radiometric input path for a scene."""
    return directory / f"{scene_id}_boa_reflectance_masked.tif"


def topographic_path(scene_id: str, directory: Path) -> Path:
    """Return the topographically corrected output path for a scene."""
    return directory / f"{scene_id}_boa_reflectance_topocorrected.tif"


def read_box(src: rasterio.io.DatasetReader, bounds: tuple[float, float, float, float]) -> np.ndarray:
    """Read all bands inside a projected coordinate box."""
    window = from_bounds(*bounds, transform=src.transform).round_offsets().round_lengths()
    return src.read(window=window).astype("float32")


def read_reflectance_box(src: rasterio.io.DatasetReader, bounds: tuple[float, float, float, float]) -> np.ndarray:
    """Read a box and convert scaled reflectance to float32 reflectance."""
    data = read_box(src, bounds)
    scale = src.scales[0] if src.scales and src.scales[0] else DEFAULT_SCALE_FACTOR
    if src.nodata is not None:
        data[data == src.nodata] = np.nan
    return data * scale


def band_statistics(before: np.ndarray, after: np.ndarray) -> tuple[float, float, float, float, float, float, int]:
    """Calculate before/after mean, standard deviation, and CV for one band."""
    valid = np.isfinite(before) & np.isfinite(after)

    before_values = before[valid].astype("float64")
    after_values = after[valid].astype("float64")
    count = int(before_values.size)
    if count == 0:
        return np.nan, np.nan, np.nan, np.nan, np.nan, np.nan, 0

    before_mean = float(np.mean(before_values))
    before_std = float(np.std(before_values))
    after_mean = float(np.mean(after_values))
    after_std = float(np.std(after_values))
    before_cv = before_std / before_mean if before_mean != 0 else np.nan
    after_cv = after_std / after_mean if after_mean != 0 else np.nan
    return before_mean, before_std, before_cv, after_mean, after_std, after_cv, count


def terrain_summary(path: Path, bounds: tuple[float, float, float, float]) -> float:
    """Calculate the mean value of a terrain raster inside a box."""
    with rasterio.open(path) as src:
        data = read_box(src, bounds)[0]
        values = data[np.isfinite(data)]
        if src.nodata is not None:
            values = values[values != src.nodata]
        return float(np.mean(values))


def qa_rows(
    scene_id: str,
    before_path: Path,
    after_path: Path,
    slope_path: Path,
    aspect_path: Path,
) -> list[dict]:
    """Build CV comparison rows for the default topographic QA boxes."""
    rows = []
    with rasterio.open(before_path) as before_src, rasterio.open(after_path) as after_src:
        for box_name, bounds in BOXES.items():
            before_data = read_reflectance_box(before_src, bounds)
            after_data = read_reflectance_box(after_src, bounds)
            slope_mean = terrain_summary(slope_path, bounds)
            aspect_mean = terrain_summary(aspect_path, bounds)

            for band_index in range(before_src.count):
                before_mean, before_std, before_cv, after_mean, after_std, after_cv, valid_pixels = band_statistics(
                    before_data[band_index],
                    after_data[band_index],
                )
                cv_change_percent = ((after_cv - before_cv) / before_cv) * 100 if before_cv != 0 else np.nan
                mean_change_percent = ((after_mean - before_mean) / before_mean) * 100 if before_mean != 0 else np.nan
                band_name = before_src.descriptions[band_index] or f"band_{band_index + 1}"

                rows.append(
                    {
                        "scene_id": scene_id,
                        "box_name": box_name,
                        "band": band_index + 1,
                        "band_name": band_name,
                        "valid_pixels": valid_pixels,
                        "slope_mean_deg": f"{slope_mean:.2f}",
                        "aspect_mean_deg": f"{aspect_mean:.2f}",
                        "mean_before": f"{before_mean:.6f}",
                        "std_before": f"{before_std:.6f}",
                        "cv_before": f"{before_cv:.6f}",
                        "mean_after": f"{after_mean:.6f}",
                        "std_after": f"{after_std:.6f}",
                        "cv_after": f"{after_cv:.6f}",
                        "mean_change_percent": f"{mean_change_percent:.2f}",
                        "cv_change_percent": f"{cv_change_percent:.2f}",
                    }
                )
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    """Write QA rows to CSV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def print_summary(rows: list[dict]) -> None:
    """Print a compact terminal summary."""
    print("Topographic correction CV check")
    for row in rows:
        if row["band_name"] not in {"red", "nir"}:
            continue
        print(
            f"{row['box_name']} {row['band_name']}: "
            f"mean {row['mean_before']} -> {row['mean_after']} "
            f"({row['mean_change_percent']}%), "
            f"CV {row['cv_before']} -> {row['cv_after']} "
            f"({row['cv_change_percent']}%)"
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run an optional descriptive before/after CV check in two fixed development boxes."
    )
    parser.add_argument("--scene-id", default=DEFAULT_SCENE_ID)
    parser.add_argument("--radiometric-dir", type=Path, default=DEFAULT_RADIOMETRIC_DIR)
    parser.add_argument("--topographic-dir", type=Path, default=DEFAULT_TOPOGRAPHIC_DIR)
    parser.add_argument("--slope", type=Path, default=DEFAULT_SLOPE_PATH)
    parser.add_argument("--aspect", type=Path, default=DEFAULT_ASPECT_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    before_path = radiometric_path(args.scene_id, args.radiometric_dir)
    after_path = topographic_path(args.scene_id, args.topographic_dir)

    rows = qa_rows(args.scene_id, before_path, after_path, args.slope, args.aspect)
    write_csv(args.output, rows)
    print_summary(rows)
    print(f"Wrote QA table to {display_path(args.output)}")


if __name__ == "__main__":
    main()
