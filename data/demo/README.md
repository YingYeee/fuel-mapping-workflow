# Oliena demo inputs

From the repository root, with the project environment active, run

```bash
python pipelines/run_workflow.py --config configs/demo.yml
```

## Input data

- `planet/orders/oliena_demo/` contains a local manifest, cropped eight-band
  PlanetScope surface reflectance, matching UDM2 masks and JSON metadata.
  The original scene-level quality percentages are retained for mosaic priority.
- `dem/oliena_dem.tif` is a Copernicus GLO-30 surface model subset with a
  3 km buffer to calculate slope and aspect.
- The demo uses the repository's ISTAT Sardinia boundary in
  `data/raw/vector/boundaries/sardinia_admin_istat_2026.gpkg`. The area is inland.
  Coastal exclusion is tested separately in `tests/test_land_mask.py`.

| PlanetScope scene | Crop size in pixels |
| --- | --- |
| 20260626_104438_70_253a | 1024 × 1024 |
| 20260628_101103_02_2571 | 1024 × 1024 |
| 20260628_101105_36_2571 | 1024 × 573 |
| 20260629_101056_36_255c | 1024 × 1024 |

The second 28 June scene extends only partway into the window. It retains
its original footprint within the crop, including NoData. In the reference
run, this partial scene had fewer than 1,000 suitable terrain cells and used
the standard SCS fallback. The other three scenes fitted positive C values
for all eight bands.

## Expected results

Outputs are written under `data/outputs/demo/`. The demo covers the same
3.072 km square as the Oliena example in the report, using only 26–29 June
2026. Recomputing the terrain correction and NIR percentiles on these crops
can change individual values. For the full experiment, the processing
window extends beyond this square.

| Check | Expected result with the included inputs |
| --- | --- |
| Catalogue and validation | Four scenes, all valid |
| Daily mosaics | Three dates, with two inputs on 28 June |
| Median and count rasters | Two aligned 1024 × 1024 rasters, eight bands each |
| Minimum count across bands | Two or three dates |
| Derived features | Six bands in `processed/planet/features/derived_features.tif` |
| Final stack | 14 bands in `processed/planet/features/feature_stack.vrt` |
| Common valid area | 1,028,196 pixels in the reference run |

The 11 × 11 GLCM window requires five neighbours on each side.
The outer five pixels of the crop therefore have no complete predictor
vector. The central 1014 × 1014 pixels are valid.

## Rebuilding the inputs (maintainers only)

The distributed crops are ready to run. To recreate them from the original
four scenes, their local source catalogue and the full Sardinia DSM, use
`python scripts/create_smoke_test_data.py --demo --overwrite`. This replaces
the demo inputs only. The crop bounds in EPSG:32632 are 530964, 4459464,
534036, 4462536 (west, south, east, north).

Imagery and masks are derived from PlanetScope data © 2026 Planet Labs PBC.
Terrain data use Copernicus DEM GLO-30. The code licence does not replace
the source data licences. See the [source notes](../../references/README.md).
