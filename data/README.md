# Data directory guide

For the **Oliena demo**, start with [the included inputs](demo/README.md).
Run the following command from the repository root.

```bash
python pipelines/run_workflow.py --config configs/demo.yml
```

Open `data/outputs/demo/processed/planet/features/feature_stack.vrt` in QGIS.
Keep the surrounding output directories together so the VRT can find its GeoTIFFs.

## Choose the run first

All paths below are relative to the repository root. The project configuration
sets the input paths and the output root. Each run has its own catalogues.

| Run | Inputs | Output root |
| --- | --- | --- |
| [Oliena demo](../configs/demo.yml) | Four crops and a buffered DSM in `data/demo/`, plus the shared land boundary | `data/outputs/demo/` |
| [Default](../configs/project.yml) | Local Planet orders and DSM in `data/raw/` | `data/outputs/default/` |
| [Nine-scene experiment](../configs/nine_scenes_land.yml) | Four selected SR orders, full DSM and shared boundary | `data/outputs/nine_scenes/` |
| [Pilot sensitivity tests](../scripts/run_feature_sensitivity_experiments.sh) | Local four-scene composite and counts | `data/outputs/pilot/` |
| [Small smoke test](../configs/smoke_test.yml) | `tests/data/smoke/` | `tests/output/smoke_workflow/` |
| [Land-masked smoke test](../configs/smoke_land_mask.yml) | Same smoke inputs plus the shared boundary | `tests/output/smoke_land_mask/` |

The shared boundary is `data/raw/vector/boundaries/sardinia_admin_istat_2026.gpkg`.
Generated outputs are ignored by Git. The local nine-scene
run uses four relative links under `data/raw/planet/selected_sr_orders/` to
the original SR orders in `data/raw/planet/orders/`. To use a different input
directory, change `paths.raw_planet_orders` in a copy of the configuration.

## Inside an output root

| Directory | Contents |
| --- | --- |
| `catalogues/` | Input inventory, validation results, product paths, processing logs and parameters |
| `intermediate/dem/` | Projected surface model, slope and aspect |
| `intermediate/planet/` | Masked and corrected images, daily mosaics, temporal composite and observation counts |
| `processed/planet/features/` | Six derived bands in `derived_features.tif` and the 14-band `feature_stack.vrt` |

For example, the demo writes its validation results to
`data/outputs/demo/catalogues/validation_report.csv`. The local pilot keeps a copy of the
four-scene composite and observation count in `data/outputs/pilot/intermediate/planet/04_temporal_composite/`.
Its feature maps and summaries are in `processed/planet/feature_experiments/`
and `catalogues/feature_experiments/` under the same pilot root.

## Which catalogue should I open?

| Question | File |
| --- | --- |
| Which scenes were selected? | `catalogue_scenes.csv` |
| Did the inputs pass validation? | `validation_report.csv` |
| Which stages ran and did they finish? | `workflow_summary.csv` |
| Where are the composite and count rasters? | `temporal_composite_catalogue.csv` |
| Which feature is in each band? | `feature_catalogue.csv` |
| Which NIR limits and texture settings were used? | `feature_quantization_parameters.json` |

The other stage catalogues pass file paths to the next step. Processing
summaries retain the history of runs. See the [catalogue field guide](../docs/catalogue_schema.md)
for individual columns.

## Quality assurance

`data/qa/` holds local checks such as the coastal land-mask comparison and
earlier test logs. These are optional diagnostics. The demo needs no QA
files, previous catalogues or full-size imagery.
