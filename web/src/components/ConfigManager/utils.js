// Shared helpers extracted from the previous monolithic ConfigManager.js

export const API_BASE_URL =
  process.env.REACT_APP_API_URL ||
  (process.env.NODE_ENV === 'production' ? '' : 'http://localhost:8000');

// Hide runtime-managed variables from the UI.
export const HIDDEN_PREFIXES = ['BALI_'];
export const HIDDEN_KEYS = ['AOI_SLUG'];

export const isHiddenKey = (key) => {
  if (!key) return false;
  const k = String(key);
  if (HIDDEN_KEYS.includes(k)) return true;
  return HIDDEN_PREFIXES.some((p) => k.startsWith(p));
};

export const filterHiddenVars = (varsObj) => {
  const out = {};
  const src = varsObj || {};
  Object.keys(src).forEach((k) => {
    if (isHiddenKey(k)) return;
    out[k] = src[k];
  });
  return out;
};

// Define groupedVariables outside component so it's accessible in useEffect
export const groupedVariables = {
  Database: ['DATABASE_URL', 'POSTGRES_USER', 'POSTGRES_PASSWORD', 'POSTGRES_DB', 'POSTGRES_PORT'],
  'Paths & Directories': ['WORKDIR_SENTINEL', 'WORKDIR', 'BALI_BASE_DIR', 'BASE_ENV_FILE'],
  'Sentinel-1 Configuration': ['S1_INDIR', 'S1_OUTDIR'],
  Shapefiles: ['SUB_PROVINCE_SHP_PATH', 'PROVINCE_SHP_PATH'],
  'Data Processing': ['HLS_YEAR', 'DATA_YEAR', 'DATA_YEAR_INFERENCE', 'HLS_DATA_DIR', 'INTERSECTION_THRESHOLD', 'SENSOR', 'FREQUENCY', 'INDEX'],
  'Model Configuration': ['XGB_MODEL_PATH'],
  Redis: ['REDIS_HOST', 'REDIS_PORT', 'REDIS_DB', 'REDIS_PASSWORD', 'REDIS_URL'],
  'API & Services': ['API_HOST', 'API_PORT', 'API_RELOAD', 'LOG_LEVEL'],
  GeoServer: [
    'GEOSERVER_URL',
    'GEOSERVER_INTERNAL_URL',
    'GEOSERVER_PUBLIC_URL',
    'GEOSERVER_USERNAME',
    'GEOSERVER_PASSWORD',
    'GEOSERVER_WORKSPACE',
    'GEOSERVER_STORE_NAME',
    'GEOSERVER_PORT',
    'GEOSERVER_DATA_ROOT',
  ],
  Other: [],
};

export const parseCsvInts = (value) => {
  if (!value || !String(value).trim()) return null;
  const parts = String(value)
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  const ints = parts.map((x) => parseInt(x, 10)).filter((n) => Number.isFinite(n));
  return ints.length ? ints : null;
};

// Match rice-mapper slug behavior: remove spaces in each AOI name and join by '-'
export const slugifyAoiNames = (names) =>
  (Array.isArray(names) ? names : String(names || '').split(','))
    .map((s) => String(s).trim().replace(/\s+/g, ''))
    .filter(Boolean)
    .join('-');


