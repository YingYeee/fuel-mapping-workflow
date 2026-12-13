# Documentation Guide

Start with the unified runner and use the stage notes for method details.

| Document | Purpose |
| --- | --- |
| `unified_workflow.md` | Main command, configuration, CLI options, logging, and smoke test. |
| `preprocessing_workflow.md` | End-to-end stage sequence from Planet orders to feature stack. |
| `catalogue_schema.md` | Catalogue, summary, and parameter-record fields. |
| `radiometric_masking_workflow.md` | UDM2 masking and scaled-reflectance convention. |
| `topographic_correction_workflow.md` | DEM preparation and mixed-scale SCS+C correction. |
| `topographic_correction_thresholds.md` | Local illumination threshold and correction-factor cap. |
| `same_date_mosaicking_workflow.md` | Date grouping, GDAL VRT mosaicking, and overlap priority. |
| `temporal_composition_workflow.md` | Median composite and observation-count raster. |
| `feature_extraction_workflow.md` | NDVI, NDRE, GLCM, SCGD, tiling, outputs, and verification. |
| `feature_extraction_parameters.md` | Current feature defaults and runtime-adjustable options. |
| `texture_parameter_sensitivity_justification.md` | Evidence for 16 gray levels, GLCM 11 x 11, and SCGD 5 x 5. |

Run the included [Oliena demo](../data/demo/README.md):

```bash
python pipelines/run_workflow.py --config configs/demo.yml
```

Test documentation is in `tests/README.md`. Scientific and software sources
are indexed in `references/README.md`.

