# Tests and End-to-End Verification

The `tests/` directory contains fast unit/integration tests and a separate
smoke acceptance test for the full seven-stage workflow.

## Test Files

| File | What it checks |
| --- | --- |
| `test_feature_extraction.py` | SCGD paths and worked example, GLCM cases, quantization, normalized difference, observation thresholds, six derived bands, and the 14-band VRT mask. |
| `test_feature_sensitivity.py` | Sensitivity-analysis CLI outputs from two synthetic 15 x 15 rasters. |
| `test_workflow_runner.py` | Stage order, inclusive `--from-step`/`--to-step`, invalid reverse ranges, and configuration-derived output paths. |
| `run_workflow_smoke.py` | Full workflow on four small scene crops, including reuse, overwrite, failure logging, catalogues, observation count, and final feature stack. |

The three `test_*.py` files currently contain 14 fast tests. The smoke test is
separate because it invokes raster processing and external GDAL commands.

## Environment

```bash
conda env create -f environment.yml
conda activate fuel_mapping_env
```

Update an existing environment with:

```bash
conda env update -f environment.yml --prune
```

The smoke workflow requires `gdaldem`, `gdalbuildvrt`, and `gdal_translate`.
The smoke configuration allows the pure-Python texture fallback because the
rasters are small; full-size feature extraction should use Numba.

## Fast Tests

```bash
python -m unittest discover -s tests -p 'test_*.py'
```

Expected result:

```text
Ran 14 tests
OK
```

Run one file while debugging:

```bash
python tests/test_feature_extraction.py
python tests/test_feature_sensitivity.py
python tests/test_workflow_runner.py
```

## Smoke Workflow

Run the workflow on the included Nuoro-Oliena crops and keep outputs under
`tests/output/smoke_workflow/`:

```bash
python pipelines/run_workflow.py --config configs/smoke_test.yml
```

Run the complete acceptance test in a temporary output directory:

```bash
python tests/run_workflow_smoke.py
```

The acceptance test checks:

- dry-run lists four selected scenes and writes no outputs;
- all seven stages produce expected products;
- a second run reports `skipped_exists` for reusable raster products;
- an overwrite run regenerates products;
- a missing-DEM case stops topographic correction and records a failed
  workflow-summary row;
- catalogues, three daily mosaics, observation-count values 1/2/3, six derived
  feature bands, and the 14-band VRT are present.

## Smoke Inputs

The 4.2 MiB input package is under `tests/data/smoke/`. It contains four
derived scene crops from three dates and a buffered DEM crop. No download is
performed by the tests.

If the original locally licensed scenes are available, recreate the crops with:

```bash
python scripts/create_smoke_test_data.py --overwrite
```

Recreation is not required for normal testing.

## Scope

The tests check implementation behavior, file handoff, and workflow execution
on representative small data. They do not demonstrate fuel-class accuracy,
full-island runtime, transferability of texture defaults, or complete
scientific validation of topographic correction.
