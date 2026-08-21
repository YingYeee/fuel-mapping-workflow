# Temporal Composition Workflow

This stage creates one median temporal composite and one observation-count
raster from the same-date mosaics.

## Inputs and Outputs

Inputs:

```text
data/catalogues/same_date_mosaic_catalogue.csv
data/intermediate/planet/03_same_date_mosaic/*.tif
```

Outputs:

```text
data/intermediate/planet/04_temporal_composite/
data/catalogues/temporal_composite_catalogue.csv
data/catalogues/temporal_composite_processing_summary.csv
```

Normal execution:

```bash
python pipelines/run_workflow.py --config configs/project.yml
```

Direct command:

```bash
python pipelines/preprocess/run_temporal_composition.py
```

## Source Checks and Alignment

The script sorts mosaic catalogue rows by date and requires at least one input.
All sources must share band count, CRS, pixel resolution, and data types.

Daily mosaics may have different extents. The output grid covers the spatial
union at the reference 3 m resolution. Rasterio `WarpedVRT` aligns each source
to this grid without writing separate warped files. Processing uses
512 x 512-pixel blocks.

Nearest-neighbor resampling is used because the sources already contain stored
reflectance values at the same resolution; the VRT mainly aligns grids and
fills non-covered cells with zero nodata.

## Median and Observation Count

For each band and pixel:

```text
valid observation = stored value != 0
output = median(valid daily stored values)
output = 0 when no valid daily value exists
```

The composite output is:

```text
<start_date>_<end_date>_median_temporal_composite.tif
```

The observation-count output is:

```text
<start_date>_<end_date>_observation_count.tif
```

The count raster has eight UInt16 bands. Each value is the number of nonzero
daily observations for that spectral band and pixel. Feature extraction later
uses the minimum count across the eight bands.

## Catalogue and Summary

The temporal catalogue contains one current composite row:

```text
composite_id,start_date,end_date,method,output_path,observation_count_path
```

The append-only summary contains:

```text
run_id,composite_id,status,reason,output_path,observation_count_path,
input_mosaic_count,average_observations_per_pixel,processing_seconds
```

Common statuses are `processed`, `skipped_exists`, and `pending` for
summary-only mode.

## Reuse and Verification

If both expected outputs exist and `--overwrite` is absent, the stage reuses
them, recalculates the count quality metric, and records `skipped_exists`.

The smoke dataset contains three acquisition dates. The acceptance test checks
that the stage uses three daily mosaics and produces observation-count values
of 1, 2, and 3.

