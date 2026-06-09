#!/usr/bin/env bash
# One-time init (fresh postgres volume): CREATE SCHEMA for GeoFence + grants.
set -euo pipefail

schema="${GEOFENCE_SCHEMA:-geofence}"
user="${POSTGRES_USER:-rice_admin}"
db="${POSTGRES_DB:-rice_monitoring}"

if ! printf '%s' "$schema" | grep -Eq '^[a-zA-Z_][a-zA-Z0-9_]*$'; then
  echo "Invalid GEOFENCE_SCHEMA (must be a SQL identifier): ${schema}" >&2
  exit 1
fi

if ! printf '%s' "$user" | grep -Eq '^[a-zA-Z_][a-zA-Z0-9_]*$'; then
  echo "Invalid POSTGRES_USER (must be a SQL identifier): ${user}" >&2
  exit 1
fi

psql -v ON_ERROR_STOP=1 --username "$user" --dbname "$db" <<-EOSQL
  CREATE SCHEMA IF NOT EXISTS ${schema} AUTHORIZATION ${user};

  GRANT USAGE, CREATE ON SCHEMA ${schema} TO ${user};
  GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA ${schema} TO ${user};
  GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA ${schema} TO ${user};
  GRANT ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA ${schema} TO ${user};

  ALTER DEFAULT PRIVILEGES IN SCHEMA ${schema}
    GRANT ALL ON TABLES TO ${user};
  ALTER DEFAULT PRIVILEGES IN SCHEMA ${schema}
    GRANT ALL ON SEQUENCES TO ${user};
  ALTER DEFAULT PRIVILEGES IN SCHEMA ${schema}
    GRANT ALL ON FUNCTIONS TO ${user};
EOSQL

echo "GeoFence schema '${schema}' initialized for user '${user}' on database '${db}'"
