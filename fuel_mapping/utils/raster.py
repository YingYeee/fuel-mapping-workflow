"""Raster metadata helpers."""

from __future__ import annotations

from pathlib import Path

import rasterio
from rasterio.enums import Resampling


def build_overviews(path: Path, overview_levels: list[int], resampling: Resampling = Resampling.average) -> None:
    """Build internal overviews for GIS browsing."""
    if not overview_levels:
        return
    with rasterio.open(path, "r+") as dst:
        dst.build_overviews(overview_levels, resampling)
        dst.update_tags(ns="rio_overview", resampling=resampling.name)


def copy_band_descriptions(src: rasterio.io.DatasetReader, dst: rasterio.io.DatasetWriter) -> None:
    """Copy band descriptions from one raster dataset to another."""
    for band_index, description in enumerate(src.descriptions, start=1):
        if description:
            dst.set_band_description(band_index, description)


def set_scale_metadata(dst: rasterio.io.DatasetWriter, scale_factor: float) -> None:
    """Store scale and offset metadata on all raster bands."""
    dst.scales = tuple([scale_factor] * dst.count)
    dst.offsets = tuple([0.0] * dst.count)
    dst.update_tags(scale_factor=scale_factor)
