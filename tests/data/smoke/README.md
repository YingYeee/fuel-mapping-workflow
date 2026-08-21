# Nuoro-Oliena Smoke-Test Data

This directory contains small derived subsets of four local PlanetScope scenes.
No new imagery is downloaded by the tests.

The subset covers a 1,152 m by 768 m window in EPSG:32632:

- 2026-06-26 and 2026-06-29 each cover the full 384 by 256-pixel window.
- Two 2026-06-28 crops are 256 by 256 pixels and overlap by 128 pixels.

This design exercises:

- one real two-scene same-date mosaic;
- one three-date temporal median composite;
- observation-count values of 1, 2, and 3;
- extraction of the final 14-band logical feature stack.

The DEM is a buffered crop of the local Copernicus GLO-30 input. Crop extents
are defined in `scripts/create_smoke_test_data.py` and can be recreated when
the original locally licensed inputs are available:

```bash
python scripts/create_smoke_test_data.py --overwrite
```

These files are test derivatives. Planet licence restrictions that apply to
the source imagery also apply to sharing these crops.

