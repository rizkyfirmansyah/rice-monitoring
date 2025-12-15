#!/bin/bash

set -ex

DATA_DIR=$1
if [[ -z $DATA_DIR ]];then
    DATA_DIR=/home/gar305/Documents/projects/koneksi/mosaic_optical/merged_L30_S30
fi

frequency=$2
if [[ -z $frequency ]];then
    frequency=30
fi

year=$3
if [[ -z $year ]];then
    year=2024
fi

index=$4
if [[ -z $index ]];then
    index=NDVI
fi


inpfile=$(printf 'valid_values_%s_%d.tif' $index $year)
outfile=$(printf 'valid_values_%s_%d_COG.tif' $index $year)

if [[ -f $DATA_DIR/${frequency}day/$inpfile && ! -f $DATA_DIR/${frequency}day/$outfile ]];then
    gdal_translate -of COG -co COMPRESS=DEFLATE \
        -co BLOCKSIZE=256 -co NUM_THREADS=4 \
        $DATA_DIR/${frequency}day/$inpfile $DATA_DIR/${frequency}day/$outfile
fi
