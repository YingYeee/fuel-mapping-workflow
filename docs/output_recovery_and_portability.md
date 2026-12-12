# Output Recovery and Portability

## Scope

Complete-set checking and staged writes apply to temporal composition and
feature extraction. Earlier scene-level and mosaicking stages retain their
existing reuse behavior; this change is not a whole-pipeline cache system.

## Reuse

A completion JSON records input paths, file sizes and modification times,
requested processing parameters, and output file statistics. Reuse also checks
nonempty files, JSON/CSV readability, raster metadata and small raster samples.
This is a lightweight identity/readability check, not a checksum of every pixel.

Missing, empty, changed, or legacy outputs without a completion record raise
an error explaining that `--overwrite` or a new output directory is required.
Changing a parameter does not silently reuse the previous result.

All computation and overviews are completed in a temporary directory first.
If computation fails, previous published products are preserved. Publication
replaces files individually, with the completion record invalidated first and
written last. A failure during publication can leave mixed files, but they
will not pass reuse validation. Rerun with `--overwrite` to rebuild that stage.
This is not an atomic transaction across multiple files, and concurrent writers
to the same destination are not supported. Keep staging and destination paths
on the same filesystem for atomic file replacement.

## Existing Course-Project Outputs

Previously generated TIFFs and historical statistics have not been recomputed.
They remain available for report preparation. Because old runs did not save
completion records, a new processing run targeting those destinations requires
explicit rebuilding. Do not manufacture completion records for old outputs
whose provenance cannot be established.

## Portable Feature VRTs

New feature VRTs reference the composite and derived features by relative paths.
The eight existing feature VRTs under `data/processed` were converted without
changing any raster pixels. Move the required rasters together, keeping the
relative layout. JSON and CSV provenance files may still contain original paths;
portable VRT reading does not imply a relocated cache can be reused without
rebuilding. Input timestamps or paths changed by copying also invalidate reuse.

Use `scripts/make_feature_vrt_portable.py` to convert another existing feature
VRT. The script validates source readability and stages the updated XML before
replacement. It invalidates any existing completion record for that feature set.

## Configuration

`feature_extraction` contains executable options; `fixed_settings` documents
fixed method constants. The runner rejects edits to fixed values and unknown
options. Changing a fixed algorithm requires a code change, not a YAML edit.
