from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import transform

from pipelines.preprocess.run_topographic_correction import c_factor, process_scene


class TopographicCorrectionTests(unittest.TestCase):
    def test_c_factor_requires_variation_in_both_variables(self) -> None:
        incidence = np.linspace(0.2, 0.8, 1000)
        reflectance = 0.1 + 0.2 * incidence
        slope = np.full(1000, 25.0)
        self.assertAlmostEqual(c_factor(reflectance, incidence, slope), 0.5)
        self.assertEqual(c_factor(reflectance, np.full(1000, 0.5), slope), 0.0)
        self.assertEqual(c_factor(np.full(1000, 0.3), incidence, slope), 0.0)

    def test_native_and_geographic_scenes_only_write_corrected_geotiffs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output_dir = root / "corrected"
            output_dir.mkdir()
            x, y = 530000, 4461000
            native_grid = from_origin(x, y, 3, 3)
            longitude, latitude = transform("EPSG:32632", "EPSG:4326", [x], [y])
            geographic_grid = from_origin(longitude[0], latitude[0], 0.000034, 0.000027)
            terrain_paths = [root / f"{name}.tif" for name in ("slope", "aspect")]
            for path in terrain_paths:
                with rasterio.open(
                    path, "w", driver="GTiff", width=16, height=16, count=1,
                    dtype="float32", crs="EPSG:32632", nodata=-9999,
                    transform=from_origin(x - 100, y + 100, 30, 30),
                ) as dst:
                    dst.write(np.zeros((16, 16), dtype="float32"), 1)

            reflectance = np.full((8, 64, 64), 1000, dtype="uint16")
            reflectance[:, 24:40, 24:40] = 0
            for scene_id, crs, grid in (
                ("native", "EPSG:32632", native_grid),
                ("geographic", "EPSG:4326", geographic_grid),
            ):
                with self.subTest(crs=crs):
                    masked_path = root / f"{scene_id}.tif"
                    with rasterio.open(
                        masked_path, "w", driver="GTiff", width=64, height=64, count=8,
                        dtype="uint16", crs=crs, transform=grid, nodata=0,
                    ) as dst:
                        dst.write(reflectance)
                        dst.set_band_description(8, "NIR")

                    corrected_path = process_scene(
                        {"scene_id": scene_id, "output_path": str(masked_path)},
                        {"sun_elevation": 50, "sun_azimuth": 180},
                        *terrain_paths, output_dir,
                    )
                    with rasterio.open(corrected_path) as corrected:
                        self.assertEqual(corrected.crs.to_epsg(), 32632)
                        self.assertEqual(corrected.res, (3, 3))
                        self.assertEqual(corrected.nodata, 0)
                        self.assertEqual(corrected.descriptions[7], "NIR")
                        band = corrected.read(1)
                        self.assertEqual(set(np.unique(band)), {0, 1000})
                        self.assertEqual(band[band.shape[0] // 2, band.shape[1] // 2], 0)
                        if scene_id == "native":
                            self.assertEqual(corrected.transform, native_grid)
                            np.testing.assert_array_equal(corrected.read(), reflectance)

            self.assertEqual(
                {path.name for path in output_dir.iterdir()},
                {f"{scene_id}_boa_reflectance_topocorrected.tif" for scene_id in ("native", "geographic")},
            )
