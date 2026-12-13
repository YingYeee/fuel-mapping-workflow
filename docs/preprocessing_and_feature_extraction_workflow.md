# Preprocessing and Feature-Extraction Workflow

This document summarizes the implemented chain from local PlanetScope orders to
the final predictor stack. Runner options are documented in
`docs/unified_workflow.md`.

## Scope

```text
Planet SR + UDM2 + metadata + DEM
        -> catalogue
        -> validation
        -> radiometric masking
        -> topographic correction
        -> same-date mosaicking
        -> temporal median composition + observation count
        -> spectral and texture feature extraction
        -> 14-band logical feature stack
```

The workflow produces predictors for later fuel-category mapping. Supervised
classification and a complete Sardinia fuel map are downstream work.

## Execute

```bash
conda activate fuel_mapping_env
python pipelines/run_workflow.py --config configs/project.yml
```

Small end-to-end run:

```bash
python pipelines/run_workflow.py --config configs/smoke_test.yml
python tests/run_workflow_smoke.py
```

## Data Organization

```text
data/raw/                  original Planet orders, DEM, and vectors
data/outputs/default/catalogues/           catalogues, summaries, and parameter JSON
data/outputs/default/intermediate/dem/     prepared DSM, slope, and aspect
data/outputs/default/intermediate/planet/  preprocessing rasters
data/outputs/default/processed/planet/     default feature outputs
data/outputs/pilot/                 pilot inputs and sensitivity experiments
```

Large rasters are local outputs. Catalogues and summaries provide the
reproducibility record.

## Stages

### 1. Catalogue Construction

Script:

```text
scripts/build_catalogue.py
```

Inputs are Planet order manifests and referenced STAC, metadata, 8-band
surface-reflectance, and UDM2 files. Outputs:

```text
data/outputs/default/catalogues/catalogue_scenes.csv
data/outputs/default/catalogues/catalogue_metadata.json
```

The `usable` flag requires expected files, `cloud_cover <= 0.2`,
`clear_percent >= 80`, ground control, and standard image quality. `--scene-id`
and `--limit` are applied here, so the catalogue represents the selected scene
set.

### 2. Structural Validation

Script:

```text
scripts/validate_planet_inputs.py
```

The validator checks required catalogue and metadata fields, file readability,
eight SR bands, eight UDM2 bands, integer UDM2 type, CRS, shape and transform
alignment, nodata metadata, and sampled-value sanity checks.

Output:

```text
data/outputs/default/catalogues/validation_report.csv
scene_id,valid,errors,warnings
```

Only rows with `usable=yes` and `valid=yes` enter radiometric masking.

### 3. Radiometric and Quality Masking

Script:

```text
pipelines/preprocess/run_radiometric_masking.py
```

Planet surface reflectance is stored as UInt16:

```text
reflectance = stored value * 0.0001
output nodata = 0
```

The stage preserves UInt16 storage and applies one common UDM2 mask. Retained
pixels have `clear=1` and no snow, shadow, light haze, heavy haze, cloud, or
unusable flag. The pixel must also be non-nodata in every SR band.

Outputs:

```text
data/outputs/default/intermediate/planet/01_radiometric_masked/
data/outputs/default/catalogues/radiometric_masked_catalogue.csv
data/outputs/default/catalogues/radiometric_processing_summary.csv
```

### 4. DEM Preparation and Topographic Correction

Scripts:

```text
scripts/prepare_dem_terrain.py
pipelines/preprocess/run_topographic_correction.py
```

The Copernicus GLO-30 DSM is reprojected to EPSG:32632 at 30 m. GDAL `gdaldem`
derives slope and aspect. Quality masking runs on each validated SR and UDM2
pair's own grid. At the start of topographic correction, masked scenes in another
CRS are read through a nearest-neighbour `WarpedVRT` at 3 m in EPSG:32632.
Only the corrected GeoTIFF is written. Scenes already in EPSG:32632 use their
existing grids. A corrected file in another CRS must be regenerated with
`--overwrite` or in a new output directory.

The correction uses mixed-scale SCS+C:

```text
calculate illumination and band C factors on the 30 m terrain grid
resample continuous illumination variables to the 3 m Planet grid
correct pixels with slope > 10 degrees and cos(i) >= cos(80 degrees)
cap each band correction factor at 3.0
leave flat and very low-illumination pixels unchanged
```

Outputs:

```text
data/outputs/default/intermediate/dem/
data/outputs/default/catalogues/terrain_catalogue.csv
data/outputs/default/intermediate/planet/02_topographic_corrected/
data/outputs/default/catalogues/topographic_corrected_catalogue.csv
data/outputs/default/catalogues/topographic_processing_summary.csv
```

The output remains UInt16 scaled reflectance with nodata zero.

### 5. Same-Date Mosaicking

Script:

```text
pipelines/preprocess/run_same_date_mosaicking.py
```

Topographically corrected scenes are grouped by acquisition date. Within each
date, inputs are sorted from lower to higher metadata quality
(`clear_percent`, then `cloud_cover`) before GDAL builds a nodata-aware VRT and
translates it to GeoTIFF. Higher-priority valid pixels replace overlap pixels;
nodata holes remain transparent.

Outputs:

```text
data/outputs/default/intermediate/planet/03_same_date_mosaic/
data/outputs/default/catalogues/same_date_mosaic_catalogue.csv
data/outputs/default/catalogues/same_date_mosaic_processing_summary.csv
```

### 6. Temporal Composition

Script:

```text
pipelines/preprocess/run_temporal_composition.py
```

Daily mosaics are sorted by date and aligned to a common 3 m union grid. For
each band and pixel, zero nodata is ignored and the median of valid daily
values is written. A separate eight-band observation-count raster stores the
number of valid observations per band and pixel.

Outputs:

```text
data/outputs/default/intermediate/planet/04_temporal_composite/
    <start>_<end>_median_temporal_composite.tif
    <start>_<end>_observation_count.tif
data/outputs/default/catalogues/temporal_composite_catalogue.csv
data/outputs/default/catalogues/temporal_composite_processing_summary.csv
```

### 7. Feature Extraction

Script:

```text
pipelines/feature_extraction/run_feature_extraction.py
```

The stage writes six Float32 derived bands:

```text
NDVI
NDRE
NIR GLCM contrast
NIR GLCM homogeneity
NIR GLCM entropy
NIR SCGD
```

Default texture settings are 16 gray levels, an 11 x 11 GLCM window, and a
5 x 5 SCGD window. NIR quantization uses shared 2nd-98th percentile limits over
the selected extent. Texture output requires every pixel in the window to pass
the reflectance and minimum-observation rule. The configurable test default is
2 valid dates in every source band, matching the current full-extent and pilot
runs. This tests exclusion of single-date pixels; it is not a fixed scientific
requirement or an optimized threshold. Values such as 1 or 3 remain selectable.

NIR is fixed as the texture source in the current implementation. It provides
a vegetation-sensitive baseline while limiting computation, storage, and
redundant predictors, but it has not been established as the optimal band for
fuel classification. Future classification work should compare candidate
bands through feature-group ablation with spatial cross-validation.

Outputs:

```text
data/outputs/default/processed/planet/features/derived_features.tif
data/outputs/default/processed/planet/features/feature_stack.vrt
data/outputs/default/catalogues/feature_catalogue.csv
data/outputs/default/catalogues/feature_processing_summary.csv
data/outputs/default/catalogues/feature_quantization_parameters.json
```

`feature_stack.vrt` references the eight corrected reflectance bands and six
derived bands. Its dataset mask is valid only where all 14 predictors are
available.

## Verification Evidence

The smoke dataset contains four scene crops from three dates over a
384 x 256-pixel Nuoro-Oliena window. The acceptance test verifies:

- four catalogue and validation rows;
- four radiometric and four topographic scene outputs;
- three daily mosaics, including two contributors on 2026-06-28;
- one three-date median composite;
- observation-count values of 1, 2, and 3;
- six derived feature bands;
- one logical 14-band feature stack;
- dry-run, output reuse, overwrite, and failure logging.

The test confirms workflow handoff and implementation behavior on a small
representative dataset. It does not measure fuel-class accuracy, full-island
runtime, or transferability of the texture defaults.
