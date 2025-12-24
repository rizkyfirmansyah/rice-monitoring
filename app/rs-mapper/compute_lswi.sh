#!/bin/bash

set -ou pipefail

# Get script directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

# Set default BASE_ENV_FILE (can be overridden via environment variable)
BASE_ENV_FILE=${BASE_ENV_FILE:-"$PROJECT_ROOT/.env"}

# Load environment variables from .env file
if [[ -f "$SCRIPT_DIR/load_dotenv.sh" ]]; then
    source "$SCRIPT_DIR/load_dotenv.sh" "$BASE_ENV_FILE"
else
    # Fallback: try to load .env directly if load_dotenv.sh not found
    if [[ -f "$BASE_ENV_FILE" ]]; then
        set -a
        source "$BASE_ENV_FILE"
        set +a
    fi
fi

# -----------------------------------------------------------------------------
# OpenCL handling (mac/CPU-safe default)
# Many GDAL / OpenCV stacks attempt to initialize OpenCL and can fail inside
# containers (e.g. "Cannot initialise OpenCL"). We default to disabling OpenCL
# unless explicitly enabled via ENABLE_GPU=1/true/yes.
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
    SWIR=$(echo $NIR | sed 's/B08/B11/g')
    LSWI=$(echo $NIR | sed 's/B08/LSWI/g')
    if [[ ! -f $LSWI ]];then
        gdal_calc --co="COMPRESS=LZW" -A $NIR -B $SWIR \
            --outfile=$LSWI --calc="(A - B)/(A + B)"
    fi
done

for NIR in $(find $DATA_DIR/L30/$dataYear -type f -name '*B05.tif')
do
    SWIR=$(echo $NIR | sed 's/B05/B06/g')
    LSWI=$(echo $NIR | sed 's/B05/LSWI/g')
    if [[ ! -f $LSWI ]];then
        gdal_calc --co="COMPRESS=LZW"  -A $NIR -B $SWIR \
            --outfile=$LSWI --calc="(A-B)/(A+B)"
    fi
done