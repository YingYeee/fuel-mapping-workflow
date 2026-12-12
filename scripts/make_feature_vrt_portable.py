"""Convert existing feature-stack VRT links without recomputing any raster."""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from fuel_mapping.utils.products import check_readable


def convert(path: Path) -> bool:
    path = path.resolve()
    check_readable([path])
    tree = ET.parse(path)
    changed = False
    for node in tree.findall('.//SourceFilename'):
        if node.get('relativeToVRT') != '1':
            target = Path(node.text)
            if not target.is_absolute():
                raise ValueError(f'Ambiguous unmarked relative source: {node.text}')
            if not target.exists():
                raise FileNotFoundError(target)
            node.text = os.path.relpath(target, path.parent)
            node.set('relativeToVRT', '1')
            changed = True
    if changed:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.vrt', delete=False) as stream:
            temporary = Path(stream.name)
        try:
            tree.write(temporary, encoding='UTF-8', xml_declaration=True)
            check_readable([temporary])
            # Rewriting a product invalidates any previous complete-set marker.
            (path.parent / 'feature_complete.json').unlink(missing_ok=True)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', type=Path, nargs='+', help='Existing feature_stack.vrt files')
    args = parser.parse_args()
    for path in args.paths:
        print(f'{path}: {"converted" if convert(path) else "already relative"}')


if __name__ == '__main__':
    main()
