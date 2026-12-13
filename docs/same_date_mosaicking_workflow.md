# Same-Date Mosaicking Workflow

This stage combines topographically corrected PlanetScope scenes acquired on
the same date.

## Inputs and Outputs

Inputs:

```text
data/outputs/default/catalogues/topographic_corrected_catalogue.csv
data/outputs/default/catalogues/catalogue_scenes.csv
```

Outputs:

```text
data/outputs/default/intermediate/planet/03_same_date_mosaic/
data/outputs/default/catalogues/same_date_mosaic_catalogue.csv
data/outputs/default/catalogues/same_date_mosaic_processing_summary.csv
```

Normal execution:

```bash
python pipelines/run_workflow.py --config configs/project.yml
```

Direct command:

```bash
python pipelines/preprocess/run_same_date_mosaicking.py
```

Input rasters are UInt16 scaled reflectance with nodata zero and scale metadata
`0.0001`.

## Method

The script joins the topographic catalogue to `catalogue_scenes.csv` by
`scene_id` and groups rows by acquisition date:

```text
date = acquired[:10]
```

Within each date, rows are sorted so lower-quality scenes are written first and
higher-quality scenes are written later:

```text
clear_percent ascending
cloud_cover descending
```

GDAL VRT mosaicking is order dependent. Later inputs have priority, while
nodata pixels remain transparent when `-srcnodata 0` is used. This gives a
deterministic metadata-based overlap rule:

```text
primary priority: higher clear_percent
secondary priority: lower cloud_cover
```

The workflow does not compute per-pixel illumination quality or distance-based
weights for mosaicking.

For each date, the script writes an absolute path list:

```text
_tmp/inputs_YYYY-MM-DD.txt
```

It then runs:

```bash
gdalbuildvrt \
  -srcnodata 0 \
  -vrtnodata 0 \
  temp_mosaic_YYYY-MM-DD.vrt \
  -input_file_list inputs_YYYY-MM-DD.txt
```

and translates the VRT to:

```text
YYYY-MM-DD_sardinia_topocorrected_mosaic.tif
```

with compressed, tiled UInt16 GeoTIFF settings. The script resets scale
metadata and band descriptions with rasterio and builds overview level 8.

## Catalogue and Summary

The current mosaic catalogue contains:

```text
date,output_path,contributing_scene_count,scene_ids
```

The append-only summary contains:

```text
run_id,date,status,reason,output_path,contributing_scene_count,processing_seconds
```

Common statuses are `processed`, `skipped_exists`, `pending`, and `failed`.

## Direct Options

```bash
python pipelines/preprocess/run_same_date_mosaicking.py --date 2026-06-29
python pipelines/preprocess/run_same_date_mosaicking.py --limit 1
python pipelines/preprocess/run_same_date_mosaicking.py --overwrite
```

In the direct script, `--limit` limits date groups. In the unified runner,
`--limit` first limits input scenes during catalogue construction.

## Verification

The smoke dataset has two overlapping 2026-06-28 crops. The acceptance test
checks that they produce one two-scene daily mosaic and that one-scene dates
also produce valid mosaics.

