# Texture Parameter Sensitivity

This note summarizes the fixed-window Nuoro-Oliena experiments used to choose
the texture defaults:

```text
gray levels = 16
GLCM window = 11 x 11 pixels
SCGD window = 5 x 5 pixels
```

The tests used one 4096 x 4096-pixel pilot window and did not use fuel-class
labels. The selected values are engineering defaults for this workflow, not
classification optima.

## Design

Each experiment changed one parameter while keeping the input composite,
processing extent, NIR limits, validity rule, and other texture parameters
fixed:

- GLCM window: 7 x 7, 11 x 11, 15 x 15 pixels.
- SCGD window: 3 x 3, 5 x 5, 7 x 7 pixels.
- NIR gray levels: 8, 16, 32.

The analysis used common-stretch quicklooks, distribution statistics, sampled
same-feature Spearman correlations, a local impulse indicator, and within-run
GLCM-SCGD correlations. Absolute GLCM-SCGD Spearman correlation of at least
0.90 was treated as potential redundancy.

## GLCM Window

The 7 x 7 setting kept fine local variation but produced more isolated
high-frequency response:

```text
impulse fraction at 7 x 7:
  contrast 0.01480
  homogeneity 0.00804
  entropy 0.00395

impulse fraction at 11 x 11:
  contrast 0.00279
  homogeneity 0.00019
  entropy 0.000048
```

The 15 x 15 setting added smoothing. Spearman rho between 11 x 11 and 15 x 15
was 0.945 for contrast, 0.947 for homogeneity, and 0.954 for entropy, so the
larger window changed ranking only moderately while expanding support from
33 x 33 m to 45 x 45 m.

The selected 11 x 11 window reduced fragmented response relative to 7 x 7 and
kept more local detail than 15 x 15.

## SCGD Window

SCGD changed strongly with window size:

| SCGD window | Ground support | Median | IQR | Impulse fraction |
| --- | ---: | ---: | ---: | ---: |
| 3 x 3 | 9 x 9 m | 0.880 | 0.671 | 0.10817 |
| 5 x 5 | 15 x 15 m | 1.392 | 0.625 | 0.03552 |
| 7 x 7 | 21 x 21 m | 1.795 | 0.595 | 0.01226 |

The 3 x 3 output had a dense pixel-scale response and differed materially from
the larger windows (`rho = 0.831` against 5 x 5). The 7 x 7 output was smoother
and close to 5 x 5 (`rho = 0.935`), but its correlation with GLCM entropy rose
to 0.928. The 5 x 5 window was retained as the intermediate scale.

## Gray Levels

Increasing gray levels changed feature magnitudes, as expected for
co-occurrence statistics. Median GLCM contrast was:

```text
8 levels  -> 0.185
16 levels -> 0.374
32 levels -> 1.014
```

The 8-level setting lost spatial distinctions relative to 16 levels:

```text
rho against 16 levels:
  contrast 0.880
  homogeneity 0.892
  SCGD 0.801
```

The 16- and 32-level outputs preserved similar rankings:

```text
rho between 16 and 32 levels:
  contrast 0.977
  homogeneity 0.977
  entropy 0.985
  SCGD 0.944
```

Sixteen levels were selected because they avoided the coarse response of
8 levels while keeping a smaller GLCM state space than 32 levels.

## Limits

- The experiments used one pilot area and one early-dry-season composite.
- Parameters were varied one at a time.
- The texture source remained fixed to NIR; the experiments did not compare
  source bands.
- Rank stability, impulse behavior, and redundancy are not fuel-class accuracy
  metrics.
- Later supervised work should compare NIR, Red Edge, and other candidate bands
  through feature-group ablation and spatial cross-validation using suitable
  reference labels.

## Outputs

Analysis outputs are stored under:

```text
data/outputs/pilot/processed/planet/feature_experiments/nuoro_oliena/sensitivity_analysis/
```

The reproducible experiment commands are:

```bash
bash scripts/run_feature_sensitivity_experiments.sh glcm
bash scripts/run_feature_sensitivity_experiments.sh scgd
bash scripts/run_feature_sensitivity_experiments.sh gray
```
