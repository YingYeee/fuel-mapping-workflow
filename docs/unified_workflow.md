# Unified Workflow Runner

`pipelines/run_workflow.py` resolves paths from a project configuration and
calls the existing stage scripts in sequence. Scientific processing remains in
the stage scripts.

## Command

```bash
conda activate fuel_mapping_env
python pipelines/run_workflow.py --config configs/project.yml
```

Ordered stages:

```text
catalogue
-> validation
-> radiometric_masking
-> topographic_correction
-> mosaicking
-> temporal_composition
-> feature_extraction
```

| Step | Script called | Main output passed forward |
| --- | --- | --- |
| `catalogue` | `scripts/build_catalogue.py` | `catalogue_scenes.csv` |
| `validation` | `scripts/validate_planet_inputs.py` | `validation_report.csv` |
| `radiometric_masking` | `pipelines/preprocess/run_radiometric_masking.py` | `radiometric_masked_catalogue.csv` |
| `topographic_correction` | `scripts/prepare_dem_terrain.py`, `pipelines/preprocess/run_topographic_correction.py` | `topographic_corrected_catalogue.csv` |
| `mosaicking` | `pipelines/preprocess/run_same_date_mosaicking.py` | `same_date_mosaic_catalogue.csv` |
| `temporal_composition` | `pipelines/preprocess/run_temporal_composition.py` | `temporal_composite_catalogue.csv` |
| `feature_extraction` | `pipelines/feature_extraction/run_feature_extraction.py` | `feature_catalogue.csv`, `feature_stack.vrt` |

## Configuration

`configs/project.yml` defines project paths and points to
`configs/preprocessing.yml` through `processing_config`. If that key is absent,
the runner looks for `preprocessing.yml` beside the selected project file.
Relative paths are resolved from the repository root.

Important path keys:

```text
raw_planet_orders
raw_dem
output_root
```

When `output_root` is set, the runner derives catalogues, intermediate rasters,
processed features, and `workflow_summary.csv` below that root. This keeps
smoke-test and regional outputs separate from normal project outputs.

The runner passes feature-extraction values from `configs/preprocessing.yml` to
the feature CLI. Earlier preprocessing values in that file document fixed
constants used by the corresponding scripts.

## Common Options

```bash
# Limit catalogue construction and scene-level processing
python pipelines/run_workflow.py --config configs/project.yml --limit 2

# Select one scene where supported
python pipelines/run_workflow.py --config configs/project.yml \
  --scene-id 20260629_101056_36_255c

# Run an inclusive step range
python pipelines/run_workflow.py --config configs/project.yml \
  --from-step topographic_correction --to-step temporal_composition

# Inspect configuration, selected scenes, paths, and commands
python pipelines/run_workflow.py --config configs/project.yml --dry-run

# Rebuild requested raster outputs
python pipelines/run_workflow.py --config configs/project.yml --overwrite
```

`--from-step` requires earlier-stage catalogues to exist. `--scene-id` does not
produce a useful multi-date composite by itself; use `configs/smoke_test.yml`
for a small end-to-end run.

## Regional Runs

Process large collections as separate regions by giving each region its own
Planet order directory and `output_root`:

```yaml
project:
  name: fuel_mapping_region_01
  crs: EPSG:32632
  pixel_size_m: 3

processing_config: configs/preprocessing.yml

paths:
  output_root: data/runs/region_01
  raw_planet_orders: data/raw/planet/regions/region_01/orders
  raw_dem: data/raw/dem/copernicus_glo30_sardinia_dsm.tif
```

```bash
python pipelines/run_workflow.py --config configs/region_01.yml
```

Terrain products can be shared across regions only when the same DEM, CRS, and
terrain settings are used. Scene, mosaic, composite, and feature outputs should
remain region-specific.

## Reuse, Logging, and Failures

Expensive raster stages reuse existing outputs unless `--overwrite` is passed.
Catalogue construction and validation are refreshed because they are quick and
record the current selection.

The runner appends one row per stage to:

```text
<output_root>/catalogues/workflow_summary.csv
```

Fields:

```text
run_id,step,status,command,processing_seconds
```

If a command fails, the runner records `status=failed` for that stage and
stops.

## Smoke Test

```bash
python pipelines/run_workflow.py --config configs/smoke_test.yml
python tests/run_workflow_smoke.py
```

The acceptance test verifies dry-run behavior, all seven stages, catalogue
handoff, output reuse, overwrite, failure logging, the two-scene 2026-06-28
mosaic, the three-date composite, observation counts, six derived features, and
the 14-band VRT.

