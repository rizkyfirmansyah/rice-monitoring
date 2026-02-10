// Shared helpers extracted from the previous monolithic ConfigManager.js

export const API_BASE_URL =
  // process.env.REACT_APP_API_URL ||
  // (process.env.NODE_ENV === 'production' ? '' : 'http://localhost:8000');
  import.meta.env.VITE_API_URL ||
  (import.meta.env.PROD ? '' : 'http://localhost:8000');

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

export const formatMonths = (months) => {
    if (!months) return null;
    const monthNames = [
      'January',
      'February',
      'March',
      'April',
      'May',
      'June',
      'July',
      'August',
      'September',
      'October',
      'November',
      'December',
    ];

    if (Array.isArray(months)) {
      return months
        .map((m) => {
          const monthNum = typeof m === 'string' ? parseInt(m.trim(), 10) : m;
          if (monthNum >= 1 && monthNum <= 12) return monthNames[monthNum - 1];
          return String(m);
        })
        .join(', ');
    }
    if (typeof months === 'string') {
      const monthNums = months.split(',').map((m) => parseInt(m.trim(), 10)).filter((n) => n >= 1 && n <= 12);
      return monthNums.map((m) => monthNames[m - 1]).join(', ');
    }
    const monthNum = parseInt(months, 10);
    if (monthNum >= 1 && monthNum <= 12) return monthNames[monthNum - 1];
    return String(months);
};

export const formatLogEntry = (logEntry) => {
  const ts = logEntry?.timestamp ? new Date(logEntry.timestamp).toLocaleString() : '';
  const level = logEntry?.level || 'INFO';
  return { timestamp: ts, level, module: logEntry?.module || '', message: logEntry?.message || '', exception: logEntry?.exception || '', raw: logEntry };
};

export const monthOptions = [
  { value: 1, label: "1 - January" },
  { value: 2, label: "2 - February" },
  { value: 3, label: "3 - March" },
  { value: 4, label: "4 - April" },
  { value: 5, label: "5 - May" },
  { value: 6, label: "6 - June" },
  { value: 7, label: "7 - July" },
  { value: 8, label: "8 - August" },
  { value: 9, label: "9 - September" },
  { value: 10, label: "10 - October" },
  { value: 11, label: "11 - November" },
  { value: 12, label: "12 - December" },
]

export const allMonthsValue = Array.from({ length: 12 }, (_, i) => i + 1);

export const monthsSelectOptions = [
    { label: 'Quick pick', options: [{ value: '__ALL_MONTHS__', label: 'All months (1–12)' }] },
    { label: 'Months', options: monthOptions },
];