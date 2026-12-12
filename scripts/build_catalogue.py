from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

WORKFLOW_ROOT = Path(__file__).resolve().parents[1]
if str(WORKFLOW_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKFLOW_ROOT))

from fuel_mapping.utils.paths import PROJECT_ROOT, display_path

PLANET_ORDERS_ROOT = PROJECT_ROOT / "data" / "raw" / "planet" / "orders"
CATALOGUE_PATH = PROJECT_ROOT / "data" / "catalogues" / "catalogue_scenes.csv"
METADATA_PATH = PROJECT_ROOT / "data" / "catalogues" / "catalogue_metadata.json"


FIELDNAMES = [
    "scene_key",
    "scene_id",
    "data_scope",
    "order_name",
    "order_path",
    "is_clipped",
    "acquired",
    "item_type",
    "instrument",
    "product_bundle",
    "sr_path",
    "udm2_path",
    "metadata_path",
    "cloud_cover",
    "clear_percent",
    "ground_control",
    "quality_category",
    "sun_elevation",
    "sun_azimuth",
    "epsg",
    "pixel_size_m",
    "width",
    "height",
    "usable",
    "notes",
]


def read_json(path: Path) -> dict:
    """Read a JSON file into a dictionary."""
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def find_manifest_paths(orders_root: Path = PLANET_ORDERS_ROOT) -> list[Path]:
    """Return Planet order manifests below the requested orders directory."""
    if not orders_root.exists():
        return []
    return sorted(orders_root.glob("*/manifest.json"))


def manifest_files_by_asset(manifest: dict, asset_type: str) -> list[dict]:
    matches = []
    for file_info in manifest.get("files", []):
        annotations = file_info.get("annotations", {})
        if annotations.get("planet/asset_type") == asset_type:
            matches.append(file_info)
    return matches


def manifest_metadata_file(manifest: dict, scene_id: str) -> dict | None:
    expected = f"PSScene/{scene_id}_metadata.json"
    for file_info in manifest.get("files", []):
        if file_info.get("path") == expected:
            return file_info
    return None


def stac_item_path(order_dir: Path, scene_id: str) -> Path:
    return order_dir / "PSScene" / f"{scene_id}.json"


def asset_by_type(stac_item: dict, asset_type: str) -> dict:
    for asset in stac_item.get("assets", {}).values():
        if asset.get("pl:asset_type") == asset_type:
            return asset
    return {}

# Check that both raster files exist and that the scene meets the cloud cover,
# clear coverage, ground control, and quality requirements.
def is_usable(props: dict, sr_path: Path, udm2_path: Path) -> str:
    cloud_cover = props.get("cloud_cover")
    clear_percent = props.get("clear_percent")
    ground_control = props.get("ground_control")
    quality_category = props.get("quality_category")

    has_files = sr_path.exists() and udm2_path.exists()
    good_cloud = cloud_cover is not None and float(cloud_cover) <= 0.2
    good_clear = clear_percent is not None and float(clear_percent) >= 80
    good_geometry = ground_control is True
    good_quality = quality_category == "standard"

    return "yes" if all([has_files, good_cloud, good_clear, good_geometry, good_quality]) else "no"

# Build one catalogue row by matching an SR image to its UDM2 mask and collecting
# its file paths and scene metadata.
def row_from_scene_asset(manifest_path: Path, manifest: dict, sr_file: dict) -> dict:
    order_dir = manifest_path.parent
    order_name = order_dir.name
    scene_id = sr_file.get("annotations", {}).get("planet/item_id", "")
    if not scene_id:
        raise ValueError(f"Missing planet/item_id for SR asset in {manifest_path}")

    udm2_candidates = [
        file_info
        for file_info in manifest_files_by_asset(manifest, "ortho_udm2")
        if file_info.get("annotations", {}).get("planet/item_id") == scene_id
    ]
    if len(udm2_candidates) != 1:
        raise ValueError(f"Expected 1 UDM2 asset for scene {scene_id} in {manifest_path}, got {len(udm2_candidates)}")
    udm2_file = udm2_candidates[0]

    metadata_file = manifest_metadata_file(manifest, scene_id)
    if metadata_file is None:
        raise ValueError(f"Missing metadata JSON for scene {scene_id} in {manifest_path}")

    sr_path = order_dir / sr_file["path"]
    udm2_path = order_dir / udm2_file["path"]
    metadata_path = order_dir / metadata_file["path"]
    item_path = stac_item_path(order_dir, scene_id)

    metadata = read_json(metadata_path)
    stac_item = read_json(item_path)
    props = metadata.get("properties", {})
    sr_asset = asset_by_type(stac_item, "ortho_analytic_8b_sr")

    shape = sr_asset.get("proj:shape") or ["", ""]
    height = shape[0] if len(shape) >= 1 else ""
    width = shape[1] if len(shape) >= 2 else ""
    transform = sr_asset.get("proj:transform") or []
    pixel_size = abs(float(transform[0])) if transform else props.get("pixel_resolution", "")

    is_clipped = "yes" if "_clip" in sr_path.name else "no"
    clip_tag = "clip" if is_clipped == "yes" else "raw"
    scene_key = "_".join(["planet", scene_id, clip_tag])

    return {
        "scene_key": scene_key,
        "scene_id": scene_id,
        "data_scope": "planet",
        "order_name": order_name,
        "order_path": display_path(order_dir),
        "is_clipped": is_clipped,
        "acquired": props.get("acquired", ""),
        "item_type": props.get("item_type", ""),
        "instrument": props.get("instrument", ""),
        "product_bundle": sr_file.get("annotations", {}).get("planet/bundle_type", ""),
        "sr_path": display_path(sr_path),
        "udm2_path": display_path(udm2_path),
        "metadata_path": display_path(metadata_path),
        "cloud_cover": props.get("cloud_cover", ""),
        "clear_percent": props.get("clear_percent", ""),
        "ground_control": props.get("ground_control", ""),
        "quality_category": props.get("quality_category", ""),
        "sun_elevation": props.get("sun_elevation", ""),
        "sun_azimuth": props.get("sun_azimuth", ""),
        "epsg": sr_asset.get("proj:epsg", ""),
        "pixel_size_m": pixel_size,
        "width": width,
        "height": height,
        "usable": is_usable(props, sr_path, udm2_path),
        "notes": "",
    }

# Read one order manifest and return one catalogue row for each 8-band SR image
# listed in it.
def rows_from_order(manifest_path: Path) -> list[dict]:
    manifest = read_json(manifest_path)
    sr_files = manifest_files_by_asset(manifest, "ortho_analytic_8b_sr")
    if not sr_files:
        raise ValueError(f"Missing ortho_analytic_8b_sr in {manifest_path}")
    return [row_from_scene_asset(manifest_path, manifest, sr_file) for sr_file in sr_files]


def sort_key(row: dict) -> tuple:
    return (
        row["acquired"],
        row["scene_id"],
        row["is_clipped"],
        row["order_name"],
    )


def write_catalogue(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)


def write_metadata(
    path: Path,
    rows: list[dict],
    orders_root: Path,
    catalogue_path: Path,
) -> None:
    seen = {}
    duplicate_candidates = []
    duplicate_fields = [
        "scene_id",
        "data_scope",
        "is_clipped",
        "product_bundle",
    ]

    for row in rows:
        key = tuple(row[field] for field in duplicate_fields)
        if key in seen:
            duplicate_candidates.append(
                {
                    "duplicate_key": dict(zip(duplicate_fields, key)),
                    "first_scene_key": seen[key]["scene_key"],
                    "first_order_path": seen[key]["order_path"],
                    "duplicate_scene_key": row["scene_key"],
                    "duplicate_order_path": row["order_path"],
                }
            )
        else:
            seen[key] = row

    metadata = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_root": display_path(orders_root.parent),
        "orders_root": display_path(orders_root),
        "catalogue_path": display_path(catalogue_path),
        "scene_count": len(rows),
        "data_scope": "planet",
        "duplicate_rule": duplicate_fields,
        "duplicate_candidate_count": len(duplicate_candidates),
        "duplicate_candidates": duplicate_candidates,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)
        f.write("\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a Planet scene catalogue from local order manifests.")
    parser.add_argument("--orders-root", type=Path, default=PLANET_ORDERS_ROOT)
    parser.add_argument("--catalogue", type=Path, default=CATALOGUE_PATH)
    parser.add_argument("--metadata", type=Path, default=METADATA_PATH)
    parser.add_argument("--scene-id", help="Keep only one Planet scene ID.")
    parser.add_argument("--limit", type=int, help="Keep only the first N scenes after sorting.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.limit is not None and args.limit < 1:
        raise ValueError("--limit must be at least 1.")

    rows = []
    for path in find_manifest_paths(args.orders_root):
        rows.extend(rows_from_order(path))
    rows = sorted(rows, key=sort_key)
    if args.scene_id:
        rows = [row for row in rows if row["scene_id"] == args.scene_id]
    if args.limit is not None:
        rows = rows[: args.limit]

    write_catalogue(args.catalogue, rows)
    write_metadata(args.metadata, rows, args.orders_root, args.catalogue)
    print(f"Wrote {len(rows)} rows to {display_path(args.catalogue)}")
    print(f"Wrote metadata to {display_path(args.metadata)}")


if __name__ == "__main__":
    main()
