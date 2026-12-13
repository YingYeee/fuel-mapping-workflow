# PlanetScope fuel mapping workflow

This course project prepares spectral and texture predictors for vegetation
fuel mapping in Sardinia. The output is a 14-band feature stack for subsequent
classification.

## Run the Oliena demo

Download or clone the repository, open a terminal in its root directory and
run the following commands. The first command creates the Conda environment
once. All demo inputs are included. No Planet account, external data download
or configuration edits are needed.

```bash
conda env create -f environment.yml
conda activate fuel_mapping_env
python pipelines/run_workflow.py --config configs/demo.yml
```

The final file is `data/outputs/demo/processed/planet/features/feature_stack.vrt`.
Keep the output folders together because the VRT references two GeoTIFFs.

The demo runs all seven stages on four PlanetScope crops from three dates.
The two images from 28 June overlap. The result covers the 1024 × 1024 pixel
Oliena window shown in Figure 11 of the report. The shorter date range and
locally fitted parameters mean that pixel values can differ from the
nine-scene results. See [demo inputs and expected results](data/demo/README.md).

### Inspect the results

In QGIS, add `feature_stack.vrt` as a raster layer. For natural colour, use
bands 6, 4 and 2 as red, green and blue. For a single feature, select
singleband pseudocolour and choose a band from the table.

| Bands | Contents |
| --- | --- |
| 1–8 | Median surface reflectance |
| 9–10 | NDVI and NDRE |
| 11–13 | GLCM contrast, homogeneity and entropy |
| 14 | SCGD |

The terminal should end with `Workflow completed successfully`. Check
`data/outputs/demo/catalogues/validation_report.csv` for four valid inputs
and `data/outputs/demo/catalogues/feature_catalogue.csv` for 14 predictors.
The final grid uses 3 m pixels in EPSG:32632. To rebuild after changing
inputs or moving an existing run, repeat the demo command with `--overwrite`.

## Other configurations

Only `configs/demo.yml` is needed for the demonstration. Each project file
loads its processing settings automatically. Pass a **project file** to
`--config`.

| Project file in `configs/` | Use | Input data |
| --- | --- | --- |
| `demo.yml` | Oliena demonstration with land masking | Included |
| `smoke_land_mask.yml` | Small land-masked test | Included |
| `smoke_test.yml` | Small test without land masking | Included |
| `nine_scenes_land.yml` | Full land-masked experiment | Supply the selected orders and DSM |
| `project.yml` | Default unmasked workflow | Supply local orders and DSM |

The demo and land-masked runs share `nine_scenes_land_preprocessing.yml`.
The default and unmasked smoke runs use `preprocessing.yml` and
`smoke_preprocessing.yml`, respectively. The full experiment is described
in [the nine-scene manual](docs/nine_scene_land_mask_manual.md).

## Workflow and advanced options

The runner calls the stage scripts in this order:

```text
catalogue -> validation -> radiometric_masking -> topographic_correction
          -> mosaicking -> temporal_composition -> feature_extraction
```

Examples for full-size inputs with `configs/project.yml`:

```bash
# Process a small scene subset
python pipelines/run_workflow.py --config configs/project.yml --limit 2

# Process one scene where scene-level stages support it
python pipelines/run_workflow.py --config configs/project.yml \
  --scene-id 20260629_101056_36_255c

# Run an inclusive stage range
python pipelines/run_workflow.py --config configs/project.yml \
  --from-step topographic_correction --to-step temporal_composition

# Print selected scenes, commands, and paths without processing
python pipelines/run_workflow.py --config configs/project.yml --limit 2 --dry-run

# Rebuild requested raster outputs
python pipelines/run_workflow.py --config configs/project.yml --overwrite
```

`--from-step` assumes that required earlier-stage catalogues already exist.
`--limit` is applied during catalogue construction and scene-level stages;
later aggregate stages use products created from that selection.

See `docs/unified_workflow.md` for runner options and `docs/README.md` for the
method documentation index.

## Smoke Test

The small Nuoro-Oliena test dataset contains four scene crops from three dates.
Two 2026-06-28 crops overlap, so the test exercises same-date mosaicking,
temporal composition, observation counts, and feature extraction.

Run the workflow on the smoke inputs:

```bash
python pipelines/run_workflow.py --config configs/smoke_test.yml
```

Run the acceptance test in a temporary output directory:

```bash
python tests/run_workflow_smoke.py
```

Run the fast unit and integration tests:

```bash
python -m unittest discover -s tests -p 'test_*.py'
```

See `tests/README.md` for test coverage and `tests/data/smoke/README.md` for
the crop design and licence note.

## Full-Tile Data

The original PlanetScope tile inputs used for large-area runs and the formal
4096 x 4096-pixel pilot are available in a
[restricted Google Drive folder](https://drive.google.com/drive/folders/1FKb8VMq1gzbJUZV2RR3gcKbncR2m20uK?usp=share_link).
Access must be granted by the data owner, and use remains subject to the Planet
licence.

After downloading, place the Planet order directories under
`data/raw/planet/orders/` without changing the `manifest.json`, `catalog.json`,
or `PSScene/` structure inside each order. `configs/project.yml` expects this
location. Its configured DEM path must also exist before running the complete
workflow:

```bash
python pipelines/run_workflow.py --config configs/project.yml
```

Without `--config`, the runner uses `configs/project.yml` and
`configs/preprocessing.yml` without a land mask. Outputs go to `data/outputs/default/`. For a separate output
directory, follow the [regional run example](docs/unified_workflow.md#regional-runs).

The workflow targets Sardinia (EPSG:32632). Terrain preparation uses a
30 m grid. During topographic correction, masked scenes in other CRSs
are reprojected on read to EPSG:32632 at 3 m resolution.

The nine-scene run reads four SR orders from `data/raw/planet/selected_sr_orders/`
and writes to `data/outputs/nine_scenes/`. To run it independently, copy `configs/nine_scenes_land.yml`,
set `paths.raw_planet_orders` to the directory containing the selected orders
and choose a new `paths.output_root`. Check the selected scenes and paths
with `--dry-run` before processing.

See `docs/feature_extraction_workflow.md` for the command that reproduces the
documented 4096 x 4096-pixel Nuoro-Oliena feature window. The repository smoke
inputs are a separate, much smaller dataset for end-to-end software testing.

## Project Layout

See the [data directory guide](data/README.md) for each run’s input and output paths, catalogue files and local QA checks.

```text
fuel_mapping/          reusable utility code
pipelines/             unified runner and stage entry points
scripts/               catalogue, terrain, QA, and smoke-data helpers
configs/               project and processing configuration
docs/                  workflow and parameter documentation
references/            source guide and BibTeX bibliography
data/demo/             included Oliena crops and buffered DSM
data/raw/              shared boundary and locally supplied full-size data
data/outputs/          generated results by run (default, demo, nine_scenes, pilot)
data/qa/               optional local diagnostics
tests/data/smoke/      small derived end-to-end test inputs
```

The feature-stage default is `min_observations: 2`, matching the current
full-extent and pilot test runs. Two is a configurable test value used to
exercise exclusion of single-date pixels, not a universal or optimized
threshold. Change it in `configs/preprocessing.yml` for the unified runner,
or pass `--min-observations 1` (or `3`) to the feature-extraction script.
Use a separate output location or `--overwrite` when changing parameters.

The final logical feature stack contains eight corrected reflectance bands,
NDVI, NDRE, three NIR GLCM features, and one NIR SCGD feature. Its common mask
retains pixels where all 14 predictors are available.

Full-size raster inputs, local run directories and generated demo and smoke
outputs are excluded from new submissions. The distributed sample data
retain their source attribution and licence terms.

## Output Recovery and Portable Delivery

Temporal and feature stages now verify complete output sets and saved input/
parameter records before reuse. Missing, changed, or legacy output sets stop
with instructions to use `--overwrite` or a new output location. Feature VRTs use relative links;
include their source rasters and preserve the directory layout when sharing.
See `docs/output_recovery_and_portability.md` for details and limitations.
