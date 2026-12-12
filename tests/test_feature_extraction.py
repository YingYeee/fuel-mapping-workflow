from __future__ import annotations

import csv
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import rasterio
from rasterio.transform import from_origin

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from pipelines.feature_extraction import run_feature_extraction as features  # noqa: E402

FEATURE_PIPELINE = PROJECT_ROOT / "pipelines" / "feature_extraction" / "run_feature_extraction.py"


class FeatureAlgorithmTests(unittest.TestCase):
    @staticmethod
    def naive_glcm(window: np.ndarray, levels: int) -> tuple[float, float, float]:
        values = []
        for row_offset, col_offset in ((0, 1), (1, 1), (1, 0), (1, -1)):
            matrix = np.zeros((levels, levels), dtype=np.float64)
            row_stop = window.shape[0] - row_offset
            col_start = max(0, -col_offset)
            col_stop = window.shape[1] - max(0, col_offset)
            for row in range(row_stop):
                for column in range(col_start, col_stop):
                    first = int(window[row, column])
                    second = int(window[row + row_offset, column + col_offset])
                    matrix[first, second] += 1
                    matrix[second, first] += 1
            probabilities = matrix / matrix.sum()
            first_levels, second_levels = np.indices(matrix.shape)
            squared_difference = (first_levels - second_levels) ** 2
            contrast = float(np.sum(probabilities * squared_difference))
            homogeneity = float(np.sum(probabilities / (1.0 + squared_difference)))
            nonzero = probabilities > 0
            entropy = float(-np.sum(probabilities[nonzero] * np.log(probabilities[nonzero])))
            values.append((contrast, homogeneity, entropy))
        return tuple(float(np.mean([value[index] for value in values])) for index in range(3))

    def test_snake_paths_match_wei_example(self) -> None:
        rows, columns = features.snake_paths(3)
        window = np.asarray([[1, 4, 2], [1, 1, 2], [5, 4, 4]], dtype=np.uint8)
        sequences = [window[rows[path], columns[path]].tolist() for path in range(4)]
        self.assertEqual(sequences[0], [1, 4, 2, 2, 1, 1, 5, 4, 4])
        self.assertEqual(sequences[1], [1, 1, 5, 4, 1, 4, 2, 2, 4])
        self.assertEqual(sequences[2], [2, 4, 1, 1, 1, 2, 4, 4, 5])
        self.assertEqual(sequences[3], [2, 2, 4, 4, 1, 4, 1, 1, 5])

    def test_scgd_matches_paper_example(self) -> None:
        quantized = np.asarray([[1, 4, 2], [1, 1, 2], [5, 4, 4]], dtype=np.uint8)
        valid = np.ones_like(quantized, dtype=bool)
        integral = features.valid_integral_image(valid)
        rows, columns = features.snake_paths(3)
        result = features.scgd_feature(
            quantized,
            integral,
            1,
            2,
            1,
            2,
            3,
            16,
            rows,
            columns,
            features.OUTPUT_NODATA,
        )
        self.assertAlmostEqual(float(result[0, 0]), 1.5349418, places=6)

    def test_glcm_homogeneous_window(self) -> None:
        quantized = np.full((11, 11), 7, dtype=np.uint8)
        integral = features.valid_integral_image(np.ones_like(quantized, dtype=bool))
        contrast, homogeneity, entropy = features.glcm_features(
            quantized,
            integral,
            5,
            6,
            5,
            6,
            11,
            16,
            features.OUTPUT_NODATA,
        )
        self.assertAlmostEqual(float(contrast[0, 0]), 0.0, places=7)
        self.assertAlmostEqual(float(homogeneity[0, 0]), 1.0, places=7)
        self.assertAlmostEqual(float(entropy[0, 0]), 0.0, places=7)

    def test_glcm_checkerboard_window(self) -> None:
        rows, columns = np.indices((11, 11))
        quantized = np.where((rows + columns) % 2 == 0, 0, 15).astype(np.uint8)
        integral = features.valid_integral_image(np.ones_like(quantized, dtype=bool))
        contrast, homogeneity, entropy = features.glcm_features(
            quantized,
            integral,
            5,
            6,
            5,
            6,
            11,
            16,
            features.OUTPUT_NODATA,
        )
        expected_homogeneity = (2.0 + 2.0 / 226.0) / 4.0
        self.assertAlmostEqual(float(contrast[0, 0]), 112.5, places=5)
        self.assertAlmostEqual(float(homogeneity[0, 0]), expected_homogeneity, places=6)
        self.assertAlmostEqual(float(entropy[0, 0]), math.log(2.0), places=6)

    def test_sliding_glcm_matches_direct_calculation(self) -> None:
        rng = np.random.default_rng(2026)
        quantized = rng.integers(0, 16, size=(17, 19), dtype=np.uint8)
        integral = features.valid_integral_image(np.ones_like(quantized, dtype=bool))
        contrast, homogeneity, entropy = features.glcm_features(
            quantized,
            integral,
            5,
            12,
            5,
            14,
            11,
            16,
            features.OUTPUT_NODATA,
        )
        for output_row, center_row in enumerate(range(5, 12)):
            for output_col, center_col in enumerate(range(5, 14)):
                window = quantized[center_row - 5 : center_row + 6, center_col - 5 : center_col + 6]
                expected = self.naive_glcm(window, 16)
                self.assertAlmostEqual(float(contrast[output_row, output_col]), expected[0], places=5)
                self.assertAlmostEqual(float(homogeneity[output_row, output_col]), expected[1], places=6)
                self.assertAlmostEqual(float(entropy[output_row, output_col]), expected[2], places=6)

    def test_quantization_uses_fixed_limits_and_nodata(self) -> None:
        nir = np.asarray([[0, 100, 150, 200, 250]], dtype=np.uint16)
        valid = nir > 0
        result = features.quantize_nir(nir, valid, 100, 200, 16)
        self.assertEqual(result.tolist(), [[0, 0, 8, 15, 15]])

    def test_normalized_difference(self) -> None:
        nir = np.asarray([[4000, 0]], dtype=np.uint16)
        red = np.asarray([[1000, 0]], dtype=np.uint16)
        valid = np.asarray([[True, False]])
        result = features.normalized_difference(nir, red, valid, 0.0001)
        self.assertAlmostEqual(float(result[0, 0]), 0.6, places=6)
        self.assertEqual(float(result[0, 1]), features.OUTPUT_NODATA)

    def test_minimum_observation_threshold_defaults_to_two_and_is_configurable(self) -> None:
        with patch.object(sys, "argv", [str(FEATURE_PIPELINE)]):
            self.assertEqual(features.parse_args().min_observations, 2)
        for threshold in (1, 2, 3):
            with patch.object(sys, "argv", [str(FEATURE_PIPELINE), "--min-observations", str(threshold)]):
                self.assertEqual(features.parse_args().min_observations, threshold)
        red = np.asarray([[1000, 1000, 1000]], dtype=np.uint16)
        rededge = np.asarray([[1500, 1500, 1500]], dtype=np.uint16)
        nir = np.asarray([[3000, 3000, 3000]], dtype=np.uint16)
        observations = np.asarray([[1, 2, 3]], dtype=np.uint16)
        self.assertEqual(
            features.relevant_valid_mask(red, rededge, nir, observations).tolist(),
            [[False, True, True]],
        )
        self.assertEqual(
            features.relevant_valid_mask(red, rededge, nir, observations, min_observations=1).tolist(),
            [[True, True, True]],
        )
        self.assertEqual(
            features.relevant_valid_mask(red, rededge, nir, observations, min_observations=3).tolist(),
            [[False, False, True]],
        )


class FeatureExtractionIntegrationTest(unittest.TestCase):
    def test_small_raster_cli_outputs_six_features_and_fourteen_band_vrt(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir_text:
            temp_dir = Path(temp_dir_text)
            composite_path = temp_dir / "composite.tif"
            count_path = temp_dir / "count.tif"
            output_dir = temp_dir / "features"
            height = width = 32
            rows, columns = np.indices((height, width))

            data = np.empty((8, height, width), dtype=np.uint16)
            for band in range(8):
                data[band] = 500 + band * 250 + rows * 3 + columns * 2
            data[5] = 900 + rows + columns
            data[6] = 1600 + rows * 2 + columns
            data[7] = 3000 + rows * 5 + columns * 3

            profile = {
                "driver": "GTiff",
                "width": width,
                "height": height,
                "count": 8,
                "dtype": "uint16",
                "crs": "EPSG:32632",
                "transform": from_origin(500000, 4500000, 3, 3),
                "nodata": 0,
            }
            with rasterio.open(composite_path, "w", **profile) as destination:
                destination.write(data)
                destination.scales = (0.0001,) * 8
                for index, name in enumerate(features.STANDARD_BAND_NAMES, start=1):
                    destination.set_band_description(index, name)

            observation_data = np.full_like(data, 2, dtype=np.uint16)
            observation_data[:, 8, 8] = 1
            with rasterio.open(count_path, "w", **profile) as destination:
                destination.write(observation_data)

            command = [
                sys.executable,
                str(FEATURE_PIPELINE),
                "--input-composite",
                str(composite_path),
                "--observation-count",
                str(count_path),
                "--output-dir",
                str(output_dir),
                "--output-catalogue",
                str(output_dir / features.CATALOGUE_FILENAME),
                "--processing-summary",
                str(output_dir / features.SUMMARY_FILENAME),
                "--quantization-parameters",
                str(output_dir / features.QUANTIZATION_FILENAME),
                "--tile-size",
                "16",
                "--min-observations",
                "2",
                "--skip-overviews",
                "--allow-slow-fallback",
            ]
            subprocess.run(command, check=True, capture_output=True, text=True)

            derived_path = output_dir / features.DERIVED_FILENAME
            vrt_path = output_dir / features.STACK_FILENAME
            self.assertTrue(derived_path.exists())
            self.assertTrue(vrt_path.exists())
            self.assertTrue((output_dir / features.QUANTIZATION_FILENAME).exists())

            with rasterio.open(derived_path) as derived:
                self.assertEqual(derived.count, 6)
                self.assertEqual(derived.descriptions, features.DERIVED_BAND_NAMES)
                derived_data = derived.read()
                common_valid = np.all(derived_data != features.OUTPUT_NODATA, axis=0)
                center = derived.read(window=rasterio.windows.Window(16, 16, 1, 1))[:, 0, 0]
                self.assertTrue(np.all(center != features.OUTPUT_NODATA))

            with rasterio.open(vrt_path) as stack:
                self.assertEqual(stack.count, 14)
                self.assertEqual(stack.descriptions, features.STANDARD_BAND_NAMES + features.DERIVED_BAND_NAMES)
                self.assertEqual(stack.tags()["VALID_MASK_RULE"], "all six derived features valid")
                self.assertAlmostEqual(stack.scales[0], 1.0, places=7)
                source_value = float(data[0, 16, 16]) * 0.0001
                stack_value = float(stack.read(1, window=rasterio.windows.Window(16, 16, 1, 1))[0, 0])
                self.assertAlmostEqual(stack_value, source_value, places=6)
                self.assertTrue(np.array_equal(stack.dataset_mask() > 0, common_valid))
                masked_spectral = stack.read(1, masked=True)
                self.assertTrue(masked_spectral.mask[8, 8])
                self.assertFalse(masked_spectral.mask[16, 16])

            with (output_dir / features.QUANTIZATION_FILENAME).open(encoding="utf-8") as stream:
                parameters = json.load(stream)
            self.assertEqual(parameters["gray_levels"], 16)
            self.assertEqual(parameters["glcm_window"], 11)
            self.assertEqual(parameters["scgd_window"], 5)
            self.assertEqual(parameters["min_observations"], 2)
            self.assertEqual(parameters["observation_count_rule"], "minimum count across all eight source bands")

            with (output_dir / features.CATALOGUE_FILENAME).open(newline="", encoding="utf-8") as stream:
                rows_from_catalogue = list(csv.DictReader(stream))
            self.assertEqual(len(rows_from_catalogue), 14)


if __name__ == "__main__":
    unittest.main()
