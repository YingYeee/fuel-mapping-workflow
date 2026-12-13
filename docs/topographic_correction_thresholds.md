# Topographic Correction Thresholds

This note records the local safeguards used by
`pipelines/preprocess/run_topographic_correction.py`.

## Parameters

```python
SLOPE_THRESHOLD_DEGREES = 10.0
MIN_COS_I = np.cos(np.deg2rad(80.0))  # about 0.1736
MAX_CORRECTION_FACTOR = 3.0
```

Correction is applied only where:

```text
slope > 10 degrees
cos_i >= cos(80 degrees)
```

Pixels outside that mask keep the radiometrically masked reflectance value.
They are not converted to nodata.

## Local Illumination Threshold

The local illumination term is:

```text
cos_i = cos(sun_zenith) * cos(slope)
      + sin(sun_zenith) * sin(slope) * cos(sun_azimuth - aspect)
```

`cos_i = cos(i)`, where `i` is the terrain incidence angle:

```text
i = 80 degrees -> cos_i = 0.1736
i = 90 degrees -> cos_i = 0
```

The 80-degree threshold follows the same practical interpretation used in FORCE
quality-assurance documentation: incidence angles above 80 degrees are poor
illumination conditions for topographic correction, and angles above
90 degrees represent shadow. In this workflow, low-illumination pixels remain
valid observations for later mosaicking and median composition, but they are
not topographically corrected.

## Correction-Factor Cap

SCS+C estimates one empirical C factor per band:

```text
C = intercept / slope
```

from:

```text
observed_reflectance = intercept + slope * cos_i
```

The correction formula is:

```text
corrected = observed * (cos(slope) * cos(sun_zenith) + C) / (cos_i + C)
```

In steep shaded terrain, small band-specific C values can make the denominator
small and amplify one band more than the others. The implementation clips the
factor:

```text
correction_factor = min(correction_factor, 3.0)
```

This cap is a project safeguard, not part of the original SCS+C formula.

## Local Anomaly Check

The cap and illumination threshold were selected after inspecting a red/magenta
artefact in scene `20260626_104438_70_253a`. The diagnostic script can be run
when the original full-scene outputs are available:

```bash
python scripts/check_topographic_anomaly.py
```

It examines a 180 x 180 m box centred at E 540190, N 4457446 and writes:

```text
data/outputs/default/catalogues/topographic_anomaly_check.csv
```

One inspected pixel had:

```text
slope_3m = 66.55 degrees
cos_i_3m = 0.0785
numerator_base_3m = 0.3758
```

The red-band C factor fell back to `0.0`, which would give:

```text
0.3758 / 0.0785 = 4.789
```

With the final rule, this pixel is not corrected because `0.0785 < 0.1736`.
For pixels that pass the illumination threshold, the factor cap limits similar
band-specific amplification.

## Downstream Interpretation

Residual low-illumination artefacts can remain. Later stages currently use:

```text
same-date mosaicking: metadata priority by clear_percent and cloud_cover
temporal composition: median of valid nonzero observations
feature extraction: minimum-observation threshold and strict texture-window validity
```

The workflow does not assign an illumination-quality weight during mosaicking
or temporal composition. That would require a separate validated quality layer.

## References

- FORCE Quality Assurance Information:
  https://force-eo.readthedocs.io/en/latest/howto/qai.html
- Soenen, S. A., Peddle, D. R., and Coburn, C. A. (2005). SCS+C: A modified
  Sun-canopy-sensor topographic correction in forested terrain.
  https://doi.org/10.1109/TGRS.2005.852480
- Yin, H., Tan, B., Frantz, D., and Radeloff, V. C. (2022). Integrated
  topographic corrections improve forest mapping using Landsat imagery.
  https://doi.org/10.1016/j.jag.2022.102716

