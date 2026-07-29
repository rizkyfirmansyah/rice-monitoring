#!/bin/sh
set -e

# Default JNDI name tracks POSTGRES_DB: jdbc/<database>
# Use explicit if/assign — nested ${VAR:-jdbc/${POSTGRES_DB:-...}} breaks Docker Compose (trailing '}).
POSTGRES_HOST="${POSTGRES_HOST:-postgres}"
POSTGRES_PORT="${POSTGRES_PORT:-5432}"
POSTGRES_DB="${POSTGRES_DB:-rice_monitoring}"
POSTGRES_USERNAME="${POSTGRES_USERNAME:-rice_admin}"
POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-rice_password}"
GEOFENCE_SCHEMA="${GEOFENCE_SCHEMA:-geofence}"
if [ -z "${POSTGRES_JNDI_RESOURCE_NAME:-}" ]; then
  POSTGRES_JNDI_RESOURCE_NAME="jdbc/${POSTGRES_DB}"
fi
# Strip stray '}' from older compose interpolation bugs (java:comp/env/jdbc/rice_monitoring})
POSTGRES_JNDI_RESOURCE_NAME="${POSTGRES_JNDI_RESOURCE_NAME%\}}"
export POSTGRES_HOST POSTGRES_PORT POSTGRES_DB POSTGRES_USERNAME POSTGRES_PASSWORD GEOFENCE_SCHEMA
export POSTGRES_JNDI_RESOURCE_NAME

# Derive public / proxy-base URLs from DOMAIN_NAME + NGINX_PORT when not set.
# GeoServer needs PROXY_BASE_URL when served behind nginx at /geoserver/.
_gs_scheme="${GEOSERVER_PUBLIC_SCHEME:-http}"
_gs_domain="${DOMAIN_NAME:-localhost}"
_gs_nginx_port="${NGINX_PORT:-80}"
_gs_public_base=""
if [ -n "${GEOSERVER_PUBLIC_URL:-}" ]; then
  _gs_public_base=$(printf '%s' "${GEOSERVER_PUBLIC_URL}" | sed 's|/*$||')
elif [ "${_gs_nginx_port}" = "80" ] || [ "${_gs_nginx_port}" = "443" ]; then
  _gs_public_base="${_gs_scheme}://${_gs_domain}/geoserver"
else
  _gs_public_base="${_gs_scheme}://${_gs_domain}:${_gs_nginx_port}/geoserver"
fi
if [ -z "${GEOSERVER_PROXY_BASE_URL:-}" ]; then
  GEOSERVER_PROXY_BASE_URL="${_gs_public_base}"
fi
if [ -z "${GEOSERVER_PUBLIC_URL:-}" ]; then
  GEOSERVER_PUBLIC_URL="${_gs_public_base}"
fi
export GEOSERVER_PROXY_BASE_URL GEOSERVER_PUBLIC_URL
echo "[geoserver] PROXY_BASE_URL=${GEOSERVER_PROXY_BASE_URL}"

BOOTSTRAP_DIR="${GEOSERVER_BOOTSTRAP_DIR:-/opt/geoserver-bootstrap}"
CATALINA_HOME="${CATALINA_HOME:-/usr/local/tomcat}"
GEOSERVER_DATA_DIR="${GEOSERVER_DATA_DIR:-/var/local/geoserver}"

if [ "$(echo "${POSTGRES_JNDI_ENABLED:-true}" | tr '[:upper:]' '[:lower:]')" != "false" ]; then
  mkdir -p "${CATALINA_HOME}/conf/Catalina/localhost"
  envsubst '${POSTGRES_HOST} ${POSTGRES_PORT} ${POSTGRES_DB} ${POSTGRES_USERNAME} ${POSTGRES_PASSWORD} ${POSTGRES_JNDI_RESOURCE_NAME}' \
    < "${BOOTSTRAP_DIR}/context.xml.template" \
    > "${CATALINA_HOME}/conf/Catalina/localhost/geoserver.xml"
  echo "[geoserver] JNDI datasource ${POSTGRES_JNDI_RESOURCE_NAME} -> postgres://${POSTGRES_HOST}:${POSTGRES_PORT}/${POSTGRES_DB}"
fi

WEB_INF="${CATALINA_HOME}/webapps/geoserver/WEB-INF"
if [ -f "${BOOTSTRAP_DIR}/web.xml.template" ] && [ -d "${WEB_INF}" ]; then
  envsubst '${DOMAIN_NAME} ${GEOSERVER_PROXY_BASE_URL} ${POSTGRES_JNDI_RESOURCE_NAME}' \
    < "${BOOTSTRAP_DIR}/web.xml.template" \
    > "${WEB_INF}/web.xml"
fi

_geofence_enabled() {
  case "$(echo "${GEOFENCE_ENABLED:-}" | tr '[:upper:]' '[:lower:]')" in
    false|0|no) return 1 ;;
    true|1|yes) return 0 ;;
  esac
  case ",${STABLE_EXTENSIONS:-}," in
    *",geofence-server,"*) return 0 ;;
  esac
  return 1
}

if _geofence_enabled && [ -f "${BOOTSTRAP_DIR}/geofence-datasource-ovr.properties.template" ]; then
  mkdir -p "${GEOSERVER_DATA_DIR}/geofence"
  envsubst '${POSTGRES_HOST} ${POSTGRES_PORT} ${POSTGRES_DB} ${POSTGRES_USERNAME} ${POSTGRES_PASSWORD} ${GEOFENCE_SCHEMA}' \
    < "${BOOTSTRAP_DIR}/geofence-datasource-ovr.properties.template" \
    > "${GEOSERVER_DATA_DIR}/geofence/geofence-datasource-ovr.properties"
  echo "[geoserver] GeoFence datasource -> postgres://${POSTGRES_HOST}:${POSTGRES_PORT}/${POSTGRES_DB} (schema=${GEOFENCE_SCHEMA})"
fi

# Official image installs postgresql-*.jar into $CATALINA_HOME/lib (not WEB-INF/lib).
if ls "${CATALINA_HOME}/lib"/postgresql-*.jar >/dev/null 2>&1; then
  echo "[geoserver] Postgres JDBC driver: $(ls "${CATALINA_HOME}/lib"/postgresql-*.jar | head -n 1)"
else
  echo "[geoserver] WARNING: no postgresql-*.jar in ${CATALINA_HOME}/lib — JNDI pool will fail until driver is installed"
fi

# Chain to upstream startup (extensions, server.xml, admin creds, catalina).
# Do not exec catalina.sh directly — that skips /opt/startup.sh from docker.osgeo.org/geoserver.
if [ -x /opt/startup.sh ]; then
  exec /opt/startup.sh
fi
exec "${CATALINA_HOME}/bin/catalina.sh" run
