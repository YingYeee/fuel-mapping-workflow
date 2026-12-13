# Feature Extraction Workflow

This stage extracts spectral and NIR texture predictors from the eight-band
PlanetScope temporal composite.

## Inputs and Outputs

Inputs:

```text
data/outputs/default/catalogues/temporal_composite_catalogue.csv
data/outputs/default/intermediate/planet/04_temporal_composite/
    <date_range>_median_temporal_composite.tif
    <date_range>_observation_count.tif
```

Outputs:

```text
data/outputs/default/processed/planet/features/
    derived_features.tif
    feature_stack.vrt
data/outputs/default/catalogues/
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

NIR texture input is quantized once for the selected extent. Valid NIR pixels
are clipped to the 2nd-98th percentile range by default, then linearly mapped to
16 gray levels. The limits are reused for all tiles and written to
`feature_quantization_parameters.json`.

Fixed reflectance limits can be supplied with:

```bash
--nir-lower <reflectance> --nir-upper <reflectance>
```
`--min-observations N` requires every source band to have at least N valid
daily observations. The default is 2, matching the current full-extent and
pilot test runs. This configurable test value exercises the exclusion of
single-date pixels; it is not a universal requirement or an experimentally
optimized threshold. Use 1 to retain single-date pixels or 3 to require all
three dates in this dataset. The threshold is applied during feature extraction,
not temporal compositing. Texture pixels are written only when the full GLCM
or SCGD window satisfies the rule. When changing the value, use a separate
output directory or `--overwrite`; existing files are otherwise reused.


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
  --output-dir data/outputs/default/processed/planet/feature_test \
  --output-catalogue data/outputs/default/catalogues/feature_test_catalogue.csv \
  --processing-summary data/outputs/default/catalogues/feature_test_processing_summary.csv \
  --quantization-parameters data/outputs/default/catalogues/feature_test_quantization.json \
  --skip-overviews \
  --overwrite
```

Formal 4096 x 4096-pixel Nuoro-Oliena pilot:

```bash
python pipelines/feature_extraction/run_feature_extraction.py \
  --input-composite data/outputs/pilot/intermediate/planet/04_temporal_composite/2026-06-26_2026-06-29_median_temporal_composite.tif \
  --observation-count data/outputs/pilot/intermediate/planet/04_temporal_composite/2026-06-26_2026-06-29_observation_count.tif \
  --processing-window 4029 4193 4096 4096 \
  --output-dir data/outputs/pilot/processed/planet/features/nuoro_oliena_4096 \
  --output-catalogue data/outputs/pilot/catalogues/nuoro_oliena_4096_feature_catalogue.csv \
  --processing-summary data/outputs/pilot/catalogues/nuoro_oliena_4096_processing_summary.csv \
  --quantization-parameters data/outputs/pilot/catalogues/nuoro_oliena_4096_quantization.json \
  --tile-size 1024 \
  --min-observations 2 \
  --gray-levels 16 \
  --glcm-window 11 \
  --scgd-window 5 \
  --nir-lower 0.2323 \
  --nir-upper 0.3800
```

The full-tile source data are linked from the project `README.md`. Run the
preprocessing stages first because this command requires the temporal composite
and observation-count rasters. The offsets apply to the documented composite
grid and should not be reused for a raster with different dimensions or
alignment.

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
derived bands. The VRT uses relative source paths. Move it together with its
source composite and derived raster, preserving their relative directory layout;
the VRT alone does not contain the source pixels.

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

## Complete Output Sets and Portability

Reuse requires the derived GeoTIFF, feature VRT, quantization JSON, feature
catalogue, and `feature_complete.json`. The completion record must match the
requested inputs, parameters and current output file statistics. Incomplete,
changed, or legacy results require `--overwrite` or a new output directory.
New products are staged before replacement; the completion record is written
last. Details are in `docs/output_recovery_and_portability.md`.

Feature VRTs use relative source links. Move the composite and derived rasters
with the VRT while preserving their relative directory layout; the VRT alone
is not a self-contained dataset. Existing absolute VRTs can be converted with:

```bash
python scripts/make_feature_vrt_portable.py data/outputs/default/processed/planet/features/feature_stack.vrt
```

## Land-only quantization and features

Use `--land-mask <polygon.gpkg> --land-mask-layer sardinia_region` to exclude
non-land before global NIR percentiles and before every index/texture tile.
`--land-mask-buffer-m` is an optional non-negative inward distance in metres;
`--land-mask-simplify-m` simplifies with topology preservation and intersects
with original land before erosion, so simplification cannot add offshore area.
Both default to zero. Source CRS is required; polygons are projected onto the
north-up metric composite grid and rasterized with pixel-centre semantics.

The same mask applies with manual NIR bounds. Full-valid texture windows and
halo handling are unchanged; the VRT common mask excludes non-land. Input
reflectance/count rasters remain untouched. The processing window limits output
and quantization statistics, but permits land halo outside that window.
Source hash, layer, geometry policy, grid and area are saved in quantization
JSON and raster metadata; source/policy changes invalidate feature reuse.
See `nine_scene_land_mask_manual.md` for coastal diagnostics and staged commands.
