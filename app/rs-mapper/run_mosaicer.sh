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

#sensor=$1
#dataYear=$2

if [[ -z $sensor ]];then
    sensor=sentinel30
fi

if [[ -z $dataYear ]];then
    dataYear=2024
fi

workdir=/app/app/rs-mapper
outdir=/app/app/rs-mapper/$sensor
PYTHON=$(which python)
# PYTHON=/home/gar305/Documents/geostack/pyinstall/envs/sentinel_toolkit/bin/python

if [[ $sensor == ecostress ]];then
    for datadir in $(find $outdir -type d -name "${dataYear}???" | sort)
    do
        date_doy=$(basename $datadir)
        $PYTHON mosaic_ecostress.py \
            $date_doy --outdir-root $outdir
    done
else
    if [[ $sensor == sentinel30 ]];then
        # bandlist=( B04 B08 )
        bandlist=( B04 B03 B08 B11 )
    elif [[ $sensor == landsat30 ]];then
        # bandlist=( B04 B05 )
        bandlist=( B04 B03 B05 B06 )
    fi

    for datadir in $(find $outdir -type d -name "${dataYear}???" | sort)
    do
        for band in ${bandlist[@]}
        do
            date_doy=$(basename $datadir)
            $PYTHON $workdir/mosaic_L30_job.py \
                $band $date_doy --sensor $sensor \
                --outdir-root $outdir --skip-if-exists
        done
    done

    bash $workdir/compute_ndvi.sh $dataYear
    #bash compute_ndwi.sh $dataYear
    bash $workdir/compute_lswi.sh $dataYear
    #bash compute_mndwi.sh $dataYear
fi
