"""Synthetic coast tests: sea contamination, tile halos, conservative polygons and reuse."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.windows import Window
from shapely.geometry import box, LineString

from fuel_mapping.utils.land_mask import LandMask, mask_options
from pipelines.feature_extraction import run_feature_extraction as f
from pipelines.run_workflow import step_commands, workflow_paths, validate_processing_config


class LandMaskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.image, self.count = self.root/'image.tif', self.root/'count.tif'
        rr, cc = np.indices((48, 48))
        self.data = np.stack([800+b*200+rr+cc for b in range(8)]).astype('uint16')
        self.data[7] = 2500+rr*10+cc*4
        self.data[:, :, :20] = 150  # Sea occupies > 2% of valid pixels.
        self.profile = dict(driver='GTiff', width=48, height=48, count=8, dtype='uint16',
                            crs='EPSG:32632', transform=from_origin(500000, 4500000, 3, 3), nodata=0)
        self.counts = np.full_like(self.data, 2)
        self.counts[:, 24, 35] = 1
        for p, values in ((self.image, self.data), (self.count, self.counts)):
            with rasterio.open(p, 'w', **self.profile) as dst:
                dst.write(values)
                dst.scales = (0.0001,)*8
                dst.descriptions = f.STANDARD_BAND_NAMES
        self.vector = self.root/'land.geojson'
        self.write_polygon(box(500060,4499800,500200,4500100))

    def write_polygon(self, geometry, crs=32632):
        gpd.GeoDataFrame(geometry=[geometry], crs=crs).to_file(self.vector, driver='GeoJSON')

    def args(self, name, masked=True, tile=16, fixed=False):
        out = self.root/name
        argv = ['features','--skip-overviews','--tile-size',str(tile)]
        if masked: argv += ['--land-mask',str(self.vector)]
        if fixed: argv += ['--nir-lower','0.25','--nir-upper','0.32']
        with patch('sys.argv', argv): args = f.parse_args()
        args.output_dir = out
        args.output_catalogue = out/'catalogue.csv'
        args.quantization_parameters = out/'quantization.json'
        return args

    def run_features(self, args):
        f.validate_parameters(args)
        result = f.process_features(self.image,self.count,args.output_dir,
                                    f.validate_inputs(self.image,self.count),args)
        with rasterio.open(args.output_dir/f.DERIVED_FILENAME) as src:
            data = src.read()
        return result, data, json.loads(args.quantization_parameters.read_text())

    def test_sea_does_not_change_land_quantiles_and_indices(self):
        _, unmasked, old = self.run_features(self.args('old',masked=False))
        _, masked, params = self.run_features(self.args('land'))
        self.assertEqual(old['nir_lower_stored_value'],150)
        self.assertGreaterEqual(params['nir_lower_stored_value'],2500)
        self.assertTrue(np.all(masked[:,:,:20]==f.OUTPUT_NODATA))
        np.testing.assert_array_equal(masked[:2,:,20:],unmasked[:2,:,20:])
        # Alter only sea reflectance; masked quantiles and every derived value remain identical.
        changed = self.data.copy(); changed[:,:,:20]=800
        with rasterio.open(self.image,'r+') as dst: dst.write(changed)
        _, second, params2 = self.run_features(self.args('changed'))
        np.testing.assert_array_equal(masked,second)
        self.assertEqual(params['nir_lower_stored_value'],params2['nir_lower_stored_value'])
        self.assertEqual(params['nir_upper_stored_value'],params2['nir_upper_stored_value'])
        self.assertEqual(params['nir_valid_pixel_count'],48*28-1)

    def test_manual_limits_tile_halos_and_common_vrt_mask(self):
        _, tiled, _ = self.run_features(self.args('tiled',fixed=True))
        _, whole, _ = self.run_features(self.args('whole',tile=64,fixed=True))
        np.testing.assert_array_equal(tiled,whole)
        self.assertTrue(np.all(tiled[2:5,:,20:25]==f.OUTPUT_NODATA))
        self.assertNotEqual(tiled[2,10,25],f.OUTPUT_NODATA)
        self.assertTrue(np.all(tiled[:,24,35]==f.OUTPUT_NODATA))
        with rasterio.open(self.root/'tiled'/f.STACK_FILENAME) as vrt:
            np.testing.assert_array_equal(vrt.dataset_mask()>0,np.all(tiled!=f.OUTPUT_NODATA,axis=0))
            self.assertTrue(vrt.read(1,masked=True).mask[10,10])
        with rasterio.open(self.count) as src: np.testing.assert_array_equal(src.read(),self.counts)

    def test_all_land_matches_legacy_and_processing_window_halo(self):
        self.write_polygon(box(499000,4499000,501000,4501000))
        _, baseline, _ = self.run_features(self.args('baseline',masked=False,fixed=True))
        _, masked, _ = self.run_features(self.args('all_land',fixed=True))
        np.testing.assert_array_equal(masked,baseline)
        args=self.args('crop',fixed=True);args.processing_window=[10,10,20,20]
        _, crop, _ = self.run_features(args)
        np.testing.assert_array_equal(crop,masked[:,10:30,10:30])

    def test_reprojection_buffer_grid_boundaries_and_simplification(self):
        # Same coast supplied in geographic CRS; metric operations happen after projection.
        projected=gpd.read_file(self.vector)
        projected.to_crs(4326).to_file(self.vector,driver='GeoJSON')
        args=self.args('mask');args.land_mask_buffer_m=6;args.land_mask_simplify_m=1
        with rasterio.open(self.image) as src:
            mask=LandMask(src,mask_options(args))
            full=mask.read(Window(0,0,48,48))
            self.assertFalse(full[:,:22].any());self.assertTrue(full[:,23:].all())
            outside=mask.read(Window(-3,-3,54,54))
            self.assertFalse(outside[:3].any());self.assertFalse(outside[-3:].any())
            self.assertFalse(outside[:,:3].any());self.assertFalse(outside[:,-3:].any())
            np.testing.assert_array_equal(outside[3:-3,3:-3],full)

    def test_invalid_empty_and_no_observations_fail(self):
        self.write_polygon(LineString([(500060,4499800),(500060,4500100)]))
        with self.assertRaisesRegex(ValueError,'Polygon'):
            self.run_features(self.args('line'))
        self.write_polygon(box(600000,4400000,600100,4400100))
        for fixed in (False,True):
            with self.assertRaisesRegex(ValueError,'No valid'):
                self.run_features(self.args('offshore'+str(fixed),fixed=fixed))
        self.write_polygon(box(500060,4499800,500200,4500100))
        args=self.args('empty');args.land_mask_buffer_m=1000
        with self.assertRaisesRegex(ValueError,'empty'):
            self.run_features(args)
        args=self.args('threshold');args.min_observations=3
        with self.assertRaisesRegex(ValueError,'No valid'):
            self.run_features(args)
        for value in (-1,float('nan'),float('inf')):
            args=self.args('bad');args.land_mask_buffer_m=value
            with self.assertRaises(ValueError): f.validate_parameters(args)

    def test_mask_changes_invalidate_reuse_even_with_same_size_mtime(self):
        args=self.args('reuse');self.run_features(args)
        self.assertEqual(self.run_features(args)[0]['status'],'skipped_exists')
        args.land_mask_buffer_m=3
        with self.assertRaisesRegex(ValueError,'--overwrite'): self.run_features(args)
        args.land_mask_buffer_m=0
        stat=self.vector.stat();content=self.vector.read_bytes()
        self.assertIn(b'500060',content)
        self.vector.write_bytes(content.replace(b'500060',b'500063'))
        os.utime(self.vector,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        self.assertEqual(self.vector.stat().st_size,stat.st_size)
        with self.assertRaisesRegex(ValueError,'--overwrite'): self.run_features(args)

    def test_masked_failure_preserves_outputs_and_portable_vrt(self):
        args=self.args('recovery');self.run_features(args)
        output=args.output_dir/f.DERIVED_FILENAME
        marker=args.output_dir/'feature_complete.json'
        before=output.read_bytes();saved=marker.read_bytes()
        args.overwrite=True
        with patch.object(f, 'glcm_features', side_effect=RuntimeError('interrupted')):
            with self.assertRaisesRegex(RuntimeError,'interrupted'): self.run_features(args)
        self.assertEqual(output.read_bytes(),before);self.assertEqual(marker.read_bytes(),saved)
        with rasterio.open(args.output_dir/f.STACK_FILENAME) as src:
            values,mask=src.read(),src.dataset_mask()
        moved=self.root/'moved';args.output_dir.rename(moved)
        # Relative references to ../image.tif and the local derived TIFF remain valid.
        with rasterio.open(moved/f.STACK_FILENAME) as src:
            np.testing.assert_array_equal(src.read(),values)
            np.testing.assert_array_equal(src.dataset_mask(),mask)

    def test_nonmetric_target_and_line_source_rejected(self):
        profile=dict(self.profile,crs='EPSG:4326')
        path=self.root/'geographic.tif'
        with rasterio.open(path,'w',**profile) as src: src.write(self.data)
        with rasterio.open(path) as src:
            with self.assertRaisesRegex(ValueError,'metres'):
                LandMask(src,mask_options(self.args('target')))
        for value in (-1,float('nan'),'six'):
            with self.assertRaises(ValueError):
                validate_processing_config({'feature_extraction':{'land_mask_buffer_m':value}})

    def test_runner_forwards_mask_path_and_options(self):
        paths=workflow_paths({'paths':{'land_mask':'data/raw/vector/boundaries/sardinia_admin_istat_2026.gpkg'}})
        config={'feature_extraction':{'land_mask_layer':'sardinia_region','land_mask_buffer_m':6,'land_mask_simplify_m':0}}
        validate_processing_config(config)
        command=step_commands('feature_extraction',paths,config,SimpleNamespace(overwrite=False,scene_id=None,limit=None))[0]
        self.assertEqual(command[command.index('--land-mask')+1],str(paths['land_mask']))
        self.assertEqual(command[command.index('--land-mask-layer')+1],'sardinia_region')
        self.assertEqual(command[command.index('--land-mask-buffer-m')+1],'6')


if __name__=='__main__': unittest.main()
