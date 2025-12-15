#!/bin/bash

dataYear=$1
if [[ -z $dataYear ]];then
    dataYear=2024
fi

DATA_DIR=/home/gar305/Documents/projects/koneksi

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