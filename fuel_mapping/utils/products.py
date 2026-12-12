"""Small, fail-closed product-set commits for aggregate processing stages."""
from __future__ import annotations

import json
from pathlib import Path

import rasterio
from rasterio.windows import Window


def file_record(path: Path) -> dict:
    stat = path.stat()
    return {"path": str(path.resolve()), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def request_record(inputs: list[Path], parameters: dict) -> dict:
    return {"version": 1, "inputs": [file_record(p) for p in inputs], "parameters": parameters}


def check_readable(paths: list[Path]) -> None:
    """Check nonempty files, JSON/CSV syntax and raster sample reads, not every pixel."""
    import csv
    for path in paths:
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"Missing or empty output: {path}")
        if path.suffix in (".tif", ".vrt"):
            with rasterio.open(path) as src:
                if not src.crs or min(src.width, src.height, src.count) < 1:
                    raise ValueError(f"Invalid raster metadata: {path}")
                for col, row in ((0, 0), (src.width // 2, src.height // 2), (src.width - 1, src.height - 1)):
                    src.read(window=Window(col, row, 1, 1))
                    src.dataset_mask(window=Window(col, row, 1, 1))
        elif path.suffix == ".json":
            json.loads(path.read_text())
        elif path.suffix == ".csv":
            with path.open(newline="") as stream:
                if not list(csv.DictReader(stream)):
                    raise ValueError(f"Empty catalogue: {path}")


def reusable(outputs: list[Path], marker: Path, request: dict, overwrite: bool) -> bool:
    if overwrite:
        return False
    if not marker.exists() and not any(p.exists() for p in outputs):
        return False
    try:
        saved = json.loads(marker.read_text())
        if saved["request"] != request:
            raise ValueError("Inputs or parameters have changed")
        if saved["outputs"] != [file_record(p) for p in outputs]:
            raise ValueError("Output set has changed")
        check_readable(outputs)
    except (OSError, ValueError, KeyError, rasterio.errors.RasterioError) as error:
        raise ValueError(
            f"Cannot safely reuse {marker.parent}: incomplete, changed, or legacy outputs. "
            "Use --overwrite or a new output directory. " + str(error)
        ) from error
    return True


def publish(staged: list[Path], outputs: list[Path], marker: Path, request: dict) -> None:
    """Publish closed files individually; a last-written marker commits the entire set.

    A crash between replacements leaves no valid marker, so the next run refuses reuse.
    The caller validates staged rasters before this operation. Concurrent writers to
    the same output directory are not supported.
    """
    marker.unlink(missing_ok=True)
    for source, destination in zip(staged, outputs):
        destination.parent.mkdir(parents=True, exist_ok=True)
        source.replace(destination)
    check_readable(outputs)
    temporary = marker.with_suffix(".json.tmp")
    temporary.write_text(json.dumps({"request": request, "outputs": [file_record(p) for p in outputs]}, indent=2))
    temporary.replace(marker)
