#!/bin/bash
#SBATCH --job-name=mosaic
#SBATCH --chdir=/scratch3/gar305/rice_monitor
#SBATCH --output=logs/utm_%A_%a.out
#SBATCH --error=logs/utm_%A_%a.err
#SBATCH --account=OD-236171
#SBATCH --ntasks=8
#SBATCH --cpus-per-task=2
#SBATCH --mem=32G
#SBATCH --time=12:00:00
#SBATCH --mail-type=END,FAIL           # Mail events (NONE, BEGIN, END, FAIL, ALL)
#SBATCH --mail-user=nikhil.garg@data61.csiro.au    # Where to send mail 

module load gdal
module load parallel

set -ex

function reproject() {
    local infile outfile
    infile=$1
    outfile=$2

    gdalwarp -multi -s_srs EPSG:4326 -t_srs EPSG:32750 -r near -tr 10 10 \
        -srcnodata 0 -dstnodata 0 -of COG -co COMPRESS=DEFLATE -co BLOCKSIZE=256 \
        -overwrite "$infile" "$outfile"
}

export -f reproject

id=0
if [[ ! -z $SLURM_ARRAY_TASK_ID ]];then
    id=$SLURM_ARRAY_TASK_ID
fi

yearList=(2022 2024 2025)
year=${yearList[$id]}

datadir=/datasets/work/d61-rice-monitor-bali/work/S1A

# Input and output directories
INPUT_DIR=/datasets/work/d61-rice-monitor-bali/work/S1A/$year
OUTPUT_DIR=/datasets/work/d61-rice-monitor-bali/work/S1A/"$year"_utm

# Create output directory if it doesn't exist
mkdir -p "$OUTPUT_DIR"

filelist=($(find $INPUT_DIR -type f -name '*.tif' | sort))
outfiles=()

for file in ${filelist[@]}
do
    # Get filename without directory
    BASENAME=$(basename "$file")

    # Set output filename
    OUTPUT_FILE="$OUTPUT_DIR/$BASENAME"
    outfiles+=($OUTPUT_FILE)
done

parallel -j 8 reproject ::: "${filelist[@]}" :::+ "${outfiles[@]}"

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
