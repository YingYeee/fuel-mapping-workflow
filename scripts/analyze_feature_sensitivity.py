from __future__ import annotations

import argparse
import csv
import json
import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from scipy import ndimage, stats


DEFAULT_FEATURES = ("glcm_contrast", "glcm_homogeneity", "glcm_entropy", "scgd")
DERIVED_FILENAME = "derived_features.tif"
PARAMETERS_FILENAME = "quantization_parameters.json"
SUMMARY_FILENAME = "feature_processing_summary.csv"
PIXEL_SIZE_METRES = 3
REPORT_DISPLAY_STYLES = {
    "ndvi": {
        "name": "NDVI",
        "minimum": 0.20,
        "maximum": 0.80,
        "cmap": "YlGn",
        "ticks": [0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80],
    },
    "ndre": {
        "name": "NDRE",
        "minimum": 0.15,
        "maximum": 0.56,
        "cmap": "YlGn",
        "ticks": [0.15, 0.25, 0.35, 0.45, 0.56],
    },
    "glcm_contrast": {
        "name": "GLCM Contrast",
        "minimum": 0.00,
        "maximum": 1.55,
        "cmap": "viridis",
        "ticks": [0.00, 0.30, 0.60, 0.90, 1.20, 1.55],
    },
    "glcm_homogeneity": {
        "name": "GLCM Homogeneity",
        "minimum": 0.59,
        "maximum": 1.00,
        "cmap": "viridis_r",
        "ticks": [0.59, 0.70, 0.80, 0.90, 1.00],
    },
    "glcm_entropy": {
        "name": "GLCM Entropy",
        "minimum": 0.00,
        "maximum": 3.55,
        "cmap": "viridis",
        "ticks": [0.00, 0.70, 1.40, 2.10, 2.80, 3.55],
    },
    "scgd": {
        "name": "SCGD",
        "minimum": 0.00,
        "maximum": 2.30,
        "cmap": "viridis",
        "ticks": [0.00, 0.50, 1.00, 1.50, 2.00, 2.30],
    },
}
SCGD_WINDOW_QUICKLOOK_RANGE = (0.0, 2.7)
SCGD_WINDOW_QUICKLOOK_TICKS = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 2.7]


@dataclass(frozen=True)
class SensitivityRun:
    label: str
    directory: Path
    raster_path: Path
    parameters: dict
    band_indices: dict[str, int]
    width: int
    height: int
    crs: object
    transform: object
    nodata: float | None

    @property
    def gray_levels(self) -> int:
        return int(self.parameters["gray_levels"])

    @property
    def glcm_window(self) -> int:
        return int(self.parameters["glcm_window"])

    @property
    def scgd_window(self) -> int:
        return int(self.parameters["scgd_window"])


def parse_run_specification(value: str) -> tuple[str, Path]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("Each --run must use LABEL=OUTPUT_DIRECTORY.")
    label, directory_text = value.split("=", 1)
    label = label.strip()
    if not label:
        raise argparse.ArgumentTypeError("Run labels must not be empty.")
    return label, Path(directory_text).expanduser().resolve()


def load_run(label: str, directory: Path, required_features: tuple[str, ...]) -> SensitivityRun:
    raster_path = directory / DERIVED_FILENAME
    parameters_path = directory / PARAMETERS_FILENAME
    if not raster_path.exists():
        raise FileNotFoundError(raster_path)

    with rasterio.open(raster_path) as source:
        if parameters_path.exists():
            with parameters_path.open(encoding="utf-8") as stream:
                parameters = json.load(stream)
        else:
            tags = source.tags()
            parameters = {
                name: tags[name]
                for name in ("gray_levels", "glcm_window", "scgd_window")
                if name in tags
            }
        missing_parameters = {"gray_levels", "glcm_window", "scgd_window"} - set(parameters)
        if missing_parameters:
            raise ValueError(
                f"{directory} has no local {PARAMETERS_FILENAME}, and {raster_path} is missing tags: "
                f"{sorted(missing_parameters)}"
            )
        band_indices = {
            str(description).strip().lower(): index
            for index, description in enumerate(source.descriptions, start=1)
            if description
        }
        missing_features = set(required_features) - set(band_indices)
        if missing_features:
            raise ValueError(f"{raster_path} is missing feature bands: {sorted(missing_features)}")
        return SensitivityRun(
            label=label,
            directory=directory,
            raster_path=raster_path,
            parameters=parameters,
            band_indices=band_indices,
            width=source.width,
            height=source.height,
            crs=source.crs,
            transform=source.transform,
            nodata=source.nodata,
        )


def validate_runs(runs: list[SensitivityRun]) -> None:
    if len(runs) < 2:
        raise ValueError("At least two sensitivity runs are required.")
    labels = [run.label for run in runs]
    if len(labels) != len(set(labels)):
        raise ValueError("Run labels must be unique.")

    reference = runs[0]
    for run in runs[1:]:
        if (run.width, run.height) != (reference.width, reference.height):
            raise ValueError(f"Run {run.label} does not use the same pixel window as {reference.label}.")
        if run.crs != reference.crs or run.transform != reference.transform:
            raise ValueError(f"Run {run.label} is not aligned with {reference.label}.")


def valid_values(data: np.ma.MaskedArray) -> np.ndarray:
    values = np.asarray(data.compressed(), dtype=np.float64)
    return values[np.isfinite(values)]


def distribution_metrics(values: np.ndarray) -> dict[str, float | int]:
    if values.size == 0:
        return {
            "valid_pixels": 0,
            "median": math.nan,
            "standard_deviation": math.nan,
            "q1": math.nan,
            "q3": math.nan,
            "iqr": math.nan,
            "p05": math.nan,
            "p95": math.nan,
        }
    q1, median, q3 = np.percentile(values, (25, 50, 75))
    return {
        "valid_pixels": int(values.size),
        "median": float(median),
        "standard_deviation": float(np.std(values)),
        "q1": float(q1),
        "q3": float(q3),
        "iqr": float(q3 - q1),
        "p05": float(np.percentile(values, 5)),
        "p95": float(np.percentile(values, 95)),
    }


def fill_invalid_with_nearest(data: np.ndarray, valid: np.ndarray) -> np.ndarray:
    if not np.any(valid):
        return np.zeros_like(data, dtype=np.float64)
    output = np.asarray(data, dtype=np.float64).copy()
    if np.all(valid):
        return output
    nearest_indices = ndimage.distance_transform_edt(
        ~valid,
        return_distances=False,
        return_indices=True,
    )
    output[~valid] = output[tuple(nearest_indices[:, ~valid])]
    return output


def impulse_noise_metrics(
    data: np.ma.MaskedArray,
    filter_size: int = 3,
    local_z_threshold: float = 3.0,
    global_iqr_floor: float = 0.25,
) -> dict[str, float | int]:
    """Screen for isolated extremes relative to a local median.

    This is an operational salt-and-pepper indicator, not a semantic error test:
    genuine narrow boundaries can also produce a large local residual.
    """
    if filter_size < 3 or filter_size % 2 == 0:
        raise ValueError("Noise filter size must be an odd integer >= 3.")

    raw = np.asarray(data.filled(np.nan), dtype=np.float64)
    valid = (~np.ma.getmaskarray(data)) & np.isfinite(raw)
    values = raw[valid]
    if values.size == 0:
        return {
            "valid_pixels": 0,
            "impulse_pixels": 0,
            "impulse_fraction": math.nan,
            "median_abs_residual_over_iqr": math.nan,
            "p95_abs_residual_over_iqr": math.nan,
        }

    q1, q3 = np.percentile(values, (25, 75))
    scale = float(q3 - q1)
    if scale <= 0:
        scale = float(np.std(values))
    if scale <= 0:
        return {
            "valid_pixels": int(values.size),
            "impulse_pixels": 0,
            "impulse_fraction": 0.0,
            "median_abs_residual_over_iqr": 0.0,
            "p95_abs_residual_over_iqr": 0.0,
        }

    filled = fill_invalid_with_nearest(raw, valid)
    local_median = ndimage.median_filter(filled, size=filter_size, mode="nearest")
    absolute_residual = np.abs(filled - local_median)
    local_mad = ndimage.median_filter(absolute_residual, size=filter_size, mode="nearest")
    threshold = np.maximum(
        local_z_threshold * 1.4826 * local_mad,
        global_iqr_floor * scale,
    )
    impulses = valid & (absolute_residual > threshold)
    valid_residuals = absolute_residual[valid]
    impulse_count = int(np.count_nonzero(impulses))
    return {
        "valid_pixels": int(values.size),
        "impulse_pixels": impulse_count,
        "impulse_fraction": float(impulse_count / values.size),
        "median_abs_residual_over_iqr": float(np.median(valid_residuals) / scale),
        "p95_abs_residual_over_iqr": float(np.percentile(valid_residuals, 95) / scale),
    }


def correlation_sample_shape(width: int, height: int, max_samples: int) -> tuple[int, int]:
    if max_samples < 100:
        raise ValueError("--max-correlation-samples must be at least 100.")
    pixel_count = width * height
    if pixel_count <= max_samples:
        return height, width
    scale = math.sqrt(max_samples / pixel_count)
    return max(1, int(height * scale)), max(1, int(width * scale))


def read_sample(run: SensitivityRun, feature: str, shape: tuple[int, int]) -> np.ndarray:
    with rasterio.open(run.raster_path) as source:
        sample = source.read(
            run.band_indices[feature],
            out_shape=shape,
            masked=True,
            resampling=Resampling.nearest,
        )
    return np.asarray(sample.filled(np.nan), dtype=np.float64)


def spearman_correlation(first: np.ndarray, second: np.ndarray) -> tuple[float, int]:
    valid = np.isfinite(first) & np.isfinite(second)
    sample_count = int(np.count_nonzero(valid))
    if sample_count < 3:
        return math.nan, sample_count
    first_values = first[valid]
    second_values = second[valid]
    if np.ptp(first_values) == 0 or np.ptp(second_values) == 0:
        return math.nan, sample_count
    result = stats.spearmanr(first_values, second_values)
    return float(result.statistic), sample_count


def stability_label(rho: float) -> str:
    if not math.isfinite(rho):
        return "undefined"
    if rho >= 0.90:
        return "high_stability"
    if rho >= 0.70:
        return "moderate_change"
    return "strong_sensitivity"


def overlap_label(rho: float, redundancy_threshold: float) -> str:
    if not math.isfinite(rho):
        return "undefined"
    absolute = abs(rho)
    if absolute >= redundancy_threshold:
        return "potential_redundancy"
    if absolute >= 0.70:
        return "strong_overlap"
    if absolute >= 0.40:
        return "moderate_overlap"
    return "weak_overlap"


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        raise ValueError(f"No rows were produced for {path.name}.")
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def parameter_columns(run: SensitivityRun, suffix: str = "") -> dict[str, int | str]:
    return {
        f"run{suffix}": run.label,
        f"gray_levels{suffix}": run.gray_levels,
        f"glcm_window{suffix}": run.glcm_window,
        f"scgd_window{suffix}": run.scgd_window,
    }


def latest_processing_seconds(run: SensitivityRun) -> float:
    summary_path = run.directory / SUMMARY_FILENAME
    if not summary_path.exists():
        return math.nan
    with summary_path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    expected = str(run.raster_path.resolve())
    matching = [row for row in rows if row.get("status") == "processed" and row.get("output_path") == expected]
    candidates = matching or [row for row in rows if row.get("status") == "processed"]
    if not candidates:
        return math.nan
    try:
        return float(candidates[-1]["processing_seconds"])
    except (KeyError, TypeError, ValueError):
        return math.nan


def distribution_and_noise_rows(
    runs: list[SensitivityRun],
    features: tuple[str, ...],
    noise_filter_size: int,
    noise_z_threshold: float,
) -> tuple[list[dict], list[dict]]:
    distributions: list[dict] = []
    noise: list[dict] = []
    for run in runs:
        with rasterio.open(run.raster_path) as source:
            for feature in features:
                data = source.read(run.band_indices[feature], masked=True)
                distributions.append(
                    {
                        **parameter_columns(run),
                        "feature": feature,
                        **distribution_metrics(valid_values(data)),
                    }
                )
                noise.append(
                    {
                        **parameter_columns(run),
                        "feature": feature,
                        "filter_size": noise_filter_size,
                        "local_z_threshold": noise_z_threshold,
                        **impulse_noise_metrics(
                            data,
                            filter_size=noise_filter_size,
                            local_z_threshold=noise_z_threshold,
                        ),
                    }
                )
    return distributions, noise


def same_feature_correlation_rows(
    runs: list[SensitivityRun],
    features: tuple[str, ...],
    shape: tuple[int, int],
) -> list[dict]:
    rows: list[dict] = []
    for feature in features:
        samples = {run.label: read_sample(run, feature, shape) for run in runs}
        for first_index, first_run in enumerate(runs):
            for second_run in runs[first_index + 1 :]:
                rho, sample_count = spearman_correlation(samples[first_run.label], samples[second_run.label])
                rows.append(
                    {
                        **parameter_columns(first_run, "_a"),
                        **parameter_columns(second_run, "_b"),
                        "feature": feature,
                        "sample_pixels": sample_count,
                        "spearman_rho": rho,
                        "interpretation": stability_label(rho),
                    }
                )
    return rows


def redundancy_rows(
    runs: list[SensitivityRun],
    shape: tuple[int, int],
    redundancy_threshold: float,
) -> list[dict]:
    rows: list[dict] = []
    for run in runs:
        scgd = read_sample(run, "scgd", shape)
        for glcm_feature in ("glcm_contrast", "glcm_homogeneity", "glcm_entropy"):
            glcm = read_sample(run, glcm_feature, shape)
            rho, sample_count = spearman_correlation(glcm, scgd)
            rows.append(
                {
                    **parameter_columns(run),
                    "feature_a": glcm_feature,
                    "feature_b": "scgd",
                    "sample_pixels": sample_count,
                    "spearman_rho": rho,
                    "absolute_rho": abs(rho) if math.isfinite(rho) else math.nan,
                    "redundancy_threshold": redundancy_threshold,
                    "interpretation": overlap_label(rho, redundancy_threshold),
                }
            )
    return rows


def cost_rows(runs: list[SensitivityRun]) -> list[dict]:
    return [
        {
            **parameter_columns(run),
            "processing_seconds": latest_processing_seconds(run),
            "derived_raster_mib": run.raster_path.stat().st_size / (1024**2),
        }
        for run in runs
    ]


def varying_parameter(runs: list[SensitivityRun]) -> str | None:
    parameter_values = {
        "gray_levels": {run.gray_levels for run in runs},
        "glcm_window": {run.glcm_window for run in runs},
        "scgd_window": {run.scgd_window for run in runs},
    }
    varying = [name for name, values in parameter_values.items() if len(values) > 1]
    return varying[0] if len(varying) == 1 else None


def panel_title(run: SensitivityRun, panel_index: int, parameter: str | None) -> str:
    panel = f"({chr(ord('a') + panel_index)})"
    if parameter == "gray_levels":
        return f"{panel} {run.gray_levels} gray levels"
    if parameter == "glcm_window":
        ground_size = run.glcm_window * PIXEL_SIZE_METRES
        return f"{panel} {run.glcm_window} × {run.glcm_window} pixels ({ground_size} × {ground_size} m)"
    if parameter == "scgd_window":
        ground_size = run.scgd_window * PIXEL_SIZE_METRES
        return f"{panel} {run.scgd_window} × {run.scgd_window} pixels ({ground_size} × {ground_size} m)"
    return (
        f"{panel} GL {run.gray_levels} · GLCM {run.glcm_window} × {run.glcm_window} · "
        f"SCGD {run.scgd_window} × {run.scgd_window}"
    )


def figure_title(feature_name: str, parameter: str | None) -> str:
    parameter_names = {
        "gray_levels": "Across Gray-Level Settings",
        "glcm_window": "Across GLCM Window Sizes",
        "scgd_window": "Across SCGD Window Sizes",
    }
    suffix = parameter_names.get(parameter, "Across Parameter Settings")
    return f"{feature_name} {suffix}"


def requires_experiment_range(feature: str, parameter: str | None) -> bool:
    """Return whether the tested parameter can change this feature's numeric scale."""
    if parameter == "gray_levels" and feature in DEFAULT_FEATURES:
        return True
    return parameter == "scgd_window" and feature == "scgd"


def rounded_common_percentile_range(samples: list[np.ndarray]) -> tuple[float, float]:
    pooled = np.concatenate([sample[np.isfinite(sample)] for sample in samples])
    if pooled.size == 0:
        return 0.0, 1.0
    lower, upper = np.percentile(pooled, (2, 98))
    lower = math.floor(float(lower) * 100.0) / 100.0
    upper = math.ceil(float(upper) * 100.0) / 100.0
    if upper <= lower:
        upper = lower + 0.01
    return lower, upper


def create_quicklooks(
    runs: list[SensitivityRun],
    features: tuple[str, ...],
    output_dir: Path,
    max_pixels: int = 1_000_000,
) -> None:
    plot_cache = Path(tempfile.gettempdir()) / "fuel_mapping_plot_cache"
    plot_cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(plot_cache / "matplotlib"))
    os.environ.setdefault("XDG_CACHE_HOME", str(plot_cache / "xdg"))
    import matplotlib as mpl
    import matplotlib.pyplot as plt

    mpl.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": ["Avenir Next", "Helvetica Neue", "DejaVu Sans"],
            "font.size": 9,
            "axes.titlesize": 9.5,
            "axes.titleweight": "normal",
            "axes.labelsize": 9,
            "axes.labelweight": "normal",
            "figure.titlesize": 13,
            "figure.titleweight": "medium",
            "xtick.labelsize": 8,
            "ytick.labelsize": 8,
            "savefig.facecolor": "white",
        }
    )
    shape = correlation_sample_shape(runs[0].width, runs[0].height, max_pixels)
    quicklook_dir = output_dir / "quicklooks"
    quicklook_dir.mkdir(parents=True, exist_ok=True)
    parameter = varying_parameter(runs)
    for feature in features:
        samples = [read_sample(run, feature, shape) for run in runs]
        style = REPORT_DISPLAY_STYLES.get(feature)
        if parameter == "scgd_window" and feature == "scgd":
            feature_name = str(style["name"])
            vmin, vmax = SCGD_WINDOW_QUICKLOOK_RANGE
            cmap_name = str(style["cmap"])
            colorbar_ticks = SCGD_WINDOW_QUICKLOOK_TICKS
        elif style is not None and not requires_experiment_range(feature, parameter):
            feature_name = str(style["name"])
            vmin = float(style["minimum"])
            vmax = float(style["maximum"])
            cmap_name = str(style["cmap"])
            colorbar_ticks = list(style["ticks"])
        else:
            vmin, vmax = rounded_common_percentile_range(samples)
            if style is not None:
                feature_name = str(style["name"])
                cmap_name = str(style["cmap"])
            else:
                feature_name = feature.replace("_", " ").title()
                cmap_name = "viridis"
            colorbar_ticks = list(np.linspace(vmin, vmax, 5))
        if vmax <= vmin:
            vmax = vmin + 1.0

        cmap = mpl.colormaps[cmap_name].copy()
        cmap.set_bad("#f2f2f2")
        figure, axes = plt.subplots(
            1,
            len(runs),
            figsize=(3.65 * len(runs) + 0.65, 3.75),
            squeeze=False,
            constrained_layout=True,
        )
        image = None
        for panel_index, (axis, run, sample) in enumerate(zip(axes[0], runs, samples)):
            image = axis.imshow(sample, cmap=cmap, vmin=vmin, vmax=vmax, interpolation="nearest")
            axis.set_title(panel_title(run, panel_index, parameter), pad=7)
            axis.set_axis_off()
        if image is not None:
            colorbar = figure.colorbar(
                image,
                ax=axes.ravel().tolist(),
                shrink=0.82,
                pad=0.018,
                aspect=24,
            )
            if colorbar_ticks is not None:
                colorbar.set_ticks(colorbar_ticks)
            colorbar.set_label(feature_name, fontsize=9.5, fontweight="normal", labelpad=9)
            colorbar.ax.tick_params(length=3, width=0.7, labelsize=8)
        figure.suptitle(figure_title(feature_name, parameter))
        figure.savefig(quicklook_dir / f"{feature}.png", dpi=300, bbox_inches="tight")
        figure.savefig(quicklook_dir / f"{feature}.pdf", bbox_inches="tight")
        plt.close(figure)


def write_readme(
    output_dir: Path,
    runs: list[SensitivityRun],
    sample_shape: tuple[int, int],
    redundancy_threshold: float,
) -> None:
    text = f"""# Feature Sensitivity Analysis

Runs compared: {", ".join(run.label for run in runs)}

All rasters were required to have the same CRS, transform, width, and height. Correlations used a deterministic
nearest-neighbour grid of {sample_shape[1]} x {sample_shape[0]} pixels. Distribution and impulse-noise metrics used
the full-resolution feature arrays.

## Outputs

- `distribution_statistics.csv`: median, standard deviation, quartiles, IQR, and 5th/95th percentiles.
- `same_feature_spearman.csv`: rank stability of the same feature between parameter runs.
- `impulse_noise_metrics.csv`: local-median residual metrics for screening isolated salt-and-pepper-like extremes.
- `glcm_scgd_redundancy.csv`: within-run Spearman correlation between SCGD and each GLCM feature.
- `run_costs.csv`: processing time when a local summary CSV is available, plus raster size.
- `quicklooks/`: report-ready PNG and PDF images using fixed cross-run display ranges.

## Interpretation rules

- Same-feature Spearman rho >= 0.90: high rank stability; 0.70-0.90: moderate change; < 0.70: strong sensitivity.
- Absolute GLCM-SCGD rho >= {redundancy_threshold:.2f}: potential redundancy, not proof of interchangeability.
- A higher impulse fraction or local-median residual indicates more isolated high-frequency variation. Real narrow
  roads and boundaries can also raise this metric, so confirm apparent noise in the quicklooks.

These diagnostics measure stability, spatial behaviour, and overlap. Without ground-truth labels they do not identify
the parameter combination with the highest classification accuracy.
"""
    (output_dir / "README.md").write_text(text, encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare fixed-window GLCM/SCGD sensitivity runs without claiming classification optimality."
    )
    parser.add_argument(
        "--run",
        action="append",
        required=True,
        type=parse_run_specification,
        metavar="LABEL=OUTPUT_DIRECTORY",
        help=(
            "Feature-extraction output directory. Parameters come from quantization_parameters.json when present, "
            "otherwise from the derived_features.tif metadata tags."
        ),
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--features", nargs="+", default=list(DEFAULT_FEATURES))
    parser.add_argument("--max-correlation-samples", type=int, default=250_000)
    parser.add_argument("--redundancy-threshold", type=float, default=0.90)
    parser.add_argument("--noise-filter-size", type=int, default=3)
    parser.add_argument("--noise-z-threshold", type=float, default=3.0)
    parser.add_argument("--skip-quicklooks", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    features = tuple(str(feature).strip().lower() for feature in args.features)
    if not features:
        raise ValueError("At least one feature is required.")
    if not 0 < args.redundancy_threshold <= 1:
        raise ValueError("--redundancy-threshold must be in (0, 1].")
    required_features = tuple(dict.fromkeys(features + DEFAULT_FEATURES))
    runs = [load_run(label, directory, required_features) for label, directory in args.run]
    validate_runs(runs)

    output_dir = args.output_dir.expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    sample_shape = correlation_sample_shape(runs[0].width, runs[0].height, args.max_correlation_samples)

    distributions, noise = distribution_and_noise_rows(
        runs,
        features,
        args.noise_filter_size,
        args.noise_z_threshold,
    )
    stability = same_feature_correlation_rows(runs, features, sample_shape)
    redundancy = redundancy_rows(runs, sample_shape, args.redundancy_threshold)

    write_csv(output_dir / "distribution_statistics.csv", distributions)
    write_csv(output_dir / "impulse_noise_metrics.csv", noise)
    write_csv(output_dir / "same_feature_spearman.csv", stability)
    write_csv(output_dir / "glcm_scgd_redundancy.csv", redundancy)
    write_csv(output_dir / "run_costs.csv", cost_rows(runs))
    if not args.skip_quicklooks:
        create_quicklooks(runs, features, output_dir)
    write_readme(output_dir, runs, sample_shape, args.redundancy_threshold)

    print(f"Sensitivity analysis written to: {output_dir}")
    print(f"Runs compared: {', '.join(run.label for run in runs)}")
    print(f"Correlation sample grid: {sample_shape[1]} x {sample_shape[0]}")


if __name__ == "__main__":
    main()
