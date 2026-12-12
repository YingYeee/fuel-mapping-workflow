from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np
import rasterio

WORKFLOW_ROOT = Path(__file__).resolve().parents[1]
if str(WORKFLOW_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKFLOW_ROOT))

from fuel_mapping.utils.catalogue import read_csv
from fuel_mapping.utils.paths import PROJECT_ROOT, display_path, resolve_project_path

DEFAULT_CATALOGUE_PATH = PROJECT_ROOT / "data" / "catalogues" / "catalogue_scenes.csv"
DEFAULT_REPORT_PATH = PROJECT_ROOT / "data" / "catalogues" / "validation_report.csv"

EXPECTED_SR_BANDS = 8
EXPECTED_UDM2_BANDS = 8
MAX_SAMPLE_SIZE = 512

REPORT_FIELDNAMES = [
    "scene_id",
    "valid",
    "errors",
    "warnings",
]

CATALOGUE_REQUIRED_FIELDS = [
    "scene_id",
    "sr_path",
    "udm2_path",
    "metadata_path",
    "usable",
]

METADATA_REQUIRED_FIELDS = [
    "acquired",
    "cloud_cover",
    "clear_percent",
    "ground_control",
    "quality_category",
    "sun_elevation",
    "sun_azimuth",
]


def read_json(path: Path) -> dict:
    """Read a JSON file into a dictionary."""
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def sample_raster(src: rasterio.io.DatasetReader) -> np.ndarray:
    """Read a downsampled raster sample for quick value checks."""
    out_height = min(MAX_SAMPLE_SIZE, src.height)
    out_width = min(MAX_SAMPLE_SIZE, src.width)
    return src.read(
        out_shape=(src.count, out_height, out_width),
        resampling=rasterio.enums.Resampling.nearest,
    )


def sample_min_max(sample: np.ndarray) -> tuple[float, float]:
    """Calculate min and max values, ignoring NaN values."""
    return float(np.nanmin(sample)), float(np.nanmax(sample))

# Check that the catalogue row contains a non-empty scene ID, SR path, UDM2 path,
# metadata path, and usable flag.
def validate_catalogue_fields(row: dict, errors: list[str]) -> bool:
    """Check fields required from the catalogue row."""
    for field in CATALOGUE_REQUIRED_FIELDS:
        if field not in row or row[field] == "":
            errors.append(f"catalogue missing field: {field}")
    return not errors

# Check that the scene metadata file exists and contains the required acquisition,
# quality, and sun-angle fields.
def validate_metadata(row: dict, errors: list[str]) -> None:
    """Check that Planet metadata exists and contains required fields."""
    metadata_path = resolve_project_path(row["metadata_path"]).resolve()

    if not metadata_path.exists():
        errors.append("metadata JSON missing")
        return

    props = read_json(metadata_path)["properties"]
    for field in METADATA_REQUIRED_FIELDS:
        if field not in props:
            errors.append(f"metadata missing field: {field}")

# Open the SR and UDM2 rasters and check their band counts, grid alignment, UDM2
# data type, SR NoData setting, and sampled pixel values.
def validate_rasters(row: dict, errors: list[str], warnings: list[str]) -> None:
    """Check that SR and UDM2 rasters are readable and spatially aligned."""
    sr_path = resolve_project_path(row["sr_path"]).resolve()
    udm2_path = resolve_project_path(row["udm2_path"]).resolve()

    if not sr_path.exists():
        errors.append("SR file missing")
        return
    if not udm2_path.exists():
        errors.append("UDM2 file missing")
        return

    with rasterio.open(sr_path) as sr, rasterio.open(udm2_path) as udm2:
        if sr.count != EXPECTED_SR_BANDS:
            errors.append(f"SR band count is {sr.count}, expected {EXPECTED_SR_BANDS}")
        if udm2.count != EXPECTED_UDM2_BANDS:
            errors.append(f"UDM2 band count is {udm2.count}, expected {EXPECTED_UDM2_BANDS}")

        # Check that SR and UDM2 share the same CRS, shape, and transform so pixels
        # at the same row and column refer to the same ground location.
        if sr.crs != udm2.crs:
            errors.append("SR and UDM2 CRS differ")
        if (sr.width, sr.height) != (udm2.width, udm2.height):
            errors.append("SR and UDM2 shape differ")
        if sr.transform != udm2.transform:
            errors.append("SR and UDM2 transform differ")

        if not np.issubdtype(np.dtype(udm2.dtypes[0]), np.integer):
            errors.append("UDM2 dtype is not integer")
        if sr.nodata is None:
            warnings.append("SR nodata missing")

        sr_min, sr_max = sample_min_max(sample_raster(sr))
        udm2_min, _ = sample_min_max(sample_raster(udm2))

        if sr_max == 0:
            errors.append("SR sample is all zero")
        if sr_min < 0:
            warnings.append(f"SR sample has negative values: min={sr_min:g}")
        if udm2_min < 0:
            errors.append(f"UDM2 sample has negative values: min={udm2_min:g}")


def validate_row(row: dict) -> dict:
    """Validate one catalogue row and return a report row."""
    errors: list[str] = []
    warnings: list[str] = []

    if validate_catalogue_fields(row, errors):
        validate_metadata(row, errors)
        validate_rasters(row, errors, warnings)

    return {
        "scene_id": row.get("scene_id", ""),
        "valid": "yes" if not errors else "no",
        "errors": " | ".join(errors),
        "warnings": " | ".join(warnings),
    }


def write_report(path: Path, rows: list[dict]) -> None:
    """Write validation results to CSV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=REPORT_FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate Planet SR/UDM2 inputs listed in the Sardinia-full catalogue."
    )
    parser.add_argument("--catalogue", type=Path, default=DEFAULT_CATALOGUE_PATH)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT_PATH)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    rows = [validate_row(row) for row in read_csv(args.catalogue)]
    write_report(args.report, rows)

    valid_count = sum(1 for row in rows if row["valid"] == "yes")
    print(f"Validated {len(rows)} scenes")
    print(f"Valid scenes: {valid_count}")
    print(f"Invalid scenes: {len(rows) - valid_count}")
    print(f"Wrote report to {display_path(args.report)}")

if __name__ == "__main__":
    main()
