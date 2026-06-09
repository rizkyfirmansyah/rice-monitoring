#!/bin/sh
set -e

# Default JNDI name tracks POSTGRES_DB: jdbc/<database>
export POSTGRES_JNDI_RESOURCE_NAME="${POSTGRES_JNDI_RESOURCE_NAME:-jdbc/${POSTGRES_DB:-rice_monitoring}}"
export POSTGRES_HOST="${POSTGRES_HOST:-postgres}"
export POSTGRES_PORT="${POSTGRES_PORT:-5432}"
export POSTGRES_DB="${POSTGRES_DB:-rice_monitoring}"
export POSTGRES_USERNAME="${POSTGRES_USERNAME:-rice_admin}"
export POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-rice_password}"
export GEOFENCE_SCHEMA="${GEOFENCE_SCHEMA:-geofence}"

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

exec /usr/local/tomcat/bin/catalina.sh run
