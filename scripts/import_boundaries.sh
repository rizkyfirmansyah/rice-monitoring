#!/usr/bin/env bash
set -euo pipefail

base_dir="${BALI_BASE_DIR:-/app/data}"
admin_dir="${base_dir}/boundaries/administrative"

if [ ! -d "$admin_dir" ]; then
  echo "Administrative boundaries directory not found (skipping import): $admin_dir"
  exit 0
fi

shopt -s nullglob
shps=("$admin_dir"/*.shp)
if [ ${#shps[@]} -eq 0 ]; then
  echo "No shapefiles found in $admin_dir"
  exit 0
fi

default_host="postgres"
if [ -S /var/run/postgresql/.s.PGSQL.5432 ] || [ -d /var/run/postgresql ]; then
  default_host="/var/run/postgresql"
fi

conn="PG:host=${POSTGRES_HOST:-$default_host} port=${POSTGRES_PORT:-5432} dbname=${POSTGRES_DB:-rice_monitoring} user=${POSTGRES_USER:-rice_admin} password=${POSTGRES_PASSWORD:-rice_password}"

for shp in "${shps[@]}"; do
  table="$(basename "$shp" .shp)"
  if ogrinfo -ro -so "$conn" "public.${table}" >/dev/null 2>&1; then
    echo "Table exists, skipping: ${table}"
    continue
  fi
  echo "Importing ${shp} -> public.${table}"
  ogr2ogr -f "PostgreSQL" "$conn" "$shp" \
    -nln "public.${table}" \
    -nlt PROMOTE_TO_MULTI \
    -lco GEOMETRY_NAME=geom \
    -lco FID=gid
done
