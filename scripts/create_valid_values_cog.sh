#!/usr/bin/env bash
#
# Convert valid_values_<INDEX>_<YEAR>.tif → valid_values_<INDEX>_<YEAR>_COG.tif
# Ported from wri-rs-mapper-main/create_cog.sh (same gdal_translate options).
#
# Prerequisites: merged_* rasters + count_valid (rice-monitoring rs_mapper_lib or reference runner)
# must have produced:  <DATA_DIR>/<frequency>day/valid_values_<INDEX>_<YEAR>.tif
#
# Usage:
#   ./scripts/create_valid_values_cog.sh [DATA_DIR] [frequency] [year] [index] [overlap]
# Examples:
#   ./scripts/create_valid_values_cog.sh /app/data/mosaic_imageries 30 2025 NDVI false
#   ./scripts/create_valid_values_cog.sh /app/data/mosaic_imageries 30 2025 NDVI true
#
# Defaults match rice-monitoring data layout under BALI_BASE_DIR.
#
set -euo pipefail

DATA_DIR="${1:-${BALI_BASE_DIR:-/app/data}/mosaic_imageries}"
FREQUENCY="${2:-30}"
YEAR="${3:-2025}"
INDEX="${4:-NDVI}"
OVERLAP="${5:-${VALID_VALUES_OVERLAP:-false}}"

if [[ "${OVERLAP}" == "1" || "${OVERLAP}" == "true" || "${OVERLAP}" == "TRUE" ]]; then
  DAY_DIR="${DATA_DIR}/overlap/$((FREQUENCY * 2))day"
  LEGACY_DAY_DIR="${DATA_DIR}/overlap_$((FREQUENCY * 2))day"
else
  DAY_DIR="${DATA_DIR}/${FREQUENCY}day"
  LEGACY_DAY_DIR="${DAY_DIR}"
fi

INP="${DAY_DIR}/valid_values_${INDEX}_${YEAR}.tif"
OUT="${DAY_DIR}/valid_values_${INDEX}_${YEAR}_COG.tif"
if [[ ! -f "${INP}" && "${LEGACY_DAY_DIR}" != "${DAY_DIR}" ]]; then
  INP="${LEGACY_DAY_DIR}/valid_values_${INDEX}_${YEAR}.tif"
fi

if [[ ! -f "${INP}" ]]; then
  echo "ERROR: Input stack not found: ${INP}" >&2
  echo "Run merge + count_valid first (orchestrator Step 2 / in-repo services), or build valid_values_* elsewhere." >&2
  exit 1
fi

if [[ -f "${OUT}" ]]; then
  echo "COG already exists: ${OUT}"
  exit 0
fi

gdal_translate -of COG -co COMPRESS=DEFLATE \
  -co BLOCKSIZE=256 -co NUM_THREADS=4 \
  "${INP}" "${OUT}"

echo "Wrote ${OUT}"
