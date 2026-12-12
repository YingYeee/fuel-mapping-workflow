# Feature Extraction Parameters

This document records the feature defaults used by the course-project
workflow. Values are defined in `configs/preprocessing.yml` and passed by the
unified runner to `pipelines/feature_extraction/run_feature_extraction.py`.

## Defaults

| Parameter | Default | Note |
| --- | ---: | --- |
| Output grid | 3 m, EPSG:32632 | Matches the PlanetScope composite. |
| Texture source band | NIR | Fixed in the current implementation; not runtime-selectable. |
| NIR clip range | 2nd-98th percentiles | Calculated over the selected extent and stored in JSON. |
| Gray levels | 16 | Selected from 8/16/32 sensitivity analysis. |
| GLCM window | 11 x 11 pixels | 33 x 33 m support at 3 m resolution. |
| GLCM distance | 1 pixel | Local adjacency. |
| GLCM directions | 0, 45, 90, 135 degrees | Arithmetic mean of four directions. |
| GLCM matrix | symmetric | Used for contrast, homogeneity, and entropy. |
| SCGD window | 5 x 5 pixels | 15 x 15 m support. |
| Texture validity | full window valid | Prevents cloud holes and coverage edges from becoming texture. |
| Minimum observations | 2 | Configurable test value matching current runs; excludes single-date pixels. |
| Tile size | 1024 x 1024 pixels | Memory/I/O setting; halos preserve tile-boundary results. |
| Derived nodata | -9999.0 | Used for the six Float32 derived bands. |

## Sensitivity Evidence

The Nuoro-Oliena experiment used one fixed 4096 x 4096-pixel window and varied
one parameter at a time.

| Experiment | Evidence | Selected value |
| --- | --- | ---: |
| Gray levels: 8, 16, 32 | 16 and 32 levels preserved similar spatial rankings; 8 levels changed contrast, homogeneity, and SCGD more strongly. | 16 |
| GLCM: 7, 11, 15 | 11 x 11 reduced fragmented response relative to 7 x 7; 15 x 15 mainly added smoothing. | 11 x 11 |
| SCGD: 3, 5, 7 | 5 x 5 reduced the high impulse fraction of 3 x 3 without the stronger GLCM-entropy similarity seen at 7 x 7. | 5 x 5 |

The full metrics and limits are in
`docs/texture_parameter_sensitivity_justification.md`.

The texture defaults were selected for stable feature behavior in this workflow. They
are not claimed to maximize fuel-classification accuracy because no fuel labels
were used.

The experiments kept NIR fixed and did not compare texture source bands. NIR is
a lower-cost, vegetation-sensitive baseline rather than a
classification-validated optimum. Future work should compare NIR, Red Edge,
and other candidate bands through feature-group ablation with spatial
cross-validation.

## Runtime-Selectable Values

Some options remain adjustable:

- `--min-observations` accepts positive integers. The current test value is 2,
  so feature extraction excludes pixels with fewer than two valid dates in any
  source band. Values 1 and 3 allow less or more restrictive tests. Two is not a
  universal requirement or a classification-optimized value, and was not varied
  in the texture sensitivity experiments. It does not alter temporal compositing.
  Use a separate output directory or `--overwrite` when changing the threshold.
- `--nir-lower` and `--nir-upper` set fixed physical reflectance limits for
  runs that must share the same quantization range.
- `--tile-size` changes memory and I/O behavior only.
- `--processing-window` limits processing to a pixel window for development or
  QA.

The texture source band cannot be changed through the current command-line or
configuration interfaces.

Each run records its quantization limits and feature settings in
`feature_quantization_parameters.json`, raster metadata, and
`feature_processing_summary.csv`.

## Scope

The current project stops at predictor generation. Full dry-season coverage,
fuel-category labels, classifier training, and independent accuracy assessment
are downstream applications.
