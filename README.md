# Fuel Mapping Workflow

For the nine-scene land-masked run, use `configs/nine_scenes_land.yml` and
the staged Chinese instructions in `docs/nine_scene_land_mask_manual.md`.
The default project configuration retains the previous unmasked behavior.

This course project implements a PlanetScope preprocessing and feature
extraction workflow for later fuel-category mapping. It produces predictor
rasters and catalogues; it does not train a classifier or deliver a final
Sardinia fuel map.

## Run the Workflow

Create the environment and run from the repository root:

```bash
conda env create -f environment.yml
conda activate fuel_mapping_env
python pipelines/run_workflow.py --config configs/project.yml
```

The runner calls the stage scripts in this order:

```text
catalogue -> validation -> radiometric_masking -> topographic_correction
          -> mosaicking -> temporal_composition -> feature_extraction
```

Useful options:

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

For a new full-data run in a separate destination, use the supplied
`configs/report_reproduction.yml`. It writes under `data/runs/report_reproduction`
and uses the formal processing settings. Run with `--dry-run` first to inspect
its paths. Unlike `project.yml`, it contains no individual output overrides.

See `docs/feature_extraction_workflow.md` for the command that reproduces the
documented 4096 x 4096-pixel Nuoro-Oliena feature window. The repository smoke
inputs are a separate, much smaller dataset for end-to-end software testing.

## Project Layout

```text
fuel_mapping/          reusable utility code
pipelines/             unified runner and stage entry points
scripts/               catalogue, terrain, QA, and smoke-data helpers
configs/               project and processing configuration
docs/                  workflow and parameter documentation
references/            source guide and BibTeX bibliography
data/catalogues/       lightweight catalogues and summaries
data/raw/              local full-size inputs, not version controlled
data/intermediate/     local intermediate rasters, not version controlled
data/processed/        local feature outputs, not version controlled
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

Large original PlanetScope scenes, normal intermediate rasters, and generated
smoke outputs are excluded from version control. Include the small derived
smoke inputs in a submitted package only when the Planet licence and course
data-sharing rules permit it.

## Output Recovery and Portable Delivery

Temporal and feature stages now verify complete output sets and saved input/
parameter records before reuse. Missing, changed, or legacy output sets stop
with instructions to use `--overwrite` or a new output location. Existing
course-project TIFFs remain usable for the report; no full-image regeneration
was performed for this update. New and migrated feature VRTs use relative links;
include their source rasters and preserve the directory layout when sharing.
See `docs/output_recovery_and_portability.md` for details and limitations.
