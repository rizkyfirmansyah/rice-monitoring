#!/bin/bash
#SBATCH --job-name=mosaic
#SBATCH --chdir=/app
#SBATCH --output=logs/utm_%A_%a.out
#SBATCH --error=logs/utm_%A_%a.err
#SBATCH --account=OD-236171
#SBATCH --ntasks=8
#SBATCH --cpus-per-task=2
#SBATCH --mem=32G
#SBATCH --time=12:00:00
#SBATCH --mail-type=END,FAIL           # Mail events (NONE, BEGIN, END, FAIL, ALL)
#SBATCH --mail-user=nikhil.garg@data61.csiro.au    # Where to send mail 

set -euo pipefail

usage() {
    cat >&2 <<'EOF'
Usage:
  submit_reprojection.sh <INPUT_DIR> [OUTPUT_DIR]

Or set env vars:
  INPUT_DIR=/path/to/tifs OUTPUT_DIR=/path/to/output JOBS=8 ./submit_reprojection.sh

Notes:
  - On HPC systems, this script will use 'module load' if available.
  - On local machines (no 'module' command), you must have 'gdalwarp' installed.
  - If 'parallel' isn't installed, the script falls back to sequential processing.
EOF
}

# Optional debug tracing (enable with DEBUG=1)
if [[ "${DEBUG:-}" == "1" ]]; then
    set -x
fi

# HPC-only: environment modules (Lmod/Environment Modules). Safe no-op locally.
if command -v module >/dev/null 2>&1; then
    module load gdal || true
    module load parallel || true
fi

function reproject() {
    local infile outfile
    infile=$1
    outfile=$2

    gdalwarp -multi -s_srs EPSG:4326 -t_srs EPSG:32750 -r near -tr 10 10 \
        -srcnodata 0 -dstnodata 0 -of COG -co COMPRESS=DEFLATE -co BLOCKSIZE=256 \
        -overwrite "$infile" "$outfile"
}

export -f reproject

# Input and output directories (prefer env/args for local runs)
INPUT_DIR="${INPUT_DIR:-${1:-}}"
OUTPUT_DIR="${OUTPUT_DIR:-${2:-}}"

# Backward-compatible HPC default if nothing provided
if [[ -z "${INPUT_DIR}" ]]; then
    HPC_BASE="/datasets/work/d61-rice-monitor-bali/work/S1A"
    if [[ -n "${SLURM_JOB_ID:-}" || -d "${HPC_BASE}" ]]; then
        id=0
        if [[ -n "${SLURM_ARRAY_TASK_ID:-}" ]]; then
            id="$SLURM_ARRAY_TASK_ID"
        fi
        yearList=(2022 2024 2025)
        year="${yearList[$id]}"
        INPUT_DIR="${HPC_BASE}/${year}"
        OUTPUT_DIR="${HPC_BASE}/${year}_utm"
    else
        usage
        exit 2
    fi
fi

if [[ -z "${INPUT_DIR}" ]]; then
    usage
    exit 2
fi

if [[ -z "${OUTPUT_DIR}" ]]; then
    OUTPUT_DIR="${INPUT_DIR%/}_utm"
fi

if [[ ! -d "${INPUT_DIR}" ]]; then
    echo "ERROR: INPUT_DIR does not exist or is not a directory: ${INPUT_DIR}" >&2
    exit 2
fi

require_cmd() {
    local cmd="$1"
    if ! command -v "$cmd" >/dev/null 2>&1; then
        cat >&2 <<EOF
ERROR: Required command not found: $cmd

Local install hints:
  - macOS (Homebrew): brew install gdal parallel
  - Conda: conda install -c conda-forge gdal parallel
EOF
        exit 127
    fi
}

require_cmd gdalwarp

# GNU parallel is optional; if missing, we fall back to sequential processing.
HAS_PARALLEL=1
if ! command -v parallel >/dev/null 2>&1; then
    HAS_PARALLEL=0
    echo "WARN: 'parallel' not found; falling back to sequential processing." >&2
fi

# Create output directory if it doesn't exist
mkdir -p "$OUTPUT_DIR"

JOBS="${JOBS:-8}"

# NOTE: This array-based approach assumes no newlines in filenames.
filelist=($(find "$INPUT_DIR" -type f -name '*.tif' | sort))
outfiles=()

for file in ${filelist[@]}
do
    # Get filename without directory
    BASENAME=$(basename "$file")

    # Set output filename
    OUTPUT_FILE="$OUTPUT_DIR/$BASENAME"
    outfiles+=($OUTPUT_FILE)
done

if [[ "${#filelist[@]}" -eq 0 ]]; then
    echo "No .tif files found in: $INPUT_DIR" >&2
    exit 0
fi

if [[ "$HAS_PARALLEL" -eq 1 ]]; then
    parallel -j "$JOBS" reproject ::: "${filelist[@]}" :::+ "${outfiles[@]}"
else
    # Sequential fallback
    for idx in "${!filelist[@]}"; do
        reproject "${filelist[$idx]}" "${outfiles[$idx]}"
    done
fi

# # Loop through all .tif files in the input directory
# for FILE in "$INPUT_DIR"/*.tif; do

#     # Reproject using gdalwarp with no data handling
#     gdalwarp -multi -s_srs EPSG:4326 -t_srs EPSG:32750 -r near -tr 10 10 \
#         -srcnodata 0 -dstnodata 0  -of GTiff -overwrite "$FILE" "$OUTPUT_FILE"

#     echo "Reprojected: $BASENAME"
# done

count=0
for file in ${outfiles[@]}
do
    if [[ -f $file ]];then
        count=$((count + 1))
    fi
done

if [[ $count -eq ${#outfiles[@]} ]];then
    echo "All files saved in: $OUTPUT_DIR"
else
    echo "Processing failed"
fi
