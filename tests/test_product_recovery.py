from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import rasterio
from rasterio.transform import from_origin

from pipelines.feature_extraction import run_feature_extraction as f
from pipelines.preprocess import run_temporal_composition as t
from pipelines.run_workflow import validate_processing_config, read_yaml, WORKFLOW_ROOT
from fuel_mapping.utils import products


class ProductRecoveryTests(unittest.TestCase):
    def make_inputs(self, root):
        image, counts = root / 'composite.tif', root / 'counts.tif'
        rr, cc = np.indices((32, 32))
        data = np.stack([500 + b * 200 + rr * 4 + cc for b in range(8)]).astype('uint16')
        profile = dict(driver='GTiff', width=32, height=32, count=8, dtype='uint16',
                       crs='EPSG:32632', transform=from_origin(500000, 4500000, 3, 3), nodata=0)
        for path, values in ((image, data), (counts, np.full_like(data, 2))):
            with rasterio.open(path, 'w', **profile) as dst:
                dst.write(values)
                if path == image:
                    dst.scales = (0.0001,) * 8
                    dst.descriptions = f.STANDARD_BAND_NAMES
        return image, counts

    def arguments(self, output):
        with patch('sys.argv', ['features', '--skip-overviews', '--tile-size', '16']):
            args = f.parse_args()
        args.output_catalogue = output / 'catalogue.csv'
        args.quantization_parameters = output / 'quantization.json'
        args.overwrite = False
        return args

    def test_feature_partial_set_rebuild_reuse_and_parameter_change(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image, counts = self.make_inputs(root)
            out = root / 'features'
            out.mkdir()
            (out / f.DERIVED_FILENAME).touch()
            args = self.arguments(out)
            indexes = f.validate_inputs(image, counts)
            with self.assertRaisesRegex(ValueError, '--overwrite'):
                f.process_features(image, counts, out, indexes, args)
            args.overwrite = True
            f.process_features(image, counts, out, indexes, args)
            args.overwrite = False
            self.assertEqual(f.process_features(image, counts, out, indexes, args)['status'], 'skipped_exists')
            args.min_observations = 1
            with self.assertRaisesRegex(ValueError, '--overwrite'):
                f.process_features(image, counts, out, indexes, args)
            args.min_observations = 2
            args.quantization_parameters.unlink()
            with self.assertRaisesRegex(ValueError, '--overwrite'):
                f.process_features(image, counts, out, indexes, args)

    def test_feature_failure_preserves_previous_outputs_and_vrt_survives_move(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'original'
            root.mkdir()
            image, counts = self.make_inputs(root)
            out = root / 'features'
            args = self.arguments(out)
            indexes = f.validate_inputs(image, counts)
            f.process_features(image, counts, out, indexes, args)
            before = (out / f.DERIVED_FILENAME).read_bytes()
            marker = (out / 'feature_complete.json').read_bytes()
            args.overwrite = True
            with patch.object(f, 'glcm_features', side_effect=RuntimeError('simulated interruption')):
                with self.assertRaisesRegex(RuntimeError, 'simulated'):
                    f.process_features(image, counts, out, indexes, args)
            self.assertEqual((out / f.DERIVED_FILENAME).read_bytes(), before)
            self.assertEqual((out / 'feature_complete.json').read_bytes(), marker)
            self.assertFalse(list(out.glob('.features-*')))
            with rasterio.open(out / f.STACK_FILENAME) as src:
                expected, mask = src.read(), src.dataset_mask()
            moved = root.with_name('moved')
            root.rename(moved)
            with rasterio.open(moved / 'features' / f.STACK_FILENAME) as src:
                np.testing.assert_array_equal(src.read(), expected)
                np.testing.assert_array_equal(src.dataset_mask(), mask)

    def test_temporal_partial_rebuild_and_changed_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image, _ = self.make_inputs(root)
            rows = [{'date': '2026-06-26', 'resolved_output_path': image}]
            out = root / 'temporal'
            out.mkdir()
            _, composite, count = t.output_paths(rows, out)
            composite.touch()
            with self.assertRaisesRegex(ValueError, '--overwrite'):
                t.process_temporal_composite(rows, out, False)
            with patch.object(t, 'OVERVIEW_LEVELS', []):
                t.process_temporal_composite(rows, out, True)
                self.assertEqual(t.process_temporal_composite(rows, out, False)['status'], 'skipped_exists')
                with rasterio.open(image, 'r+') as dst:
                    dst.update_tags(changed='yes')
                with self.assertRaisesRegex(ValueError, '--overwrite'):
                    t.process_temporal_composite(rows, out, False)

    def test_failed_publication_cannot_be_reused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stage, output, marker = root/'stage.json', root/'output.json', root/'complete.json'
            stage.write_text('{"new": true}')
            output.write_text('{"old": true}')
            marker.write_text('{}')
            with patch.object(products, 'check_readable', side_effect=ValueError('interrupted publication')):
                with self.assertRaises(ValueError):
                    products.publish([stage], [output], marker, {})
            self.assertFalse(marker.exists())
            with self.assertRaisesRegex(ValueError, '--overwrite'):
                products.reusable([output], marker, {}, False)

    def test_config_rejects_silent_unsupported_changes(self):
        validate_processing_config(read_yaml(WORKFLOW_ROOT/'configs/preprocessing.yml'))
        validate_processing_config({'feature_extraction': {'min_observations': 1}})
        for config in (
            {'fixed_settings': {'topographic': {'slope_threshold_deg': 20}}},
            {'fixed_settings': {'temporal_composition': {'method': 'mean'}}},
            {'feature_extraction': {'glcm_distance': 2}},
            {'topographic': {'method': 'scsc'}},
        ):
            with self.assertRaises(ValueError):
                validate_processing_config(config)


if __name__ == '__main__':
    unittest.main()
