#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIRECTORY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIRECTORY="$(cd "${SCRIPT_DIRECTORY}/.." && pwd)"
cd "${PROJECT_DIRECTORY}"

INPUT_COMPOSITE="data/outputs/pilot/intermediate/planet/04_temporal_composite/2026-06-26_2026-06-29_median_temporal_composite.tif"
OBSERVATION_COUNT="data/outputs/pilot/intermediate/planet/04_temporal_composite/2026-06-26_2026-06-29_observation_count.tif"
EXPERIMENT_ROOT="data/outputs/pilot/processed/planet/feature_experiments/nuoro_oliena"
ANALYSIS_ROOT="${EXPERIMENT_ROOT}/sensitivity_analysis"

# Fixed for every run so that only the requested sensitivity parameter changes.
PROCESSING_WINDOW=(4029 4193 4096 4096)
MIN_OBSERVATIONS=2
TILE_SIZE=1024
NIR_LOWER=0.2323
NIR_UPPER=0.3800

BASELINE_DIR="${EXPERIMENT_ROOT}/w11_g16"
GLCM_07_DIR="${EXPERIMENT_ROOT}/w07_g16"
GLCM_15_DIR="${EXPERIMENT_ROOT}/w15_g16"
SCGD_03_DIR="${EXPERIMENT_ROOT}/glcm11_scgd03_g16"
SCGD_07_DIR="${EXPERIMENT_ROOT}/glcm11_scgd07_g16"
GRAY_08_DIR="${EXPERIMENT_ROOT}/glcm11_scgd05_g08"
GRAY_32_DIR="${EXPERIMENT_ROOT}/glcm11_scgd05_g32"

run_variant() {
  local output_dir="$1"
  local gray_levels="$2"
  local glcm_window="$3"
  local scgd_window="$4"

  if [[ -f "${output_dir}/derived_features.tif" ]]; then
    echo "Reusing existing feature output: ${output_dir}"
    return
  fi

  mkdir -p "${output_dir}"
  python pipelines/feature_extraction/run_feature_extraction.py \
    --input-composite "${INPUT_COMPOSITE}" \
    --observation-count "${OBSERVATION_COUNT}" \
    --processing-window "${PROCESSING_WINDOW[@]}" \
    --output-dir "${output_dir}" \
    --output-catalogue "${output_dir}/feature_catalogue.csv" \
    --processing-summary "${output_dir}/feature_processing_summary.csv" \
    --quantization-parameters "${output_dir}/quantization_parameters.json" \
    --tile-size "${TILE_SIZE}" \
    --min-observations "${MIN_OBSERVATIONS}" \
    --gray-levels "${gray_levels}" \
    --glcm-window "${glcm_window}" \
    --scgd-window "${scgd_window}" \
    --nir-lower "${NIR_LOWER}" \
    --nir-upper "${NIR_UPPER}" \
    --skip-overviews
}

analyze_glcm_window() {
  for required_dir in "${GLCM_07_DIR}" "${BASELINE_DIR}" "${GLCM_15_DIR}"; do
    if [[ ! -f "${required_dir}/derived_features.tif" ]]; then
      echo "Missing existing GLCM experiment: ${required_dir}/derived_features.tif" >&2
      exit 1
    fi
  done
  python scripts/analyze_feature_sensitivity.py \
    --run "glcm07=${GLCM_07_DIR}" \
    --run "baseline_glcm11=${BASELINE_DIR}" \
    --run "glcm15=${GLCM_15_DIR}" \
    --output-dir "${ANALYSIS_ROOT}/01_glcm_window"
}

run_and_analyze_scgd_window() {
  run_variant "${SCGD_03_DIR}" 16 11 3
  run_variant "${SCGD_07_DIR}" 16 11 7
  python scripts/analyze_feature_sensitivity.py \
    --run "scgd03=${SCGD_03_DIR}" \
    --run "baseline_scgd05=${BASELINE_DIR}" \
    --run "scgd07=${SCGD_07_DIR}" \
    --output-dir "${ANALYSIS_ROOT}/02_scgd_window"
}

run_and_analyze_gray_levels() {
  run_variant "${GRAY_08_DIR}" 8 11 5
  run_variant "${GRAY_32_DIR}" 32 11 5
  python scripts/analyze_feature_sensitivity.py \
    --run "gray08=${GRAY_08_DIR}" \
    --run "baseline_gray16=${BASELINE_DIR}" \
    --run "gray32=${GRAY_32_DIR}" \
    --output-dir "${ANALYSIS_ROOT}/03_gray_levels"
}

print_usage() {
  cat <<'EOF'
Usage:
  bash scripts/run_feature_sensitivity_experiments.sh glcm
  bash scripts/run_feature_sensitivity_experiments.sh scgd
  bash scripts/run_feature_sensitivity_experiments.sh gray

Recommended order:
  1. glcm  - analyze the three existing GLCM-window runs; no feature raster is created.
  2. scgd  - create SCGD 3 and 7 variants with GLCM 11 and gray levels 16, then analyze.
  3. gray  - create gray-level 8 and 32 variants with GLCM 11 and SCGD 5, then analyze.

The script never deletes or overwrites an existing derived_features.tif.
EOF
}

case "${1:-}" in
  glcm)
    analyze_glcm_window
    ;;
  scgd)
    run_and_analyze_scgd_window
    ;;
  gray)
    run_and_analyze_gray_levels
    ;;
  *)
    print_usage
    exit 2
    ;;
esac
