# Topographic Correction Workflow

This stage prepares DEM terrain products and applies mixed-scale SCS+C
topographic correction to radiometrically masked PlanetScope scenes.

## Inputs and Outputs

Inputs:

```text
data/outputs/default/catalogues/radiometric_masked_catalogue.csv
data/outputs/default/catalogues/catalogue_scenes.csv
data/raw/dem/copernicus_glo30_sardinia_dsm.tif
```

Outputs:

```text
data/outputs/default/intermediate/dem/
data/outputs/default/catalogues/terrain_catalogue.csv
data/outputs/default/intermediate/planet/02_topographic_corrected/
data/outputs/default/catalogues/topographic_corrected_catalogue.csv
data/outputs/default/catalogues/topographic_processing_summary.csv
```

Normal execution:

```bash
python pipelines/run_workflow.py --config configs/project.yml
```

Direct commands:

```bash
python scripts/prepare_dem_terrain.py
python pipelines/preprocess/run_topographic_correction.py
```

## Terrain Preparation

`scripts/prepare_dem_terrain.py` reads the Copernicus GLO-30 DSM, reprojects it
to EPSG:32632 at 30 m, and writes:

```text
copernicus_glo30_sardinia_dsm_utm32632.tif
copernicus_glo30_sardinia_slope_deg_utm32632.tif
copernicus_glo30_sardinia_aspect_deg_utm32632.tif
```

Slope and aspect are generated with GDAL `gdaldem`. If all outputs already
exist, the script rewrites the terrain catalogue and reuses the rasters unless
`--overwrite` is passed.

## Correction Method

`catalogue_scenes.csv` supplies `sun_elevation` and `sun_azimuth`. Radiometric
inputs are UInt16 scaled reflectance with nodata zero and scale factor
`0.0001`.

Processing steps:

```text
1. Calculate local illumination on the 30 m terrain grid.
2. Average-downsample each 3 m reflectance band to the terrain grid.
3. Estimate one SCS+C C factor per band at 30 m.
4. Resample continuous illumination variables and slope to the 3 m scene grid.
5. Correct only pixels with slope > 10 degrees and cos_i >= cos(80 degrees).
6. Clip the correction factor to a maximum of 3.0.
7. Store corrected reflectance as UInt16 with nodata 0 and scale 0.0001.
```

Local illumination:

```text
cos_i = cos(sun_zenith) * cos(slope)
      + sin(sun_zenith) * sin(slope) * cos(sun_azimuth - aspect)
```

SCS+C correction:

```text
corrected = observed * (cos(slope) * cos(sun_zenith) + C) / (cos_i + C)
```

Aspect is not resampled directly to 3 m because it is a circular angle. The
script computes illumination variables at 30 m and resamples those continuous
variables instead.

## Thresholds

Correction is applied only where:

```text
slope > 10 degrees
cos_i >= cos(80 degrees)
```

Pixels below the illumination threshold are kept as radiometrically masked
reflectance, not converted to nodata. The correction factor is capped at `3.0`
to limit band-specific over-amplification in steep low-illumination terrain.
The parameter rationale is in `docs/topographic_correction_thresholds.md`.

## Outputs

Each scene produces:

```text
<scene_id>_boa_reflectance_topocorrected.tif
```

The output is compressed tiled UInt16 scaled reflectance with nodata zero,
scale metadata `0.0001`, copied band descriptions, and one overview level.

The current output catalogue contains:

```text
scene_id,output_path
```

The append-only summary contains:

```text
run_id,scene_id,status,reason,output_path,processing_seconds
```

## Direct Options

```bash
python pipelines/preprocess/run_topographic_correction.py --limit 1
python pipelines/preprocess/run_topographic_correction.py \
  --scene-id 20260629_101056_36_255c
python pipelines/preprocess/run_topographic_correction.py \
  --scene-id 20260629_101056_36_255c --overwrite
```

The unified runner passes `--overwrite` to both terrain preparation and
topographic correction when regeneration is requested.

## Optional QA Scripts

These fixed-area diagnostics are not workflow stages or acceptance tests:

| Script | Purpose | Output |
| --- | --- | --- |
| `scripts/check_topographic_anomaly.py` | Inspect a known low-illumination anomaly in scene `20260626_104438_70_253a`. | `data/outputs/default/catalogues/topographic_anomaly_check.csv` |
| `scripts/check_topographic_correction_cv.py` | Compare before/after mean, standard deviation, and coefficient of variation in two development boxes. | `data/outputs/default/catalogues/topographic_cv_check.csv` |

Run them only when the original full-scene products and DEM derivatives are
available.

