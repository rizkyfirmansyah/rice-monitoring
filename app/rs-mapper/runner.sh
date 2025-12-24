#!/bin/bash

set -ex

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Load .env if present (for local runs)
if [[ -f "${SCRIPT_DIR}/.env" ]]; then
  # shellcheck disable=SC1091
  source "${SCRIPT_DIR}/load_dotenv.sh" "${SCRIPT_DIR}/.env"
fi

# -----------------------------------------------------------------------------
# OpenCL handling (mac/CPU-safe default)
# -----------------------------------------------------------------------------
ENABLE_GPU_NORMALIZED="$(echo "${ENABLE_GPU:-0}" | tr '[:lower:]' '[:upper:]')"
if [[ "$ENABLE_GPU_NORMALIZED" != "1" && "$ENABLE_GPU_NORMALIZED" != "YES" && "$ENABLE_GPU_NORMALIZED" != "TRUE" ]]; then
  export CPL_OPENCL=NO
  export OPENCV_OPENCL_RUNTIME=disabled
  export OPENCV_OPENCL_DEVICE=disabled
  export OPENCL_DEVICE=OFF
  export OPENCL_DRIVER=OFF
fi

# If GEOSTACK_SRC is set, make it available via PYTHONPATH as well.
if [[ -n "${GEOSTACK_SRC:-}" ]]; then
  export PYTHONPATH="${GEOSTACK_SRC}:${PYTHONPATH:-}"
fi

# Prefer explicit PYTHON, otherwise fallback to python3.
PYTHON="${PYTHON:-python3}"
SCRIPT_PATH=/app/mosaic_optical

frequency=$1
if [[ -z $frequency ]];then
    frequency=30
fi

year=$2
if [[ -z $year ]];then
    year=2024
fi

overlap=$3
if [[ -z $overlap ]];then
    overlap=0
fi

index=$4
if [[ -z $index ]];then
    index=NDVI
fi

if [[ $overlap -eq 1 ]];then
    if [[ ! -f $SCRIPT_PATH/merged_L30_S30/overlap/${frequency}day/valid_values_${index}_${year}.tif ]];then
        half_length=$(($frequency / 2))
        for doy in $(seq $half_length $half_length 365)
        do
            if [[ $doy -ge 365 ]];then
                continue
            else
                $PYTHON merger.py --doy $doy \
                    --year $year --outdir mosaic_optical/merged_L30_S30 \
                    --frequency $half_length --overlap --index $index
            fi
        done

        $PYTHON count_valid.py --year $year --frequency $frequency --overlap
    fi
else
    if [[ ! -f $SCRIPT_PATH/merged_L30_S30/${frequency}day/valid_values_${index}_${year}.tif ]];then
        for doy in $(seq 0 $frequency 365)
        do
            if [[ $doy -ge 365 ]];then
                continue
            else
                $PYTHON merger.py --doy $doy \
                    --year $year --outdir mosaic_optical/merged_L30_S30 \
                    --frequency $frequency --index $index
            fi
        done

        $PYTHON count_valid.py --year $year --frequency $frequency --index $index
    fi
fi

if [[ $overlap -eq 1 ]];then
    bash $SCRIPT_PATH/merged_L30_S30/create_cog.sh \
        $SCRIPT_PATH/merged_L30_S30/overlap \
        $frequency $year $index
else
    bash $SCRIPT_PATH/merged_L30_S30/create_cog.sh \
        $SCRIPT_PATH/merged_L30_S30 \
        $frequency $year $index
fi