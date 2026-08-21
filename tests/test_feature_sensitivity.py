from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SENSITIVITY_SCRIPT = PROJECT_ROOT / "scripts" / "analyze_feature_sensitivity.py"


class FeatureSensitivityTest(unittest.TestCase):
    @staticmethod
    def write_run(directory: Path, label_offset: float, scgd_impulse: bool) -> None:
        directory.mkdir(parents=True)
        height = width = 15
        rows, columns = np.indices((height, width), dtype=np.float32)
        surface = rows + 2.0 * columns + label_offset
        scgd = 1.5 * surface
        if scgd_impulse:
            scgd[7, 7] += 500.0
        data = np.stack(
            (
                surface,
                1.0 / (1.0 + surface),
                np.log1p(surface),
                scgd,
            )
        ).astype(np.float32)
        profile = {
            "driver": "GTiff",
            "width": width,
            "height": height,
            "count": 4,
            "dtype": "float32",
            "crs": "EPSG:32632",
            "transform": from_origin(500000, 4500000, 3, 3),
            "nodata": -9999.0,
        }
        raster_path = directory / "derived_features.tif"
        with rasterio.open(raster_path, "w", **profile) as destination:
            destination.write(data)
            destination.update_tags(
                gray_levels=16,
                glcm_window=11,
                scgd_window=5 if not scgd_impulse else 7,
            )
            for index, name in enumerate(
                ("glcm_contrast", "glcm_homogeneity", "glcm_entropy", "scgd"),
                start=1,
            ):
                destination.set_band_description(index, name)

        parameters = {
            "gray_levels": 16,
            "glcm_window": 11,
            "scgd_window": 5 if not scgd_impulse else 7,
        }
        with (directory / "quantization_parameters.json").open("w", encoding="utf-8") as stream:
            json.dump(parameters, stream)
        with (directory / "feature_processing_summary.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=("status", "output_path", "processing_seconds"))
            writer.writeheader()
            writer.writerow(
                {
                    "status": "processed",
                    "output_path": str(raster_path.resolve()),
                    "processing_seconds": "2",
                }
            )

    def test_cli_writes_statistics_correlations_noise_and_costs(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir_text:
            temp_dir = Path(temp_dir_text)
            baseline = temp_dir / "baseline"
            variant = temp_dir / "variant"
            output = temp_dir / "analysis"
            self.write_run(baseline, 1.0, scgd_impulse=False)
            self.write_run(variant, 1.5, scgd_impulse=True)
            (variant / "quantization_parameters.json").unlink()

            command = [
                sys.executable,
                str(SENSITIVITY_SCRIPT),
                "--run",
                f"baseline={baseline}",
                "--run",
                f"scgd7={variant}",
                "--output-dir",
                str(output),
                "--skip-quicklooks",
            ]
            result = subprocess.run(command, check=True, capture_output=True, text=True)
            self.assertIn("Runs compared: baseline, scgd7", result.stdout)

            expected_files = (
                "distribution_statistics.csv",
                "impulse_noise_metrics.csv",
                "same_feature_spearman.csv",
                "glcm_scgd_redundancy.csv",
                "run_costs.csv",
                "README.md",
            )
            for filename in expected_files:
                self.assertTrue((output / filename).exists(), filename)

            with (output / "same_feature_spearman.csv").open(newline="", encoding="utf-8") as stream:
                stability = list(csv.DictReader(stream))
            contrast = next(row for row in stability if row["feature"] == "glcm_contrast")
            self.assertAlmostEqual(float(contrast["spearman_rho"]), 1.0, places=7)
            self.assertEqual(contrast["interpretation"], "high_stability")

            with (output / "glcm_scgd_redundancy.csv").open(newline="", encoding="utf-8") as stream:
                redundancy = list(csv.DictReader(stream))
            baseline_contrast = next(
                row for row in redundancy if row["run"] == "baseline" and row["feature_a"] == "glcm_contrast"
            )
            self.assertAlmostEqual(float(baseline_contrast["absolute_rho"]), 1.0, places=7)
            self.assertEqual(baseline_contrast["interpretation"], "potential_redundancy")

            with (output / "impulse_noise_metrics.csv").open(newline="", encoding="utf-8") as stream:
                noise = list(csv.DictReader(stream))
            baseline_scgd = next(row for row in noise if row["run"] == "baseline" and row["feature"] == "scgd")
            variant_scgd = next(row for row in noise if row["run"] == "scgd7" and row["feature"] == "scgd")
            self.assertGreater(
                float(variant_scgd["impulse_fraction"]),
                float(baseline_scgd["impulse_fraction"]),
            )

            with (output / "run_costs.csv").open(newline="", encoding="utf-8") as stream:
                costs = list(csv.DictReader(stream))
            self.assertEqual(float(costs[0]["processing_seconds"]), 2.0)


if __name__ == "__main__":
    unittest.main()
