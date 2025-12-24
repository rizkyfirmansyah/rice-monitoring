#!/bin/bash

# Get script directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

# Set default BASE_ENV_FILE (can be overridden via environment variable)
BASE_ENV_FILE=${BASE_ENV_FILE:-"$PROJECT_ROOT/.env"}

# Load environment variables from .env file (best effort)
if [[ -f "$SCRIPT_DIR/load_dotenv.sh" ]]; then
    # shellcheck disable=SC1091
    source "$SCRIPT_DIR/load_dotenv.sh" "$BASE_ENV_FILE"
else
    if [[ -f "$BASE_ENV_FILE" ]]; then
        set -a
        # shellcheck disable=SC1090
        source "$BASE_ENV_FILE"
        set +a
    fi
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

# Get data year from argument or use default
dataYear=$1
if [[ -z $dataYear ]];then
    dataYear=${DATA_YEAR:-2024}
fi

# Get DATA_DIR from environment variable with default
DATA_DIR=${DATA_DIR:-${BALI_BASE_DIR:-"$PROJECT_ROOT/data"}}

for NIR in $(find $DATA_DIR/S30/$dataYear -type f -name '*B08.tif')
do
    RED=$(echo $NIR | sed 's/B08/B04/g')
    NDVI=$(echo $NIR | sed 's/B08/NDVI/g')
    if [[ ! -f $NDVI ]];then
        gdal_calc --co="COMPRESS=LZW" -A $NIR -B $RED \
            --outfile=$NDVI --calc="(A-B)/(A+B)"
    fi
done


for NIR in $(find $DATA_DIR/L30/$dataYear -type f -name '*B05.tif')
do
    RED=$(echo $NIR | sed 's/B05/B04/g')
    NDVI=$(echo $NIR | sed 's/B05/NDVI/g')
    if [[ ! -f $NDVI ]];then
        gdal_calc --co="COMPRESS=LZW"  -A $NIR -B $RED \
            --outfile=$NDVI --calc="(A-B)/(A+B)"
    fi
done