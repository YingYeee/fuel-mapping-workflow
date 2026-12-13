from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
import sys
from pathlib import Path
from time import perf_counter
from xml.etree import ElementTree as ET

import numpy as np
import rasterio
from rasterio.windows import Window

WORKFLOW_ROOT = Path(__file__).resolve().parents[2]
if str(WORKFLOW_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKFLOW_ROOT))

from fuel_mapping.utils.catalogue import append_csv, read_csv, write_csv
from fuel_mapping.utils.paths import DEFAULT_OUTPUT_ROOT, display_path, resolve_project_path
from fuel_mapping.utils.raster import build_overviews
from fuel_mapping.utils.runtime import utc_run_id
from fuel_mapping.utils.products import check_readable, publish, request_record, reusable
from fuel_mapping.utils.land_mask import LandMask, mask_options, validate_mask_options

try:
    from numba import njit, prange

    NUMBA_AVAILABLE = True
except ImportError:  # Small-array fallback for tests; not suitable for full rasters.
    NUMBA_AVAILABLE = False

    def njit(*args, **kwargs):  # type: ignore[no-untyped-def]
        def decorator(function):  # type: ignore[no-untyped-def]
            return function

        return decorator

    prange = range  # type: ignore[assignment]


DEFAULT_INPUT_CATALOGUE = DEFAULT_OUTPUT_ROOT / "catalogues" / "temporal_composite_catalogue.csv"
DEFAULT_OUTPUT_DIR = DEFAULT_OUTPUT_ROOT / "processed" / "planet" / "features"
DEFAULT_OUTPUT_CATALOGUE = DEFAULT_OUTPUT_ROOT / "catalogues" / "feature_catalogue.csv"
DEFAULT_PROCESSING_SUMMARY = DEFAULT_OUTPUT_ROOT / "catalogues" / "feature_processing_summary.csv"
DEFAULT_QUANTIZATION_PARAMETERS = DEFAULT_OUTPUT_ROOT / "catalogues" / "feature_quantization_parameters.json"

INPUT_NODATA = 0
OUTPUT_NODATA = -9999.0
SR_SCALE_FACTOR = 0.0001
DERIVED_BAND_NAMES = (
    "ndvi",
    "ndre",
    "glcm_contrast",
    "glcm_homogeneity",
    "glcm_entropy",
    "scgd",
)
STANDARD_BAND_NAMES = (
    "coastal_blue",
    "blue",
    "green_i",
    "green",
    "yellow",
    "red",
    "rededge",
    "nir",
)

DERIVED_FILENAME = "derived_features.tif"
STACK_FILENAME = "feature_stack.vrt"
CATALOGUE_FILENAME = "feature_catalogue.csv"
SUMMARY_FILENAME = "feature_processing_summary.csv"
QUANTIZATION_FILENAME = "quantization_parameters.json"

CATALOGUE_FIELDNAMES = [
    "feature_name",
    "feature_group",
    "source_band",
    "formula",
    "window_size",
    "gray_levels",
    "output_band",
    "source_path",
    "output_path",
]
SUMMARY_FIELDNAMES = [
    "run_id",
    "status",
    "reason",
    "input_path",
    "observation_count_path",
    "output_path",
    "width",
    "height",
    "min_observations",
    "index_valid_pixels",
    "glcm_valid_pixels",
    "scgd_valid_pixels",
    "processing_seconds",
]


def catalogue_inputs(catalogue_path: Path) -> tuple[Path, Path]:
    """Read the single current temporal composite from its catalogue."""
    rows = read_csv(catalogue_path)
    if len(rows) != 1:
        raise ValueError(
            f"Expected exactly one current temporal composite in {catalogue_path}; found {len(rows)}. "
            "Pass --input-composite and --observation-count explicitly."
        )
    row = rows[0]
    return resolve_project_path(row["output_path"]), resolve_project_path(row["observation_count_path"])


def resolve_inputs(args: argparse.Namespace) -> tuple[Path, Path]:
    """Resolve explicit input paths or fall back to the temporal catalogue."""
    if (args.input_composite is None) != (args.observation_count is None):
        raise ValueError("Pass --input-composite and --observation-count together.")
    if args.input_composite is not None:
        return args.input_composite.resolve(), args.observation_count.resolve()
    return catalogue_inputs(args.input_catalogue)


def band_indices(descriptions: tuple[str | None, ...]) -> dict[str, int]:
    """Map required SuperDove band descriptions to one-based raster indexes."""
    # Find Red, Red Edge, and NIR by name, with bands 6, 7, and 8 as the fallback.
    normalized = {str(name).strip().lower(): index for index, name in enumerate(descriptions, start=1) if name}
    aliases = {
        "red": ("red",),
        "rededge": ("rededge", "red_edge", "red edge"),
        "nir": ("nir", "near_infrared", "near infrared"),
    }
    result: dict[str, int] = {}
    for key, candidates in aliases.items():
        result[key] = next((normalized[name] for name in candidates if name in normalized), 0)

    if all(result.values()):
        return result
    if len(descriptions) == 8:
        return {"red": 6, "rededge": 7, "nir": 8}
    raise ValueError(f"Could not identify Red, Red Edge and NIR bands from descriptions: {descriptions}")


def validate_inputs(composite_path: Path, count_path: Path) -> dict[str, int]:
    """Validate raster alignment, band count and the required SuperDove bands."""
    if not composite_path.exists():
        raise FileNotFoundError(composite_path)
    if not count_path.exists():
        raise FileNotFoundError(count_path)

    with rasterio.open(composite_path) as composite, rasterio.open(count_path) as count:
        if composite.count != 8:
            raise ValueError(f"Expected an 8-band SuperDove composite; found {composite.count} bands.")
        if any(dtype != "uint16" for dtype in composite.dtypes):
            raise ValueError(f"Expected uint16 scaled reflectance; found data types {composite.dtypes}.")
        if composite.nodata != INPUT_NODATA:
            raise ValueError(f"Expected composite nodata={INPUT_NODATA}; found {composite.nodata}.")
        if any(not math.isclose(scale, SR_SCALE_FACTOR, rel_tol=0.0, abs_tol=1e-8) for scale in composite.scales):
            raise ValueError(f"Expected reflectance scale {SR_SCALE_FACTOR}; found scales {composite.scales}.")
        if count.count not in (1, composite.count):
            raise ValueError(f"Observation-count raster has {count.count} bands; expected 1 or {composite.count}.")
        if (composite.width, composite.height) != (count.width, count.height):
            raise ValueError("Composite and observation-count raster sizes differ.")
        if composite.crs != count.crs or composite.transform != count.transform:
            raise ValueError("Composite and observation-count rasters are not on the same grid.")
        return band_indices(composite.descriptions)


def parse_processing_window(values: list[int] | None, width: int, height: int) -> Window:
    """Return the full raster or a validated user-selected processing window."""
    if values is None:
        return Window(0, 0, width, height)
    col_off, row_off, window_width, window_height = values
    if min(col_off, row_off) < 0 or min(window_width, window_height) <= 0:
        raise ValueError("Processing-window offsets must be non-negative and dimensions must be positive.")
    if col_off + window_width > width or row_off + window_height > height:
        raise ValueError("Processing window extends beyond the input raster.")
    return Window(col_off, row_off, window_width, window_height)


def iter_core_windows(processing_window: Window, tile_size: int):
    """Yield non-overlapping core windows covering the selected output grid."""
    col_start = int(processing_window.col_off)
    row_start = int(processing_window.row_off)
    total_width = int(processing_window.width)
    total_height = int(processing_window.height)
    for local_row in range(0, total_height, tile_size):
        height = min(tile_size, total_height - local_row)
        for local_col in range(0, total_width, tile_size):
            width = min(tile_size, total_width - local_col)
            source_window = Window(col_start + local_col, row_start + local_row, width, height)
            output_window = Window(local_col, local_row, width, height)
            yield source_window, output_window


def expanded_window(core: Window, halo: int) -> Window:
    """Add a fixed halo around a core processing window."""
    return Window(
        int(core.col_off) - halo,
        int(core.row_off) - halo,
        int(core.width) + 2 * halo,
        int(core.height) + 2 * halo,
    )

# Keep a pixel for feature extraction only if its lowest valid-date count across the eight bands meets min_observations.
def read_relevant_data(
    composite: rasterio.io.DatasetReader,
    count: rasterio.io.DatasetReader,
    window: Window,
    indexes: dict[str, int],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Read Red, Red Edge, NIR and the minimum observation count across bands."""
    data = composite.read(
        [indexes["red"], indexes["rededge"], indexes["nir"]],
        window=window,
        boundless=True,
        fill_value=INPUT_NODATA,
    )
    count_data = count.read(window=window, boundless=True, fill_value=0)
    observations = count_data.min(axis=0) if count.count > 1 else count_data[0]
    red, rededge, nir = data
    return red, rededge, nir, observations


def relevant_valid_mask(
    red: np.ndarray,
    rededge: np.ndarray,
    nir: np.ndarray,
    observations: np.ndarray,
    min_observations: int = 2,
    land_valid: np.ndarray | None = None,
) -> np.ndarray:
    """Require valid source bands and the configured temporal-observation threshold."""
    # Keep pixels with valid reflectance, enough dates, and a passing land mask if one is supplied.
    return (
        (red != INPUT_NODATA)
        & (rededge != INPUT_NODATA)
        & (nir != INPUT_NODATA)
        & (observations >= min_observations)
        & (land_valid if land_valid is not None else True)
    )


def exact_histogram_percentiles(
    composite: rasterio.io.DatasetReader,
    count: rasterio.io.DatasetReader,
    indexes: dict[str, int],
    processing_window: Window,
    tile_size: int,
    lower_percentile: float,
    upper_percentile: float,
    min_observations: int,
    land_mask: LandMask | None = None,
) -> tuple[float, float, int]:
    """Calculate exact integer NIR percentiles using a memory-efficient histogram."""
    # Count valid NIR values across tiles to find one pair of percentile limits for the whole area.
    histogram = np.zeros(np.iinfo(np.uint16).max + 1, dtype=np.uint64)
    valid_count = 0
    for core, _ in iter_core_windows(processing_window, tile_size):
        red, rededge, nir, observations = read_relevant_data(composite, count, core, indexes)
        valid = relevant_valid_mask(red, rededge, nir, observations, min_observations,
                                    land_mask.read(core) if land_mask else None)
        values = nir[valid]
        if values.size:
            histogram += np.bincount(values.astype(np.uint16), minlength=histogram.size).astype(np.uint64)
            valid_count += int(values.size)

    if valid_count == 0:
        raise ValueError("No valid pixels were found for NIR quantization.")

    cumulative = np.cumsum(histogram)
    lower_rank = lower_percentile / 100.0 * (valid_count - 1)
    upper_rank = upper_percentile / 100.0 * (valid_count - 1)
    lower = float(np.searchsorted(cumulative, lower_rank + 1, side="left"))
    upper = float(np.searchsorted(cumulative, upper_rank + 1, side="left"))
    if upper <= lower:
        raise ValueError(f"Invalid NIR quantization limits: lower={lower}, upper={upper}.")
    return lower, upper, valid_count

# Quantize NIR to a fixed number of levels with shared global limits.
def quantize_nir(nir: np.ndarray, valid: np.ndarray, lower: float, upper: float, levels: int) -> np.ndarray:
    """Quantize NIR to a fixed number of levels with shared global limits."""
    scaled = (nir.astype(np.float32) - lower) / (upper - lower)
    quantized = np.floor(np.clip(scaled, 0.0, 1.0) * levels).astype(np.int16)
    quantized = np.minimum(quantized, levels - 1).astype(np.uint8)
    # Use 0 as a placeholder for invalid pixels and keep their validity in the separate mask.
    quantized[~valid] = 0
    return quantized

# Prepare the normalized-difference indices, GLCM features and SCGD feature for the core tile and write to the output.
def normalized_difference(
    first: np.ndarray,
    second: np.ndarray,
    valid: np.ndarray,
    scale_factor: float,
) -> np.ndarray:
    """Calculate a normalized-difference index and preserve output nodata."""
    # Convert the stored values to reflectance before calculating NDVI or NDRE.
    first_reflectance = first.astype(np.float32) * scale_factor
    second_reflectance = second.astype(np.float32) * scale_factor
    denominator = first_reflectance + second_reflectance
    output = np.full(first.shape, OUTPUT_NODATA, dtype=np.float32)
    calculate = valid & (np.abs(denominator) > 1e-8)
    output[calculate] = (first_reflectance[calculate] - second_reflectance[calculate]) / denominator[calculate]
    return output


def valid_integral_image(valid: np.ndarray) -> np.ndarray:
    """Build a padded integral image for constant-time valid-window checks."""
    integral = np.zeros((valid.shape[0] + 1, valid.shape[1] + 1), dtype=np.int32)
    integral[1:, 1:] = np.cumsum(np.cumsum(valid.astype(np.int32), axis=0), axis=1)
    return integral


def snake_paths(window_size: int) -> tuple[np.ndarray, np.ndarray]:
    """Return the four SCGD snake paths described by Wei et al. (2024)."""
    if window_size % 2 == 0 or window_size < 3:
        raise ValueError("SCGD window size must be an odd integer >= 3.")

    paths: list[list[tuple[int, int]]] = []

    # Start R1 at the top left and alternate left-to-right and right-to-left rows.
    r1: list[tuple[int, int]] = []
    for row in range(window_size):
        columns = range(window_size) if row % 2 == 0 else range(window_size - 1, -1, -1)
        r1.extend((row, column) for column in columns)
    paths.append(r1)

    # Start C1 at the top left and alternate downward and upward columns.
    c1: list[tuple[int, int]] = []
    for column in range(window_size):
        rows = range(window_size) if column % 2 == 0 else range(window_size - 1, -1, -1)
        c1.extend((row, column) for row in rows)
    paths.append(c1)

    # Start R2 at the top right and alternate right-to-left and left-to-right rows.
    r2: list[tuple[int, int]] = []
    for row in range(window_size):
        columns = range(window_size - 1, -1, -1) if row % 2 == 0 else range(window_size)
        r2.extend((row, column) for column in columns)
    paths.append(r2)

    # Start C2 at the top right and snake down and up through the columns from right to left.
    c2: list[tuple[int, int]] = []
    reverse_columns = list(range(window_size - 1, -1, -1))
    for sequence_index, column in enumerate(reverse_columns):
        rows = range(window_size) if sequence_index % 2 == 0 else range(window_size - 1, -1, -1)
        c2.extend((row, column) for row in rows)
    paths.append(c2)

    rows = np.asarray([[position[0] for position in path] for path in paths], dtype=np.int16)
    columns = np.asarray([[position[1] for position in path] for path in paths], dtype=np.int16)
    return rows, columns


@njit(cache=True, inline="always")
def _rectangle_sum(integral: np.ndarray, top: int, left: int, bottom: int, right: int) -> int:
    """Return the sum of an inclusive rectangle from a padded integral image."""
    return int(
        integral[bottom + 1, right + 1]
        - integral[top, right + 1]
        - integral[bottom + 1, left]
        + integral[top, left]
    )


@njit(cache=True, inline="always")
def _update_glcm_code(
    histogram: np.ndarray,
    direction: int,
    code: int,
    delta: int,
    count_log_count: np.ndarray,
    contrast_weight: np.ndarray,
    homogeneity_weight: np.ndarray,
    entropy_sums: np.ndarray,
    contrast_sums: np.ndarray,
    homogeneity_sums: np.ndarray,
) -> None:
    """Update one GLCM bin and all incrementally maintained statistics."""
    old_count = histogram[direction, code]
    new_count = old_count + delta
    histogram[direction, code] = new_count
    entropy_sums[direction] += count_log_count[new_count] - count_log_count[old_count]
    contrast_sums[direction] += delta * contrast_weight[code]
    homogeneity_sums[direction] += delta * homogeneity_weight[code]


@njit(cache=True, inline="always")
def _update_glcm_pair(
    histogram: np.ndarray,
    direction: int,
    first: int,
    second: int,
    delta: int,
    levels: int,
    count_log_count: np.ndarray,
    contrast_weight: np.ndarray,
    homogeneity_weight: np.ndarray,
    entropy_sums: np.ndarray,
    contrast_sums: np.ndarray,
    homogeneity_sums: np.ndarray,
) -> None:
    """Add or remove a pair and its reverse to form a symmetric GLCM."""
    # Turn each pair into a bin index and update both orders to keep the counts symmetric.
    code = first * levels + second
    reverse_code = second * levels + first
    _update_glcm_code(
        histogram,
        direction,
        code,
        delta,
        count_log_count,
        contrast_weight,
        homogeneity_weight,
        entropy_sums,
        contrast_sums,
        homogeneity_sums,
    )
    _update_glcm_code(
        histogram,
        direction,
        reverse_code,
        delta,
        count_log_count,
        contrast_weight,
        homogeneity_weight,
        entropy_sums,
        contrast_sums,
        homogeneity_sums,
    )


@njit(cache=True, parallel=True)
def glcm_features(
    quantized: np.ndarray,
    valid_integral: np.ndarray,
    center_row_start: int,
    center_row_stop: int,
    center_col_start: int,
    center_col_stop: int,
    window_size: int,
    levels: int,
    output_nodata: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Calculate four-direction mean GLCM features with a sliding histogram."""
    radius = window_size // 2
    output_height = center_row_stop - center_row_start
    output_width = center_col_stop - center_col_start
    contrast = np.full((output_height, output_width), output_nodata, dtype=np.float32)
    homogeneity = np.full((output_height, output_width), output_nodata, dtype=np.float32)
    entropy = np.full((output_height, output_width), output_nodata, dtype=np.float32)

    # Count gray-level pairs to the right, down-right, down, and down-left.
    row_offsets = np.asarray((0, 1, 1, 1), dtype=np.int16)
    col_offsets = np.asarray((1, 1, 0, -1), dtype=np.int16)
    code_count = levels * levels
    maximum_pair_total = 2 * window_size * (window_size - 1)
    count_log_count = np.zeros(maximum_pair_total + 1, dtype=np.float64)
    for count_value in range(1, maximum_pair_total + 1):
        count_log_count[count_value] = count_value * math.log(count_value)

    # Give larger gray-level differences more weight in contrast and less in homogeneity.
    contrast_weight = np.zeros(code_count, dtype=np.float64)
    homogeneity_weight = np.zeros(code_count, dtype=np.float64)
    for first in range(levels):
        for second in range(levels):
            code = first * levels + second
            difference = first - second
            squared_difference = difference * difference
            contrast_weight[code] = squared_difference
            homogeneity_weight[code] = 1.0 / (1.0 + squared_difference)

    for output_row in prange(output_height):
        center_row = center_row_start + output_row
        histogram = np.zeros((4, code_count), dtype=np.int32)
        entropy_sums = np.zeros(4, dtype=np.float64)
        contrast_sums = np.zeros(4, dtype=np.float64)
        homogeneity_sums = np.zeros(4, dtype=np.float64)
        pair_totals = np.zeros(4, dtype=np.int32)

        first_center_col = center_col_start
        row_low = center_row - radius
        row_high = center_row + radius
        col_low = first_center_col - radius
        col_high = first_center_col + radius

        for direction in range(4):
            dr = int(row_offsets[direction])
            dc = int(col_offsets[direction])
            anchor_row_low = row_low
            anchor_row_high = row_high - dr
            anchor_col_low = col_low + max(0, -dc)
            anchor_col_high = col_high - max(0, dc)
            for anchor_row in range(anchor_row_low, anchor_row_high + 1):
                for anchor_col in range(anchor_col_low, anchor_col_high + 1):
                    first = int(quantized[anchor_row, anchor_col])
                    second = int(quantized[anchor_row + dr, anchor_col + dc])
                    _update_glcm_pair(
                        histogram,
                        direction,
                        first,
                        second,
                        1,
                        levels,
                        count_log_count,
                        contrast_weight,
                        homogeneity_weight,
                        entropy_sums,
                        contrast_sums,
                        homogeneity_sums,
                    )
            pair_totals[direction] = 2 * (anchor_row_high - anchor_row_low + 1) * (
                anchor_col_high - anchor_col_low + 1
            )

        for output_col in range(output_width):
            center_col = center_col_start + output_col
            valid_count = _rectangle_sum(
                valid_integral,
                center_row - radius,
                center_col - radius,
                center_row + radius,
                center_col + radius,
            )
            # Calculate GLCM values only when the whole window is valid.
            if valid_count == window_size * window_size:
                contrast_value = 0.0
                homogeneity_value = 0.0
                entropy_value = 0.0
                # Use each direction's own pair count, then average the four results.
                for direction in range(4):
                    total = float(pair_totals[direction])
                    contrast_value += contrast_sums[direction] / total
                    homogeneity_value += homogeneity_sums[direction] / total
                    # Compute entropy from pair counts without building a probability matrix.
                    entropy_value += math.log(total) - entropy_sums[direction] / total
                contrast[output_row, output_col] = contrast_value / 4.0
                homogeneity[output_row, output_col] = homogeneity_value / 4.0
                entropy[output_row, output_col] = max(0.0, entropy_value / 4.0)

            if output_col == output_width - 1:
                continue

            # Slide one column by removing pairs on the left and adding pairs on the right.
            current_col_low = center_col - radius
            current_col_high = center_col + radius
            for direction in range(4):
                dr = int(row_offsets[direction])
                dc = int(col_offsets[direction])
                anchor_row_low = row_low
                anchor_row_high = row_high - dr
                remove_col = current_col_low + max(0, -dc)
                add_col = current_col_high - max(0, dc) + 1
                for anchor_row in range(anchor_row_low, anchor_row_high + 1):
                    first = int(quantized[anchor_row, remove_col])
                    second = int(quantized[anchor_row + dr, remove_col + dc])
                    _update_glcm_pair(
                        histogram,
                        direction,
                        first,
                        second,
                        -1,
                        levels,
                        count_log_count,
                        contrast_weight,
                        homogeneity_weight,
                        entropy_sums,
                        contrast_sums,
                        homogeneity_sums,
                    )
                    first = int(quantized[anchor_row, add_col])
                    second = int(quantized[anchor_row + dr, add_col + dc])
                    _update_glcm_pair(
                        histogram,
                        direction,
                        first,
                        second,
                        1,
                        levels,
                        count_log_count,
                        contrast_weight,
                        homogeneity_weight,
                        entropy_sums,
                        contrast_sums,
                        homogeneity_sums,
                    )

    return contrast, homogeneity, entropy


@njit(cache=True, parallel=True)
def scgd_feature(
    quantized: np.ndarray,
    valid_integral: np.ndarray,
    center_row_start: int,
    center_row_stop: int,
    center_col_start: int,
    center_col_stop: int,
    window_size: int,
    levels: int,
    path_rows: np.ndarray,
    path_columns: np.ndarray,
    output_nodata: float,
) -> np.ndarray:
    """Calculate the Wei et al. SCGD feature from four snake paths."""
    radius = window_size // 2
    output_height = center_row_stop - center_row_start
    output_width = center_col_stop - center_col_start
    output = np.full((output_height, output_width), output_nodata, dtype=np.float32)
    element_count = window_size * window_size
    shannon_term = np.zeros(element_count + 1, dtype=np.float64)
    for count_value in range(1, element_count + 1):
        probability = count_value / element_count
        shannon_term[count_value] = -probability * math.log(probability)

    for output_row in prange(output_height):
        center_row = center_row_start + output_row
        for output_col in range(output_width):
            center_col = center_col_start + output_col
            valid_count = _rectangle_sum(
                valid_integral,
                center_row - radius,
                center_col - radius,
                center_row + radius,
                center_col + radius,
            )
            # Leave the centre pixel as NoData if any pixel in its SCGD window is invalid.
            if valid_count != element_count:
                continue

            top = center_row - radius
            left = center_col - radius
            # Count how often each gray level occurs to calculate gray diversity.
            gray_counts = np.zeros(levels, dtype=np.int32)
            for local_row in range(window_size):
                for local_col in range(window_size):
                    gray_counts[int(quantized[top + local_row, left + local_col])] += 1

            gray_diversity = 0.0
            for level in range(levels):
                gray_diversity += shannon_term[gray_counts[level]]

            # Follow each snake path and score runs of consecutive pixels with the same gray level.
            continuity_sum = 0.0
            for path in range(4):
                first_row = top + int(path_rows[path, 0])
                first_col = left + int(path_columns[path, 0])
                previous = int(quantized[first_row, first_col])
                run_length = 1
                path_entropy = 0.0
                for position in range(1, element_count):
                    row = top + int(path_rows[path, position])
                    col = left + int(path_columns[path, position])
                    value = int(quantized[row, col])
                    if value == previous:
                        run_length += 1
                    else:
                        path_entropy += shannon_term[run_length]
                        previous = value
                        run_length = 1
                # Add the final run when the path ends.
                path_entropy += shannon_term[run_length]
                continuity_sum += path_entropy

            # Give equal weight to gray diversity and the mean of the four path entropies.
            output[output_row, output_col] = 0.5 * gray_diversity + 0.125 * continuity_sum

    return output


def output_profile(
    source: rasterio.io.DatasetReader,
    processing_window: Window,
) -> dict:
    """Create the six-band float32 derived-feature GeoTIFF profile."""
    profile = source.profile.copy()
    profile.update(
        driver="GTiff",
        width=int(processing_window.width),
        height=int(processing_window.height),
        transform=source.window_transform(processing_window),
        count=len(DERIVED_BAND_NAMES),
        dtype="float32",
        nodata=OUTPUT_NODATA,
        compress="deflate",
        predictor=3,
        tiled=True,
        blockxsize=512,
        blockysize=512,
        BIGTIFF="IF_SAFER",
    )
    return profile


def set_derived_metadata(
    destination: rasterio.io.DatasetWriter,
    parameters: dict,
) -> None:
    """Write stable band descriptions and method parameters."""
    for band_index, description in enumerate(DERIVED_BAND_NAMES, start=1):
        destination.set_band_description(band_index, description)
    destination.update_tags(
        feature_extraction="PlanetScope fuel mapping",
        output_nodata=OUTPUT_NODATA,
        glcm_window=parameters["glcm_window"],
        scgd_window=parameters["scgd_window"],
        gray_levels=parameters["gray_levels"],
        min_observations=parameters["min_observations"],
        observation_count_rule=parameters["observation_count_rule"],
        nir_quantization_lower=parameters["nir_lower_stored_value"],
        nir_quantization_upper=parameters["nir_upper_stored_value"],
        land_mask=json.dumps(parameters.get("land_mask")),
    )


def feature_catalogue_rows(
    composite_path: Path,
    derived_path: Path,
    vrt_path: Path,
    glcm_window: int,
    scgd_window: int,
    gray_levels: int,
) -> list[dict]:
    """Describe the 14-band logical classification feature stack."""
    rows: list[dict] = []
    for band_index, name in enumerate(STANDARD_BAND_NAMES, start=1):
        rows.append(
            {
                "feature_name": name,
                "feature_group": "spectral",
                "source_band": name,
                "formula": "topographically corrected BOA reflectance",
                "window_size": "",
                "gray_levels": "",
                "output_band": band_index,
                "source_path": display_path(composite_path),
                "output_path": display_path(vrt_path),
            }
        )

    formulas = {
        "ndvi": "(NIR - Red) / (NIR + Red)",
        "ndre": "(NIR - RedEdge) / (NIR + RedEdge)",
        "glcm_contrast": "four-direction mean GLCM contrast",
        "glcm_homogeneity": "four-direction mean GLCM homogeneity",
        "glcm_entropy": "four-direction mean GLCM entropy (natural log)",
        "scgd": "0.5 * HV + 0.125 * (HR1 + HC1 + HR2 + HC2)",
    }
    for derived_band, name in enumerate(DERIVED_BAND_NAMES, start=1):
        is_glcm = name.startswith("glcm_")
        rows.append(
            {
                "feature_name": name,
                "feature_group": "spectral_index" if name in ("ndvi", "ndre") else "texture",
                "source_band": "NIR, Red" if name == "ndvi" else "NIR, RedEdge" if name == "ndre" else "NIR",
                "formula": formulas[name],
                "window_size": glcm_window if is_glcm else scgd_window if name == "scgd" else "",
                "gray_levels": gray_levels if is_glcm or name == "scgd" else "",
                "output_band": 8 + derived_band,
                "source_path": display_path(derived_path),
                "output_path": display_path(vrt_path),
            }
        )
    return rows


def common_mask_source_band(glcm_window: int, scgd_window: int) -> int:
    """Return the derived band whose validity implies all six features are valid."""
    # Both texture methods use the same source-validity mask. The wider window
    # is therefore the stricter mask; index validity is already required at its
    # centre pixel. Derived bands 3 and 6 are GLCM contrast and SCGD.
    return 3 if glcm_window >= scgd_window else 6


def write_feature_stack_vrt(
    vrt_path: Path,
    composite_path: Path,
    derived_path: Path,
    processing_window: Window,
    glcm_window: int,
    scgd_window: int,
) -> None:
    """Create a masked 14-band VRT without copying source reflectance data."""
    with rasterio.open(derived_path) as derived:
        root = ET.Element(
            "VRTDataset",
            rasterXSize=str(derived.width),
            rasterYSize=str(derived.height),
        )
        ET.SubElement(root, "SRS").text = derived.crs.to_wkt() if derived.crs else ""
        ET.SubElement(root, "GeoTransform").text = ", ".join(str(value) for value in derived.transform.to_gdal())
        metadata = ET.SubElement(root, "Metadata")
        ET.SubElement(metadata, "MDI", key="VALID_MASK_RULE").text = "all six derived features valid"
        ET.SubElement(metadata, "MDI", key="LAND_MASK").text = derived.tags().get("land_mask", "null")

        source_paths = [composite_path] * 8 + [derived_path] * len(DERIVED_BAND_NAMES)
        source_bands = list(range(1, 9)) + list(range(1, len(DERIVED_BAND_NAMES) + 1))
        names = list(STANDARD_BAND_NAMES) + list(DERIVED_BAND_NAMES)
        data_types = ["Float32"] * (8 + len(DERIVED_BAND_NAMES))
        mask_source_band = common_mask_source_band(glcm_window, scgd_window)
        block_height, block_width = derived.block_shapes[0]

        for vrt_band, (source_path, source_band, name, data_type) in enumerate(
            zip(source_paths, source_bands, names, data_types), start=1
        ):
            band = ET.SubElement(
                root,
                "VRTRasterBand",
                dataType=data_type,
                band=str(vrt_band),
                blockXSize=str(block_width),
                blockYSize=str(block_height),
            )
            ET.SubElement(band, "Description").text = name
            ET.SubElement(band, "NoDataValue").text = str(INPUT_NODATA if vrt_band <= 8 else OUTPUT_NODATA)
            ET.SubElement(band, "Scale").text = "1.0"
            ET.SubElement(band, "Offset").text = "0.0"
            source = ET.SubElement(band, "ComplexSource")
            ET.SubElement(source, "SourceFilename", relativeToVRT="1").text = os.path.relpath(source_path.resolve(), vrt_path.parent.resolve())
            ET.SubElement(source, "SourceBand").text = str(source_band)
            if vrt_band <= 8:
                src_x = int(processing_window.col_off)
                src_y = int(processing_window.row_off)
            else:
                src_x = 0
                src_y = 0
            ET.SubElement(
                source,
                "SrcRect",
                xOff=str(src_x),
                yOff=str(src_y),
                xSize=str(derived.width),
                ySize=str(derived.height),
            )
            ET.SubElement(
                source,
                "DstRect",
                xOff="0",
                yOff="0",
                xSize=str(derived.width),
                ySize=str(derived.height),
            )
            ET.SubElement(source, "NODATA").text = str(INPUT_NODATA if vrt_band <= 8 else OUTPUT_NODATA)
            ET.SubElement(source, "ScaleOffset").text = "0.0"
            ET.SubElement(source, "ScaleRatio").text = str(SR_SCALE_FACTOR if vrt_band <= 8 else 1.0)

        # The dataset mask is shared by all 14 bands. Reading the mask band of
        # the stricter texture feature avoids duplicating pixels or creating a
        # separate mask raster: GDAL converts its nodata mask to 0/255 values.
        mask = ET.SubElement(root, "MaskBand")
        mask_band = ET.SubElement(
            mask,
            "VRTRasterBand",
            dataType="Byte",
            blockXSize=str(block_width),
            blockYSize=str(block_height),
        )
        source = ET.SubElement(mask_band, "SimpleSource")
        ET.SubElement(source, "SourceFilename", relativeToVRT="1").text = os.path.relpath(derived_path.resolve(), vrt_path.parent.resolve())
        ET.SubElement(source, "SourceBand").text = (
            f"mask,{mask_source_band}"
        )
        ET.SubElement(
            source,
            "SrcRect",
            xOff="0",
            yOff="0",
            xSize=str(derived.width),
            ySize=str(derived.height),
        )
        ET.SubElement(
            source,
            "DstRect",
            xOff="0",
            yOff="0",
            xSize=str(derived.width),
            ySize=str(derived.height),
        )

    ET.indent(root, space="  ")
    ET.ElementTree(root).write(vrt_path, encoding="UTF-8", xml_declaration=True)


def quantization_parameters(
    lower: float,
    upper: float,
    args: argparse.Namespace,
    composite_path: Path,
    processing_window: Window,
    valid_count: int,
) -> dict:
    """Create the reproducibility record for texture quantization and windows."""
    return {
        "input_composite": display_path(composite_path),
        "processing_window": {
            "col_off": int(processing_window.col_off),
            "row_off": int(processing_window.row_off),
            "width": int(processing_window.width),
            "height": int(processing_window.height),
        },
        "source_scale_factor": SR_SCALE_FACTOR,
        "nir_quantization_method": "global percentile clip followed by linear equal-width quantization",
        "nir_lower_percentile": args.lower_percentile,
        "nir_upper_percentile": args.upper_percentile,
        "nir_lower_stored_value": lower,
        "nir_upper_stored_value": upper,
        "nir_lower_reflectance": lower * SR_SCALE_FACTOR,
        "nir_upper_reflectance": upper * SR_SCALE_FACTOR,
        "nir_valid_pixel_count": valid_count,
        "min_observations": args.min_observations,
        "observation_count_rule": "minimum count across all eight source bands",
        "gray_levels": args.gray_levels,
        "glcm_window": args.glcm_window,
        "glcm_distance": 1,
        "glcm_directions_degrees": [0, 45, 90, 135],
        "glcm_symmetric": True,
        "glcm_direction_aggregation": "arithmetic mean",
        "scgd_window": args.scgd_window,
        "scgd_logarithm": "natural",
        "valid_window_rule": "all pixels in the texture window must be valid",
    }


def _write_features(
    composite_path: Path,
    count_path: Path,
    output_dir: Path,
    indexes: dict[str, int],
    args: argparse.Namespace,
) -> dict:
    """Extract indices, GLCM and SCGD into one tiled six-band GeoTIFF."""
    output_dir.mkdir(parents=True, exist_ok=True)
    derived_path = output_dir / DERIVED_FILENAME
    vrt_path = output_dir / STACK_FILENAME
    quantization_path = output_dir / QUANTIZATION_FILENAME

    with rasterio.open(composite_path) as composite, rasterio.open(count_path) as count:
        processing_window = parse_processing_window(args.processing_window, composite.width, composite.height)
        options = mask_options(args)
        land_mask = LandMask(composite, options) if options else None
        if args.nir_lower is None:
            print("Calculating shared NIR quantization limits...", flush=True)
            lower, upper, quantization_valid_count = exact_histogram_percentiles(
                composite,
                count,
                indexes,
                processing_window,
                args.tile_size,
                args.lower_percentile,
                args.upper_percentile,
                args.min_observations,
                land_mask,
            )
        else:
            lower = args.nir_lower / SR_SCALE_FACTOR
            upper = args.nir_upper / SR_SCALE_FACTOR
            quantization_valid_count = 0
            if land_mask:
                for core, _ in iter_core_windows(processing_window, args.tile_size):
                    red, rededge, nir, obs = read_relevant_data(composite, count, core, indexes)
                    quantization_valid_count += int(np.count_nonzero(relevant_valid_mask(
                        red, rededge, nir, obs, args.min_observations, land_mask.read(core))))
                if not quantization_valid_count:
                    raise ValueError("No valid land pixels satisfy the observation threshold.")

        parameters = quantization_parameters(
            lower,
            upper,
            args,
            composite_path,
            processing_window,
            quantization_valid_count,
        )
        parameters["land_mask"] = land_mask.record if land_mask else None
        parameters["quantization_source"] = "manual limits" if args.nir_lower is not None else "land percentiles" if land_mask else "unmasked percentiles"
        quantization_path.parent.mkdir(parents=True, exist_ok=True)
        with quantization_path.open("w", encoding="utf-8") as stream:
            json.dump(parameters, stream, indent=2)
            stream.write("\n")

        profile = output_profile(composite, processing_window)
        paths_row, paths_col = snake_paths(args.scgd_window)
        # Read extra pixels around each tile so texture windows can cross tile boundaries.
        halo = max(args.glcm_window // 2, args.scgd_window // 2)
        core_windows = list(iter_core_windows(processing_window, args.tile_size))
        total_tiles = len(core_windows)
        index_valid_pixels = 0
        glcm_valid_pixels = 0
        scgd_valid_pixels = 0

        print(
            f"Extracting six derived features over {int(processing_window.width)} x "
            f"{int(processing_window.height)} pixels in {total_tiles} tiles...",
            flush=True,
        )
        with rasterio.open(derived_path, "w", **profile) as destination:
            set_derived_metadata(destination, parameters)
            for tile_index, (source_core, output_core) in enumerate(core_windows, start=1):
                expanded = expanded_window(source_core, halo)
                red, rededge, nir, observations = read_relevant_data(composite, count, expanded, indexes)
                valid = relevant_valid_mask(red, rededge, nir, observations, args.min_observations,
                                            land_mask.read(expanded) if land_mask else None)
                quantized = quantize_nir(nir, valid, lower, upper, args.gray_levels)
                integral = valid_integral_image(valid)

                row_start = halo
                row_stop = halo + int(source_core.height)
                col_start = halo
                col_stop = halo + int(source_core.width)
                core_slice = np.s_[row_start:row_stop, col_start:col_stop]

                # Calculate the six derived features for the core tile and write to the output.
                # NDVI, NDRE, GLCM contrast, GLCM homogeneity, GLCM entropy, and SCGD.
                ndvi = normalized_difference(nir, red, valid, SR_SCALE_FACTOR)[core_slice]
                ndre = normalized_difference(nir, rededge, valid, SR_SCALE_FACTOR)[core_slice]
                contrast, homogeneity, entropy = glcm_features(
                    quantized,
                    integral,
                    row_start,
                    row_stop,
                    col_start,
                    col_stop,
                    args.glcm_window,
                    args.gray_levels,
                    OUTPUT_NODATA,
                )
                scgd = scgd_feature(
                    quantized,
                    integral,
                    row_start,
                    row_stop,
                    col_start,
                    col_stop,
                    args.scgd_window,
                    args.gray_levels,
                    paths_row,
                    paths_col,
                    OUTPUT_NODATA,
                )

                # Write the six features for the tile core to the output raster.
                destination.write(
                    np.stack((ndvi, ndre, contrast, homogeneity, entropy, scgd)),
                    window=output_core,
                )
                index_valid_pixels += int(np.count_nonzero(ndvi != OUTPUT_NODATA))
                glcm_valid_pixels += int(np.count_nonzero(contrast != OUTPUT_NODATA))
                scgd_valid_pixels += int(np.count_nonzero(scgd != OUTPUT_NODATA))
                if tile_index == 1 or tile_index % 10 == 0 or tile_index == total_tiles:
                    print(f"    tile {tile_index}/{total_tiles}", flush=True)

    if not args.skip_overviews and min(processing_window.width, processing_window.height) >= 16:
        print("Building output overview...", flush=True)
        build_overviews(derived_path, [8])

    # Link the eight reflectance bands and the six derived features in one virtual raster.
    write_feature_stack_vrt(
        vrt_path,
        composite_path,
        derived_path,
        processing_window,
        args.glcm_window,
        args.scgd_window,
    )

    return {
        "status": "processed",
        "reason": "",
        "output_path": display_path(derived_path),
        "width": int(processing_window.width),
        "height": int(processing_window.height),
        "index_valid_pixels": index_valid_pixels,
        "glcm_valid_pixels": glcm_valid_pixels,
        "scgd_valid_pixels": scgd_valid_pixels,
    }


def process_features(composite_path: Path, count_path: Path, output_dir: Path,
                     indexes: dict[str, int], args: argparse.Namespace) -> dict:
    outputs = [output_dir / DERIVED_FILENAME, output_dir / STACK_FILENAME,
               args.quantization_parameters, args.output_catalogue]
    marker = output_dir / "feature_complete.json"
    keys = ("processing_window", "tile_size", "gray_levels", "glcm_window", "scgd_window",
            "lower_percentile", "upper_percentile", "min_observations", "nir_lower", "nir_upper",
            "skip_overviews")
    validate_mask_options(args)
    parameters = {key: getattr(args, key) for key in keys}
    options = mask_options(args)
    inputs = [composite_path, count_path]
    if options:
        parameters["land_mask"] = options
        inputs.append(Path(options["path"]))
    request = request_record(inputs, parameters)
    if reusable(outputs, marker, request, args.overwrite):
        with rasterio.open(outputs[0]) as src:
            width, height = src.width, src.height
        return {"status": "skipped_exists", "reason": "complete outputs match inputs and parameters",
                "output_path": display_path(outputs[0]), "width": width, "height": height,
                "index_valid_pixels": "", "glcm_valid_pixels": "", "scgd_valid_pixels": ""}
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".features-", dir=output_dir) as directory:
        staging = Path(directory)
        result = _write_features(composite_path, count_path, staging, indexes, args)
        staged = [staging / DERIVED_FILENAME, staging / STACK_FILENAME,
                  staging / QUANTIZATION_FILENAME, staging / CATALOGUE_FILENAME]
        write_csv(staged[3], CATALOGUE_FIELDNAMES,
                  feature_catalogue_rows(composite_path, outputs[0], outputs[1],
                                         args.glcm_window, args.scgd_window, args.gray_levels))
        check_readable(staged)
        # Rebase all VRT references to the final location before publishing.
        tree = ET.parse(staged[1])
        for node in tree.findall(".//SourceFilename"):
            target = (staging / node.text).resolve() if node.get("relativeToVRT") == "1" else Path(node.text)
            if target == staged[0].resolve():
                target = outputs[0].resolve()
            node.set("relativeToVRT", "1")
            node.text = os.path.relpath(target, output_dir.resolve())
        tree.write(staged[1], encoding="UTF-8", xml_declaration=True)
        publish(staged, outputs, marker, request)
    result["output_path"] = display_path(outputs[0])
    return result


def validate_parameters(args: argparse.Namespace) -> None:
    """Validate parameter combinations before opening large rasters."""
    validate_mask_options(args)
    for name, value in (("GLCM", args.glcm_window), ("SCGD", args.scgd_window)):
        if value < 3 or value % 2 == 0:
            raise ValueError(f"{name} window must be an odd integer >= 3.")
    if not 2 <= args.gray_levels <= 32:
        raise ValueError("Gray levels must be between 2 and 32.")
    if not 0 <= args.lower_percentile < args.upper_percentile <= 100:
        raise ValueError("Percentiles must satisfy 0 <= lower < upper <= 100.")
    if args.min_observations < 1:
        raise ValueError("Minimum observations must be an integer >= 1.")
    if args.tile_size < args.glcm_window:
        raise ValueError("Tile size must be at least as large as the GLCM window.")
    if (args.nir_lower is None) != (args.nir_upper is None):
        raise ValueError("Pass --nir-lower and --nir-upper together.")
    if args.nir_lower is not None and args.nir_upper <= args.nir_lower:
        raise ValueError("NIR upper reflectance must be greater than NIR lower reflectance.")
    if not NUMBA_AVAILABLE and not args.allow_slow_fallback:
        raise RuntimeError(
            "numba is required for raster-scale GLCM and SCGD processing. "
            "Install the project environment or pass --allow-slow-fallback only for very small tests."
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract NDVI, NDRE, NIR GLCM and NIR SCGD features from an 8-band PlanetScope composite."
    )
    parser.add_argument("--input-catalogue", type=Path, default=DEFAULT_INPUT_CATALOGUE)
    parser.add_argument("--input-composite", type=Path)
    parser.add_argument("--observation-count", type=Path)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--output-catalogue", type=Path, default=DEFAULT_OUTPUT_CATALOGUE)
    parser.add_argument("--processing-summary", type=Path, default=DEFAULT_PROCESSING_SUMMARY)
    parser.add_argument("--quantization-parameters", type=Path, default=DEFAULT_QUANTIZATION_PARAMETERS)
    parser.add_argument(
        "--processing-window",
        type=int,
        nargs=4,
        metavar=("COL_OFF", "ROW_OFF", "WIDTH", "HEIGHT"),
        help="Process a pixel window for development; default is the complete input raster.",
    )
    parser.add_argument("--land-mask", type=Path, help="Polygon GPKG/GeoJSON; omitted preserves legacy unmasked behavior.")
    parser.add_argument("--land-mask-layer", help="Explicit polygon layer, e.g. sardinia_region.")
    parser.add_argument("--land-mask-buffer-m", type=float, default=0.0, help="Non-negative inward erosion in metres.")
    parser.add_argument("--land-mask-simplify-m", type=float, default=0.0, help="Topology-preserving simplification in metres, intersected with original land.")
    parser.add_argument("--tile-size", type=int, default=1024)
    parser.add_argument("--gray-levels", type=int, default=16)
    parser.add_argument("--glcm-window", type=int, default=11)
    parser.add_argument("--scgd-window", type=int, default=5)
    parser.add_argument("--lower-percentile", type=float, default=2.0)
    parser.add_argument("--upper-percentile", type=float, default=98.0)
    parser.add_argument(
        "--min-observations",
        type=int,
        default=2,
        help=(
            "Minimum valid temporal observations required in every source band. "
            "Default 2 is the configurable course-project test value, not an optimized threshold. "
            "Use 1 to retain single-date pixels or 3 to require three valid dates."
        ),
    )
    parser.add_argument("--nir-lower", type=float, help="Fixed lower NIR reflectance; must be paired with --nir-upper.")
    parser.add_argument("--nir-upper", type=float, help="Fixed upper NIR reflectance; must be paired with --nir-lower.")
    parser.add_argument("--skip-overviews", action="store_true")
    parser.add_argument("--allow-slow-fallback", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    run_id = utc_run_id()
    start = perf_counter()
    composite_path: Path | None = None
    count_path: Path | None = None

    try:
        validate_parameters(args)
        composite_path, count_path = resolve_inputs(args)
        indexes = validate_inputs(composite_path, count_path)
        result = process_features(composite_path, count_path, args.output_dir, indexes, args)
    except Exception as error:
        result = {
            "status": "failed",
            "reason": str(error),
            "output_path": "",
            "width": "",
            "height": "",
            "index_valid_pixels": "",
            "glcm_valid_pixels": "",
            "scgd_valid_pixels": "",
        }
        raise
    finally:
        seconds = int(round(perf_counter() - start))
        append_csv(
            args.processing_summary,
            SUMMARY_FIELDNAMES,
            [
                {
                    "run_id": run_id,
                    "status": result["status"],
                    "reason": result["reason"],
                    "input_path": display_path(composite_path) if composite_path else "",
                    "observation_count_path": display_path(count_path) if count_path else "",
                    "output_path": result["output_path"],
                    "width": result["width"],
                    "height": result["height"],
                    "min_observations": args.min_observations,
                    "index_valid_pixels": result["index_valid_pixels"],
                    "glcm_valid_pixels": result["glcm_valid_pixels"],
                    "scgd_valid_pixels": result["scgd_valid_pixels"],
                    "processing_seconds": seconds,
                }
            ],
        )

    print(f"Feature extraction: {result['status']}")
    if result["reason"]:
        print(f"Reason: {result['reason']}")
    if result["output_path"]:
        print(f"Derived features: {result['output_path']}")
        print(f"Logical 14-band stack: {display_path(args.output_dir / STACK_FILENAME)}")
        print(f"Feature catalogue: {display_path(args.output_catalogue)}")
        print(f"Quantization parameters: {display_path(args.quantization_parameters)}")
    print(f"Processing summary: {display_path(args.processing_summary)}")


if __name__ == "__main__":
    main()
