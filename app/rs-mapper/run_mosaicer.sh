#!/bin/bash
#SBATCH --job-name=mosaic
#SBATCH --chdir=/app
#SBATCH --output=logs/utm_%A_%a.out
#SBATCH --error=logs/utm_%A_%a.err
#SBATCH --account=OD-236171
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=32G
#SBATCH --time=12:00:00
#SBATCH --mail-type=END,FAIL           # Mail events (NONE, BEGIN, END, FAIL, ALL)

set -ex

# Optional HPC modules (Lmod/Environment Modules). Safe no-op locally.
if command -v module >/dev/null 2>&1; then
    module load python || true
fi

if ! command -v python >/dev/null 2>&1; then
    cat >&2 <<'EOF'
ERROR: 'python' not found.
Install hints:
  - macOS (Homebrew): brew install python
  - Conda: conda install python
EOF
    exit 127
fi

sensor=${1:-${sensor:-sentinel30}}
dataYear=${2:-${dataYear:-2024}}

# Base data dir inside the container
DATA_DIR=${DATA_DIR:-${BALI_BASE_DIR:-/app/data}}

# Map pipeline sensor names -> HLS sensor codes / output dirs
sensor_code=""
if [[ "$sensor" == "sentinel30" || "$sensor" == "S30" || "$sensor" == "s30" ]]; then
    sensor_code="S30"
elif [[ "$sensor" == "landsat30" || "$sensor" == "L30" || "$sensor" == "l30" ]]; then
    sensor_code="L30"
elif [[ "$sensor" == "ecostress" ]]; then
    sensor_code="ecostress"
else
    echo "Unknown sensor '$sensor' (expected sentinel30|landsat30|ecostress)."
    exit 2
fi

workdir=/app/app/rs-mapper
# Input/output root for mosaics and derived indices
outdir="${DATA_DIR}/${sensor_code}"
PYTHON=$(which python)

if [[ $sensor == ecostress ]];then
    for datadir in $(find $outdir -type d -name "${dataYear}???" | sort)
    do
        date_doy=$(basename $datadir)
        $PYTHON mosaic_ecostress.py \
            $date_doy --outdir-root $outdir
    done
else
    if [[ "$sensor_code" == "S30" ]];then
        bandlist=( B04 B03 B08 B11 )
    elif [[ "$sensor_code" == "L30" ]];then
        bandlist=( B04 B03 B05 B06 )
    fi

    for datadir in $(find $outdir -type d -name "${dataYear}???" | sort)
    do
        for band in ${bandlist[@]}
        do
            date_doy=$(basename $datadir)
            $PYTHON $workdir/mosaic_L30_job.py \
                $band $date_doy --sensor $sensor_code \
                --workdir "$DATA_DIR" \
                --outdir-root "$outdir" --skip-if-exists
        done
    done
fi
