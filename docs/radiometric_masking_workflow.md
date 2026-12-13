# Radiometric and UDM2 Masking

This is the first raster-processing stage after catalogue construction and
structural validation.

## Inputs and Outputs

Inputs:

```text
catalogue_scenes.csv
validation_report.csv
Planet 8-band ortho_analytic_8b_sr GeoTIFFs
matching 8-band UDM2 GeoTIFFs
```

Outputs:

```text
data/outputs/default/intermediate/planet/01_radiometric_masked/
data/outputs/default/catalogues/radiometric_masked_catalogue.csv
data/outputs/default/catalogues/radiometric_processing_summary.csv
```

Normal execution:

```bash
python pipelines/run_workflow.py --config configs/project.yml
```

Direct debugging command:

```bash
python pipelines/preprocess/run_radiometric_masking.py
```

## Eligibility

A scene is processed only when:

```text
catalogue_scenes.csv: usable = yes
validation_report.csv: valid = yes
```

`usable` is the metadata quality screen. `valid` confirms file readability,
eight SR and UDM2 bands, and SR/UDM2 grid alignment.

## Reflectance and Mask Rule

Planet SR input is already bottom-of-atmosphere surface reflectance. The stage
does not perform atmospheric correction.

```text
physical reflectance = stored UInt16 value * 0.0001
output nodata = 0
```

UDM2 bands:

```text
B1 clear
B2 snow
B3 shadow
B4 light haze
B5 heavy haze
B6 cloud
B7 confidence
B8 unusable bit mask
```

Retained pixels satisfy:

```text
clear == 1
snow == 0
shadow == 0
light_haze == 0
heavy_haze == 0
cloud == 0
unusable == 0
```

The pixel must also be non-nodata in every SR band. Band 7 confidence is not
used as an extra threshold. Rejected pixels are set to zero in all eight bands.

## Output Metadata

Each accepted scene produces:

```text
<scene_id>_boa_reflectance_masked.tif
```

The output keeps the input CRS, transform, size, band order, and band
descriptions. It is compressed UInt16 with nodata zero, predictor 2, and scale
metadata `0.0001`. Existing source overview levels are rebuilt when present.

The current output catalogue contains:

```text
scene_id,output_path
```

The append-only summary contains:

```text
run_id,scene_id,status,reason,output_path,processing_seconds
```

Common statuses are `processed`, `skipped_exists`, `skipped`, and `pending`
for summary-only mode.

## Direct Options

```bash
python pipelines/preprocess/run_radiometric_masking.py --limit 1
python pipelines/preprocess/run_radiometric_masking.py \
  --scene-id 20260629_101056_36_255c
python pipelines/preprocess/run_radiometric_masking.py \
  --scene-id 20260629_101056_36_255c --overwrite
```

Without `--overwrite`, an existing expected raster is reported as
`skipped_exists`.

