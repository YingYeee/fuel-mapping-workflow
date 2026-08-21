"""Create a small, reproducible Nuoro--Oliena workflow test dataset.

The derived crops retain four existing Planet scenes from three dates.  The
two 2026-06-28 crops overlap, so same-date mosaicking is exercised, while all
three dates contribute to the temporal composite and observation-count layer.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import rasterio
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds

WORKFLOW_ROOT = Path(__file__).resolve().parents[1]
if str(WORKFLOW_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKFLOW_ROOT))

from fuel_mapping.utils.paths import PROJECT_ROOT, display_path, resolve_project_path

SOURCE_CATALOGUE = PROJECT_ROOT / "data" / "catalogues" / "catalogue_scenes.csv"
SOURCE_DEM = PROJECT_ROOT / "data" / "raw" / "dem" / "copernicus_glo30_sardinia_dsm.tif"
OUTPUT_ROOT = PROJECT_ROOT / "tests" / "data" / "smoke"
ORDER_NAME = "fuelmap_smoke_nuoro_oliena_crops_v01"

# Bounds are aligned to the 3 m grid of all four source scenes (EPSG:32632).
FULL_BOUNDS = (525387.0, 4459647.0, 526539.0, 4460415.0)
SCENE_BOUNDS = {
    "20260626_104438_70_253a": FULL_BOUNDS,
    "20260628_101103_02_2571": (525387.0, 4459647.0, 526155.0, 4460415.0),
    "20260628_101105_36_2571": (525771.0, 4459647.0, 526539.0, 4460415.0),
    "20260629_101056_36_255c": FULL_BOUNDS,
}


def read_catalogue(path: Path) -> dict[str, dict]:
    """Return source catalogue rows keyed by scene ID."""
    with path.open(newline="", encoding="utf-8") as stream:
        return {row["scene_id"]: row for row in csv.DictReader(stream)}


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")


def crop_raster(source_path: Path, output_path: Path, bounds: tuple[float, float, float, float]) -> None:
    """Copy one aligned raster window while retaining band metadata."""
    with rasterio.open(source_path) as source:
        window = from_bounds(*bounds, transform=source.transform).round_offsets().round_lengths()
        if window.col_off < 0 or window.row_off < 0:
            raise ValueError(f"Crop starts outside source raster: {source_path}")
        if window.col_off + window.width > source.width or window.row_off + window.height > source.height:
            raise ValueError(f"Crop ends outside source raster: {source_path}")

        data = source.read(window=window)
        profile = source.profile.copy()
        profile.update(
            width=int(window.width),
            height=int(window.height),
            transform=source.window_transform(window),
            compress="deflate",
            tiled=True,
            blockxsize=128,
            blockysize=128,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with rasterio.open(output_path, "w", **profile) as output:
            output.write(data)
            output.scales = source.scales
            output.offsets = source.offsets
            output.update_tags(**source.tags())
            for band_index in range(1, source.count + 1):
                description = source.descriptions[band_index - 1]
                if description:
                    output.set_band_description(band_index, description)
                output.update_tags(band_index, **source.tags(band_index))


def geographic_footprint(bounds: tuple[float, float, float, float]) -> tuple[list[float], dict]:
    """Return a WGS84 bounding box and rectangular GeoJSON geometry."""
    left, bottom, right, top = transform_bounds("EPSG:32632", "EPSG:4326", *bounds)
    bbox = [left, bottom, right, top]
    geometry = {
        "type": "Polygon",
        "coordinates": [[
            [left, bottom],
            [right, bottom],
            [right, top],
            [left, top],
            [left, bottom],
        ]],
    }
    return bbox, geometry


def patch_stac_item(
    source_path: Path,
    output_path: Path,
    sr_name: str,
    udm2_name: str,
    bounds: tuple[float, float, float, float],
    width: int,
    height: int,
) -> None:
    """Adapt the source STAC item to the cropped raster assets."""
    with source_path.open(encoding="utf-8") as stream:
        item = json.load(stream)

    bbox, geometry = geographic_footprint(bounds)
    item["bbox"] = bbox
    item["geometry"] = geometry
    transform = [3.0, 0.0, bounds[0], 0.0, -3.0, bounds[3], 0.0, 0.0, 1.0]
    for asset in item.get("assets", {}).values():
        asset_type = asset.get("pl:asset_type")
        if asset_type == "ortho_analytic_8b_sr":
            asset["href"] = f"./{sr_name}"
        elif asset_type == "ortho_udm2":
            asset["href"] = f"./{udm2_name}"
        else:
            continue
        asset["proj:bbox"] = list(bounds)
        asset["proj:shape"] = [height, width]
        asset["proj:transform"] = transform
    write_json(output_path, item)


def patch_metadata(source_path: Path, output_path: Path, bounds: tuple[float, float, float, float]) -> None:
    """Copy scene metadata and identify the derived spatial subset."""
    with source_path.open(encoding="utf-8") as stream:
        metadata = json.load(stream)
    _, geometry = geographic_footprint(bounds)
    metadata["geometry"] = geometry
    metadata.setdefault("properties", {})["derived_subset"] = "Nuoro-Oliena workflow smoke test"
    write_json(output_path, metadata)


def manifest_record(path: Path, scene_id: str, asset_type: str | None = None) -> dict:
    """Create the subset of Planet manifest fields used by the catalogue builder."""
    annotations = {"planet/item_id": scene_id, "planet/item_type": "PSScene"}
    if asset_type:
        annotations.update(
            {
                "planet/asset_type": asset_type,
                "planet/bundle_type": "analytic_8b_sr_udm2",
            }
        )
    return {
        "path": f"PSScene/{path.name}",
        "media_type": "image/tiff" if path.suffix == ".tif" else "application/json",
        "size": path.stat().st_size,
        "annotations": annotations,
    }


def create_planet_crops(catalogue_path: Path, output_root: Path, overwrite: bool) -> None:
    """Create cropped SR/UDM2 pairs and the local order metadata."""
    rows = read_catalogue(catalogue_path)
    missing = sorted(set(SCENE_BOUNDS) - set(rows))
    if missing:
        raise ValueError(f"Source catalogue is missing smoke scene(s): {', '.join(missing)}")

    order_dir = output_root / "planet" / "orders" / ORDER_NAME
    scene_dir = order_dir / "PSScene"
    manifest_files = []

    for scene_id, bounds in SCENE_BOUNDS.items():
        row = rows[scene_id]
        sr_source = resolve_project_path(row["sr_path"])
        udm2_source = resolve_project_path(row["udm2_path"])
        metadata_source = resolve_project_path(row["metadata_path"])
        stac_source = metadata_source.with_name(f"{scene_id}.json")

        sr_output = scene_dir / f"{scene_id}_smoke_clip_3B_AnalyticMS_SR_8b.tif"
        udm2_output = scene_dir / f"{scene_id}_smoke_clip_3B_udm2.tif"
        metadata_output = scene_dir / f"{scene_id}_metadata.json"
        stac_output = scene_dir / f"{scene_id}.json"
        outputs = (sr_output, udm2_output, metadata_output, stac_output)

        if all(path.exists() for path in outputs) and not overwrite:
            print(f"Reusing smoke crop: {scene_id}")
        elif any(path.exists() for path in outputs) and not overwrite:
            raise FileExistsError(f"Only part of the smoke scene exists for {scene_id}; use --overwrite.")
        else:
            print(f"Cropping smoke scene: {scene_id}")
            crop_raster(sr_source, sr_output, bounds)
            crop_raster(udm2_source, udm2_output, bounds)
            with rasterio.open(sr_output) as cropped:
                patch_stac_item(
                    stac_source,
                    stac_output,
                    sr_output.name,
                    udm2_output.name,
                    bounds,
                    cropped.width,
                    cropped.height,
                )
            patch_metadata(metadata_source, metadata_output, bounds)

        manifest_files.extend(
            [
                manifest_record(stac_output, scene_id),
                manifest_record(metadata_output, scene_id),
                manifest_record(sr_output, scene_id, "ortho_analytic_8b_sr"),
                manifest_record(udm2_output, scene_id, "ortho_udm2"),
            ]
        )

    write_json(order_dir / "manifest.json", {"name": ORDER_NAME, "files": manifest_files})


def create_dem_crop(source_path: Path, output_root: Path, overwrite: bool) -> None:
    """Crop the source DEM with a buffer for terrain derivatives."""
    output_path = output_root / "dem" / "smoke_dem.tif"
    if output_path.exists() and not overwrite:
        print(f"Reusing smoke DEM: {display_path(output_path)}")
        return

    # A 3 km buffer avoids missing terrain values at the Planet crop edges.
    buffered = (
        FULL_BOUNDS[0] - 3000.0,
        FULL_BOUNDS[1] - 3000.0,
        FULL_BOUNDS[2] + 3000.0,
        FULL_BOUNDS[3] + 3000.0,
    )
    with rasterio.open(source_path) as source:
        source_bounds = transform_bounds("EPSG:32632", source.crs, *buffered)
        window = from_bounds(*source_bounds, transform=source.transform).round_offsets().round_lengths()
        window = window.intersection(rasterio.windows.Window(0, 0, source.width, source.height))
        data = source.read(window=window)
        profile = source.profile.copy()
        profile.update(
            width=int(window.width),
            height=int(window.height),
            transform=source.window_transform(window),
            compress="deflate",
            tiled=True,
            blockxsize=128,
            blockysize=128,
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with rasterio.open(output_path, "w", **profile) as output:
            output.write(data)
            output.update_tags(**source.tags())
            if source.descriptions[0]:
                output.set_band_description(1, source.descriptions[0])
    print(f"Created smoke DEM: {display_path(output_path)}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create the small Nuoro-Oliena end-to-end workflow dataset.")
    parser.add_argument("--catalogue", type=Path, default=SOURCE_CATALOGUE)
    parser.add_argument("--dem", type=Path, default=SOURCE_DEM)
    parser.add_argument("--output-root", type=Path, default=OUTPUT_ROOT)
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    create_planet_crops(args.catalogue, args.output_root, args.overwrite)
    create_dem_crop(args.dem, args.output_root, args.overwrite)
    print(f"Smoke-test inputs are ready in {display_path(args.output_root)}")


if __name__ == "__main__":
    main()
