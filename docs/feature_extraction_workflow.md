# Feature Extraction Workflow

This stage extracts spectral and NIR texture predictors from the eight-band
PlanetScope temporal composite.

## Inputs and Outputs

Inputs:

```text
data/catalogues/temporal_composite_catalogue.csv
data/intermediate/planet/04_temporal_composite/
    <date_range>_median_temporal_composite.tif
    <date_range>_observation_count.tif
```

Outputs:

```text
data/processed/planet/features/
    derived_features.tif
    feature_stack.vrt
data/catalogues/
    feature_catalogue.csv
    feature_processing_summary.csv
    feature_quantization_parameters.json
```

The composite must be an 8-band UInt16 SuperDove raster with nodata zero,
scale factor `0.0001`, and the same grid as the observation-count raster. Red,
Red Edge, and NIR are read from band descriptions when available. For an
eight-band raster without descriptions, the script uses the standard order:
Red = band 6, Red Edge = band 7, NIR = band 8.

## Feature Set

The logical stack contains 14 predictors:

```text
8 corrected BOA reflectance bands, referenced through the VRT
NDVI = (NIR - Red) / (NIR + Red)
NDRE = (NIR - RedEdge) / (NIR + RedEdge)
NIR GLCM contrast
NIR GLCM homogeneity
NIR GLCM entropy
NIR SCGD
```

NDRE is included as a red-edge vegetation index, providing complementary information on vegetation condition and chlorophyll-related variability.

GLCM and SCGD are gray-level texture methods and are not specific to NIR. The
current implementation uses NIR as a vegetation-sensitive baseline while
limiting processing time, storage, and redundant predictors. This fixed choice
has not been shown to be optimal for fuel classification.

The texture source band is not runtime-selectable. Future classification work
should parameterize it and compare NIR, Red Edge, and other candidate bands
through feature-group ablation with spatial cross-validation.

## Texture Settings

Default GLCM settings:

```text
window = 11 x 11 pixels
gray levels = 16
distance = 1 pixel
directions = 0, 45, 90, 135 degrees
matrix = symmetric
direction aggregation = arithmetic mean
entropy logarithm = natural
```

Default SCGD settings:

```text
window = 5 x 5 pixels
gray levels = 16
```

SCGD follows the four continuous snake paths described by Wei et al. (2024):

```text
R1: upper-left start, row-wise snake path
C1: upper-left start, column-wise snake path
R2: upper-right start, row-wise snake path
C2: upper-right start, column-wise snake path
```

The implemented formula is:

```text
HF = 0.5 * HV + 0.125 * (HR1 + HC1 + HR2 + HC2)
```

## Quantization and Validity

Before feature writing, the script makes an exact histogram pass over valid NIR
pixels. By default it uses the 2nd and 98th percentiles, clips values to that
range, and linearly quantizes NIR into 16 levels. The same limits are used for
every tile and stored in `feature_quantization_parameters.json`.

Fixed physical reflectance limits can be supplied when runs must be
comparable:

```bash
--nir-lower <reflectance> --nir-upper <reflectance>
```

Observation-count QC is controlled by:

```bash
--min-observations N
```

The default is `1`. The script uses the minimum count across all eight source
bands, so a pixel passes only when every source band has at least `N` valid
temporal observations. Texture values are written only when every pixel in the
GLCM or SCGD window passes this rule. This creates a wider nodata margin around
cloud holes and coverage edges for texture features.

## Tiling

The default tile size is 1024 x 1024 pixels. Each tile is read with a halo equal
to half the largest texture window, and only the tile core is written. Adjacent
tiles should match the result of processing the same extent as one block.

GLCM and SCGD use Numba kernels for raster-scale processing. The pure-Python
fallback is intended only for small tests.

## Commands

Normal execution:

```bash
python pipelines/run_workflow.py --config configs/project.yml
```

Run only the feature stage when earlier catalogues already exist:

```bash
python pipelines/run_workflow.py --config configs/project.yml \
  --from-step feature_extraction --to-step feature_extraction
```

Direct feature command:

```bash
python pipelines/feature_extraction/run_feature_extraction.py
```

Stricter observation-count variant:

```bash
python pipelines/feature_extraction/run_feature_extraction.py \
  --min-observations 2 --overwrite
```

Development window:

```bash
python pipelines/feature_extraction/run_feature_extraction.py \
  --processing-window 2560 512 512 512 \
  --output-dir data/processed/planet/feature_test \
  --output-catalogue data/catalogues/feature_test_catalogue.csv \
  --processing-summary data/catalogues/feature_test_processing_summary.csv \
  --quantization-parameters data/catalogues/feature_test_quantization.json \
  --skip-overviews \
  --overwrite
```

Explicit inputs:

```bash
python pipelines/feature_extraction/run_feature_extraction.py \
  --input-composite path/to/composite.tif \
  --observation-count path/to/observation_count.tif
```

## Output Meaning

`derived_features.tif` contains six Float32 bands:

```text
1 NDVI
2 NDRE
3 GLCM contrast
4 GLCM homogeneity
5 GLCM entropy
6 SCGD
```

Derived-feature nodata is `-9999`.

`feature_stack.vrt` is a 14-band Float32 VRT. Its first eight bands are the
source reflectance bands scaled to physical reflectance, followed by the six
derived bands. The VRT uses absolute source paths; rerun feature extraction if
source or output directories move.

The VRT dataset mask is valid only where all six derived features are valid.
This applies the minimum-observation rule to the source reflectance bands and
excludes the wider margin required by texture windows.

Example downstream read:

```python
with rasterio.open("feature_stack.vrt") as src:
    for _, window in src.block_windows(1):
        features = src.read(window=window)
        valid = src.dataset_mask(window=window) > 0
        X = features[:, valid].T
```

## Verification

The fast test suite covers:

```text
SCGD snake paths and worked example
homogeneous and checkerboard GLCM cases
sliding GLCM against direct matrix calculation
fixed-limit quantization and nodata
normalized-difference calculation
six-band GeoTIFF and common-mask 14-band VRT integration
```

A 512 x 512 real-data test processed the same area as four 256-pixel tiles and
as one full window. Nodata was identical and the maximum numerical difference
was about `2.7e-14`, verifying the halo logic for that test.

The smoke test also runs the full chain from four cropped scenes to the final
14-band stack. These tests verify implementation behavior; they do not measure
fuel-class accuracy.

Parameter evidence is in `docs/feature_extraction_parameters.md` and
`docs/texture_parameter_sensitivity_justification.md`.
