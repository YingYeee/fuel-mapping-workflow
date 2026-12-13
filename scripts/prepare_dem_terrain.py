from __future__ import annotations

import argparse
import csv
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.warp import calculate_default_transform, reproject

WORKFLOW_ROOT = Path(__file__).resolve().parents[1]
if str(WORKFLOW_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKFLOW_ROOT))

from fuel_mapping.utils.paths import DEFAULT_OUTPUT_ROOT, PROJECT_ROOT, display_path

DEFAULT_DEM_PATH = PROJECT_ROOT / "data" / "raw" / "dem" / "copernicus_glo30_sardinia_dsm.tif"
DEFAULT_OUTPUT_DIR = DEFAULT_OUTPUT_ROOT / "intermediate" / "dem"
DEFAULT_CATALOGUE_PATH = DEFAULT_OUTPUT_ROOT / "catalogues" / "terrain_catalogue.csv"

TARGET_CRS = "EPSG:32632"
TARGET_RESOLUTION = 30.0
OUTPUT_NODATA = -9999.0

DSM_NAME = "copernicus_glo30_sardinia_dsm_utm32632.tif"
SLOPE_NAME = "copernicus_glo30_sardinia_slope_deg_utm32632.tif"
ASPECT_NAME = "copernicus_glo30_sardinia_aspect_deg_utm32632.tif"


def write_single_band(path: Path, data: np.ndarray, profile: dict, description: str) -> None:
    """Write one float32 GeoTIFF band."""
    out_profile = profile.copy()
    out_profile.update(dtype="float32", count=1, nodata=OUTPUT_NODATA, compress="deflate")
    data = np.where(np.isfinite(data), data, OUTPUT_NODATA).astype("float32")
    with rasterio.open(path, "w", **out_profile) as dst:
        dst.write(data, 1)
        dst.set_band_description(1, description)


def set_band_description(path: Path, description: str) -> None:
    """Set the single-band description for a GDAL-generated raster."""
    with rasterio.open(path, "r+") as dst:
        dst.set_band_description(1, description)

# Run gdaldem slope/aspect.
def run_gdaldem(mode: str, dem_path: Path, output_path: Path, description: str) -> None:
    """Run gdaldem slope/aspect using the same terrain convention as QGIS."""
    gdaldem = shutil.which("gdaldem")
    if gdaldem is None:
        raise RuntimeError("gdaldem is not available on PATH")

    if output_path.exists():
        output_path.unlink()

    subprocess.run(
        [
            gdaldem,
            mode,
            str(dem_path),
            str(output_path),
            "-of",
            "GTiff",
            "-compute_edges",
            "-co",
            "COMPRESS=DEFLATE",
            "-co",
            "TILED=YES",
            "-co",
            "BIGTIFF=IF_SAFER",
        ],
        check=True,
    )
    set_band_description(output_path, description)


def write_catalogue(catalogue_path: Path, paths: dict[str, Path], width: int, height: int) -> None:
    """Write a small catalogue for prepared DEM terrain products."""
    rows = []
    for product, path in paths.items():
        rows.append(
            {
                "product": product,
                "path": display_path(path),
                "crs": TARGET_CRS,
                "resolution_x": TARGET_RESOLUTION,
                "resolution_y": TARGET_RESOLUTION,
                "width": width,
                "height": height,
                "nodata": OUTPUT_NODATA,
            }
        )

    catalogue_path.parent.mkdir(parents=True, exist_ok=True)
    with catalogue_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare 30 m DEM, slope, and aspect inputs for topographic correction."
    )
    parser.add_argument("--dem", type=Path, default=DEFAULT_DEM_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--catalogue", type=Path, default=DEFAULT_CATALOGUE_PATH)
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    dsm_path = output_dir / DSM_NAME
    slope_path = output_dir / SLOPE_NAME
    aspect_path = output_dir / ASPECT_NAME

    outputs = (dsm_path, slope_path, aspect_path)
    if all(path.exists() for path in outputs) and not args.overwrite:
        with rasterio.open(dsm_path) as src:
            write_catalogue(
                args.catalogue,
                {"dem_m": dsm_path, "slope_deg": slope_path, "aspect_deg": aspect_path},
                src.width,
                src.height,
            )
        print(f"Reusing existing terrain outputs in {display_path(output_dir)}")
        return
    if any(path.exists() for path in outputs) and not args.overwrite:
        raise FileExistsError("Only part of the terrain output set exists; rerun with --overwrite.")

    with rasterio.open(args.dem) as src:
        transform, width, height = calculate_default_transform(
            src.crs,
            TARGET_CRS,
            src.width,
            src.height,
            *src.bounds,
            resolution=TARGET_RESOLUTION,
        )
        profile = src.profile.copy()
        profile.update(crs=TARGET_CRS, transform=transform, width=width, height=height)

        dem_utm = np.full((height, width), OUTPUT_NODATA, dtype="float32")
        reproject(
            source=rasterio.band(src, 1),
            destination=dem_utm,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=transform,
            dst_crs=TARGET_CRS,
            dst_nodata=OUTPUT_NODATA,
            resampling=Resampling.bilinear,
        )

    write_single_band(dsm_path, dem_utm, profile, "dem_m")
    run_gdaldem("slope", dsm_path, slope_path, "slope_deg")
    run_gdaldem("aspect", dsm_path, aspect_path, "aspect_deg")
    write_catalogue(
        args.catalogue,
        {"dem_m": dsm_path, "slope_deg": slope_path, "aspect_deg": aspect_path},
        width,
        height,
    )

    print(f"Wrote DEM to {display_path(dsm_path)}")
    print(f"Wrote slope to {display_path(slope_path)}")
    print(f"Wrote aspect to {display_path(aspect_path)}")
    print(f"Wrote catalogue to {display_path(args.catalogue)}")


if __name__ == "__main__":
    main()
