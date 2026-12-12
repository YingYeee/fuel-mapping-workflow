"""Window-local polygon land masks; no source imagery or observation counts are changed."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import geopandas as gpd
import numpy as np
from pyproj import CRS
from rasterio.features import rasterize
from rasterio.windows import bounds, transform
from shapely.geometry import box
from shapely.ops import unary_union


def mask_options(args) -> dict | None:
    path = getattr(args, 'land_mask', None)
    if path is None:
        return None
    path = Path(path).resolve()
    # GPKG and GeoJSON are single-file inputs: hash all bytes, not only size/mtime.
    if path.suffix.lower() not in {'.gpkg', '.geojson', '.json'}:
        raise ValueError('Land mask must be a single-file GPKG or GeoJSON polygon dataset.')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return dict(path=str(path), sha256=digest.hexdigest(),
                layer=getattr(args, 'land_mask_layer', None),
                inward_buffer_m=getattr(args, 'land_mask_buffer_m', 0.0),
                simplify_m=getattr(args, 'land_mask_simplify_m', 0.0),
                rasterization='pixel_center; all_touched=False',
                geometry_order='union; topology-preserving simplify intersect original; inward buffer',
                algorithm_version=1)


def validate_mask_options(args) -> None:
    for key in ('land_mask_buffer_m', 'land_mask_simplify_m'):
        value = getattr(args, key, 0.0)
        if not math.isfinite(value) or value < 0:
            raise ValueError(f'{key} must be finite and >= 0 metres.')
    if getattr(args, 'land_mask', None) is None and (
        getattr(args, 'land_mask_layer', None) is not None
        or getattr(args, 'land_mask_buffer_m', 0) != 0
        or getattr(args, 'land_mask_simplify_m', 0) != 0
    ):
        raise ValueError('Land mask layer/buffer/simplification require --land-mask.')


class LandMask:
    """Project polygons once, index polygon parts, then rasterize on the source grid."""
    def __init__(self, source, options: dict):
        crs = CRS.from_user_input(source.crs) if source.crs else None
        if crs is None or not crs.is_projected or any(
            not math.isclose(a.unit_conversion_factor, 1.0) for a in crs.axis_info[:2]
        ):
            raise ValueError('Land-mask target grid must have a projected CRS in metres.')
        if source.transform.b != 0 or source.transform.d != 0 or source.transform.a <= 0 or source.transform.e >= 0:
            raise ValueError('Land mask requires a north-up raster grid.')
        kwargs = {'layer': options['layer']} if options['layer'] else {}
        frame = gpd.read_file(options['path'], **kwargs)
        if frame.crs is None:
            raise ValueError('Land-mask source has no CRS.')
        if frame.empty or frame.geometry.isna().any() or frame.geometry.is_empty.any():
            raise ValueError('Land-mask source contains empty or missing geometry.')
        if not frame.geom_type.isin(['Polygon', 'MultiPolygon']).all() or not frame.is_valid.all():
            raise ValueError('Land mask requires valid Polygon/MultiPolygon geometry, not coast lines.')
        source_crs = str(frame.crs)
        frame = frame.to_crs(crs)
        original = unary_union(frame.geometry)
        geometry = original
        if options['simplify_m']:
            # Simplification must not add offshore area, even where chords move outward.
            geometry = geometry.simplify(options['simplify_m'], preserve_topology=True).intersection(original)
        if options['inward_buffer_m']:
            geometry = geometry.buffer(-options['inward_buffer_m'])
        def polygons(g):
            if g.geom_type == 'Polygon':
                return [] if g.is_empty else [g]
            return [p for part in getattr(g, 'geoms', ()) for p in polygons(part)]
        parts = polygons(geometry)
        if not parts:
            raise ValueError('Land mask is empty after simplification/inward buffer.')
        self.parts = gpd.GeoSeries(parts, crs=crs)
        self.index = self.parts.sindex
        self.transform = source.transform
        self.width, self.height = source.width, source.height
        self.record = dict(options, source_crs=source_crs, target_crs=str(crs),
                           grid_transform=list(source.transform)[:6],
                           grid_width=source.width, grid_height=source.height,
                           original_area_m2=float(original.area), retained_area_m2=float(geometry.area),
                           quantization_scope='processing window intersect land and source validity',
                           output_scope='processing window intersect land; land halo allowed outside window')

    def read(self, window) -> np.ndarray:
        height, width = int(window.height), int(window.width)
        left, bottom, right, top = bounds(window, self.transform)
        # Clip a pixel beyond the requested window so clipping cannot introduce tile seams.
        pad = max(abs(self.transform.a), abs(self.transform.e))
        region = box(left-pad, bottom-pad, right+pad, top+pad)
        indexes = self.index.query(region, predicate='intersects')
        shapes = [(self.parts.iloc[int(i)].intersection(region), 1) for i in indexes]
        result = (rasterize(shapes, out_shape=(height, width), transform=transform(window, self.transform),
                            fill=0, all_touched=False, dtype='uint8').astype(bool)
                  if shapes else np.zeros((height, width), dtype=bool))
        rows = np.arange(height) + int(window.row_off)
        cols = np.arange(width) + int(window.col_off)
        result &= ((rows >= 0) & (rows < self.height))[:, None]
        result &= ((cols >= 0) & (cols < self.width))[None, :]
        return result
