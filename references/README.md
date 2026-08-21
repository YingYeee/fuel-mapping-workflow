# References and Source Guide

The bibliography is stored in:

```text
references/references.bib
```

The sources support workflow design and report citations. They do not imply
that every implementation choice came directly from a publication.

## PlanetScope Products

| Source | Use |
| --- | --- |
| [PlanetScope Imagery Product Specifications](https://assets.planet.com/docs/Planet_PSScene_Imagery_Product_Spec_letter_screen.pdf) | SuperDove band order, PSScene surface-reflectance products, pixel scale, metadata, and UDM2 interpretation. |

The radiometric stage preserves the delivered UInt16 surface-reflectance scale
and applies the UDM2 mask documented in
`docs/radiometric_masking_workflow.md`.

## DEM and Topographic Correction

| Source | Use |
| --- | --- |
| [Soenen, Peddle, and Coburn (2005)](https://doi.org/10.1109/TGRS.2005.852480) | SCS+C correction formula. |
| [Yin et al. (2022)](https://doi.org/10.1016/j.jag.2022.102716) | Context for integrated topographic correction in forest mapping. |
| [FORCE Quality Assurance Information](https://force-eo.readthedocs.io/en/latest/howto/qai.html) | Incidence-angle interpretation for low illumination and shadow. |
| [Copernicus DEM GLO-30](https://doi.org/10.5270/ESA-c5d3d65) | Terrain model used to derive slope and aspect. |

The slope threshold, low-illumination handling, and correction-factor cap are
project safeguards documented in `docs/topographic_correction_thresholds.md`.

## Texture Features

| Source | Use |
| --- | --- |
| [Haralick, Shanmugam, and Dinstein (1973)](https://doi.org/10.1109/TSMC.1973.4309314) | GLCM texture descriptors. |
| [Wei et al. (2024)](https://doi.org/10.1016/j.jag.2024.103896) | SCGD definition and four snake paths. |

The selected 16 gray levels, 11 x 11 GLCM window, and 5 x 5 SCGD window come
from this project's sensitivity experiments, documented in
`docs/texture_parameter_sensitivity_justification.md`.

## Fuel-Mapping Context

| Source | Relevance |
| --- | --- |
| [Arroyo et al. (2006)](https://doi.org/10.1029/2005JG000120) | High-resolution image-based fuel-type mapping in a Mediterranean setting. |
| [Roesch et al. (2022)](https://doi.org/10.3390/rs14133190) | PlanetScope resolution and texture for vegetation mapping. |
| [Carbone, Spiller, and Laneve (2023)](https://doi.org/10.3390/fire6100395) | Sardinia fuel-type mapping case study. |
| [Chrysafis et al. (2023)](https://doi.org/10.3390/rs15041015) | Regional fuel mapping using optical, radar, and DEM predictors. |
| [Sismanis et al. (2024)](https://doi.org/10.3390/fire7110407) | Spectral-spatial Mediterranean fuel-mapping methodology. |
| [Salis et al. (2015)](https://doi.org/10.1007/s10661-014-4175-x) | Sardinia wildfire-exposure seasonality and study-area context. |

These studies motivate the downstream application. They do not provide
validation labels for this project, so the workflow does not claim
fuel-classification accuracy.

## Software

| Software | Role |
| --- | --- |
| [GDAL](https://gdal.org/) | Terrain derivation, VRT construction, mosaicking, reprojection, and overviews. |
| [Rasterio](https://rasterio.readthedocs.io/) | Raster metadata, windows, block I/O, and GeoTIFF writing. |
| [Numba](https://numba.readthedocs.io/) | Raster-scale GLCM and SCGD kernels. |

Package dependencies are listed in `environment.yml`.

## File Policy

The submitted repository should contain this guide and `references.bib`, not
copies of journal articles or large product manuals. Locally downloaded PDFs
can remain outside the repository for personal study. Planet image data and
derived crops remain subject to the applicable Planet educational licence.

