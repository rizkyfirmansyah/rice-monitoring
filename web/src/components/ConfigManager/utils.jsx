
export const API_BASE_URL =
  // process.env.REACT_APP_API_URL ||
  // (process.env.NODE_ENV === 'production' ? '' : 'http://localhost:8000');
  import.meta.env.VITE_API_URL ||
  (import.meta.env.PROD ? '' : 'http://localhost:8000');

export const DEFAULT_DISPLAY_TIMEZONE =
  import.meta.env.VITE_DISPLAY_TIMEZONE || 'Asia/Jakarta';

/** Browser IANA timezone (e.g. Asia/Jakarta, Asia/Makassar). Falls back to DEFAULT_DISPLAY_TIMEZONE. */
export const detectBrowserTimezone = () => {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return tz || DEFAULT_DISPLAY_TIMEZONE;
  } catch (_) {
    return DEFAULT_DISPLAY_TIMEZONE;
  }
};

export const normalizeDisplayTimezone = (value) => {
  const raw = String(value || '').trim();
  if (!raw) return DEFAULT_DISPLAY_TIMEZONE;
  const upper = raw.toUpperCase();
  // Support common aliases users may enter in config vars.
  if (upper === 'UTC+7' || upper === 'GMT+7' || upper === 'WIB') return 'Asia/Jakarta';
  if (upper === 'UTC+8' || upper === 'GMT+8' || upper === 'WITA') return 'Asia/Makassar';
  if (upper === 'UTC+9' || upper === 'GMT+9' || upper === 'WIT') return 'Asia/Jayapura';
  return raw;
};

/**
 * Resolve timezone for schedule input + Created timestamps.
 * Priority: explicit config (DISPLAY_TIMEZONE) → browser locale → default (Asia/Jakarta).
 */
export const resolveScheduleTimezone = (configuredValue) => {
  const configured = String(configuredValue || '').trim();
  if (configured) return normalizeDisplayTimezone(configured);
  return normalizeDisplayTimezone(detectBrowserTimezone());
};

const getZonedParts = (date, timeZone) => {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(date);
  const map = {};
  parts.forEach((p) => {
    if (p.type !== 'literal') map[p.type] = p.value;
  });
  return map;
};

/** Convert a wall-clock Y-M-D HH:MM in `timeZone` to a UTC Date. */
const zonedWallTimeToUtc = (year, month, day, hour, minute, timeZone) => {
  const utcGuess = new Date(Date.UTC(year, month - 1, day, hour, minute, 0));
  const parts = getZonedParts(utcGuess, timeZone);
  let asHour = Number(parts.hour);
  if (asHour === 24) asHour = 0;
  const asUtc = Date.UTC(
    Number(parts.year),
    Number(parts.month) - 1,
    Number(parts.day),
    asHour,
    Number(parts.minute),
    Number(parts.second || 0)
  );
  return new Date(utcGuess.getTime() - (asUtc - utcGuess.getTime()));
};

/** e.g. Asia/Jakarta → "UTC+7" */
export const getTimezoneOffsetLabel = (timeZone) => {
  try {
    const tz = timeZone || DEFAULT_DISPLAY_TIMEZONE;
    const d = new Date();
    // Prefer shortOffset ("GMT+7") when available; fall back to short ("GMT+7" / "WIB").
    let name = '';
    try {
      const parts = new Intl.DateTimeFormat('en-US', {
        timeZone: tz,
        timeZoneName: 'shortOffset',
      }).formatToParts(d);
      name = parts.find((p) => p.type === 'timeZoneName')?.value || '';
    } catch (_) {
      const parts = new Intl.DateTimeFormat('en-US', {
        timeZone: tz,
        timeZoneName: 'short',
      }).formatToParts(d);
      name = parts.find((p) => p.type === 'timeZoneName')?.value || '';
    }
    if (!name) return '';
    return name.replace(/^GMT/, 'UTC');
  } catch (_) {
    return '';
  }
};

export const formatTimezoneLabel = (timeZone) => {
  const tz = timeZone || DEFAULT_DISPLAY_TIMEZONE;
  const offset = getTimezoneOffsetLabel(tz);
  return offset ? `${tz} (${offset})` : tz;
};

/**
 * Convert HH:MM wall-clock time from one IANA timezone to another.
 * Uses today's calendar date in the source timezone as the reference.
 */
export const convertHhmmBetweenTimezones = (hhmm, fromTimeZone, toTimeZone) => {
  const match = String(hhmm || '').trim().match(/^(\d{1,2}):(\d{2})$/);
  if (!match) return hhmm;
  const hour = Number(match[1]);
  const minute = Number(match[2]);
  if (!Number.isFinite(hour) || !Number.isFinite(minute)) return hhmm;
  const padded = `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}`;
  if (!fromTimeZone || !toTimeZone || fromTimeZone === toTimeZone) return padded;

  try {
    const nowParts = getZonedParts(new Date(), fromTimeZone);
    const utcInstant = zonedWallTimeToUtc(
      Number(nowParts.year),
      Number(nowParts.month),
      Number(nowParts.day),
      hour,
      minute,
      fromTimeZone
    );
    const target = getZonedParts(utcInstant, toTimeZone);
    let h = Number(target.hour);
    if (h === 24) h = 0;
    return `${String(h).padStart(2, '0')}:${String(target.minute).padStart(2, '0')}`;
  } catch (_) {
    return padded;
  }
};

const parseDateAssumeUtc = (value) => {
  if (!value) return null;
  if (value instanceof Date) return value;
  const s = String(value).trim();
  if (!s) return null;
  // Backend stores naive UTC datetimes (no timezone suffix).
  // When timezone is missing, force UTC by appending "Z".
  const hasExplicitTz = /([zZ]|[+-]\d{2}:\d{2})$/.test(s);
  const normalized = hasExplicitTz ? s : `${s.replace(" ", "T")}Z`;
  const d = new Date(normalized);
  return Number.isNaN(d.getTime()) ? null : d;
};

const formatNaiveTimestampAsLocal = (value) => {
  const s = String(value || "").trim();
  if (!s) return "";
  const cleaned = s.replace("T", " ").split(".")[0];
  const m = cleaned.match(/^(\d{4})-(\d{2})-(\d{2})\s+(\d{2}:\d{2}:\d{2})$/);
  if (!m) return cleaned;
  return `${m[3]}/${m[2]}/${m[1]}, ${m[4]}`;
};

// Hide runtime-managed variables from the UI.
export const HIDDEN_PREFIXES = ['BALI_'];
export const HIDDEN_KEYS = ['AOI_SLUG', 'GDAL_DATA', 'REDIS_USERNAME', 'AUTO_CLEANUP_INTERMEDIATE'];
export const VISIBLE_BALI_KEYS = ['BALI_TRAIN_SAMPLES_SHP'];

export const isHiddenKey = (key) => {
  if (!key) return false;
  const k = String(key);
  if (VISIBLE_BALI_KEYS.includes(k)) return false;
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
  'Copernicus (CDSE)': [
    'CDSE_USERNAME',
    'CDSE_PASSWORD',
    'CDSE_CLIENT_ID',
    'CDSE_CLIENT_SECRET',
  ],
  'Sentinel-1 Configuration': ['S1_INDIR', 'S1_OUTDIR'],
  'Data Processing': ['HLS_YEAR', 'DATA_YEAR', 'DATA_YEAR_INFERENCE', 'HLS_DATA_DIR', 'INTERSECTION_THRESHOLD', 'SENSOR', 'FREQUENCY', 'INDEX', 'S2_L2A_NDVI_WORKERS'],
  'Model Configuration': ['XGB_MODEL_PATH', 'BALI_TRAIN_SAMPLES_SHP'],
  Redis: ['REDIS_HOST', 'REDIS_PORT', 'REDIS_DB', 'REDIS_PASSWORD', 'REDIS_URL'],
  'API & Services': ['DOMAIN_NAME', 'NGINX_PORT'],
  GeoServer: [
    'GEOSERVER_HOST',
    'GEOSERVER_PORT',
    'GEOSERVER_URL',
    'GEOSERVER_INTERNAL_URL',
    'GEOSERVER_PUBLIC_URL',
    'GEOSERVER_PROXY_BASE_URL',
    'GEOSERVER_UPSTREAM',
    'GEOSERVER_USERNAME',
    'GEOSERVER_PASSWORD',
    'GEOSERVER_WORKSPACE',
    'GEOSERVER_STORE_NAME',
    'GEOSERVER_DATA_ROOT',
  ],
  Other: [],
};

// Master pipeline frequency (days) bounds. Mosaic-imageries layout uses
// `<frequency>day` subdirectories (see service.py `_create_valid_values_cog_step`)
// and prep_ndvi/prep_lswi build temporal windows on the same cadence, so
// values below ~5 days produce empty / degenerate composites.
export const MIN_FREQUENCY_DAYS = 15;
export const DEFAULT_FREQUENCY_DAYS = 30;

export const clampFrequencyDays = (value, fallback = DEFAULT_FREQUENCY_DAYS) => {
  const n = parseInt(value, 10);
  if (!Number.isFinite(n)) {
    const fb = parseInt(fallback, 10);
    return Number.isFinite(fb) && fb >= MIN_FREQUENCY_DAYS ? fb : MIN_FREQUENCY_DAYS;
  }
  return Math.max(MIN_FREQUENCY_DAYS, n);
};

/** Step-2 merged HLS directory: intermediary/mosaic_imageries/{frequency}day/{year}/ */
export const resolveHlsMergedDir = ({
  baseDir = '/app/data',
  variables = {},
  frequencyDays,
  dataYear,
} = {}) => {
  const root = String(
    variables.VALID_VALUES_DATA_DIR ||
      `${String(baseDir).replace(/\/$/, '')}/intermediary/mosaic_imageries`
  ).replace(/\/$/, '');
  const freq = clampFrequencyDays(
    frequencyDays ?? variables.VALID_VALUES_FREQUENCY ?? DEFAULT_FREQUENCY_DAYS
  );
  const year = parseInt(dataYear ?? variables.DATA_YEAR ?? variables.HLS_YEAR ?? '2024', 10);
  const yr = Number.isFinite(year) ? year : 2024;
  return `${root}/${freq}day/${yr}`;
};

export const resolveS2ScenesDir = ({ baseDir = '/app/data', aoiSlug, dataYear, variables = {} } = {}) => {
  const root = String(baseDir).replace(/\/$/, '');
  const year = parseInt(dataYear ?? variables.DATA_YEAR ?? variables.HLS_YEAR ?? '2024', 10);
  const yr = Number.isFinite(year) ? year : 2024;
  const slug = slugifyAoiNames(aoiSlug || 'Tabanan');
  return `${root}/intermediary/s2_l2a_ndvi/${yr}/${slug}/scenes`;
};

export const resolveOpticalSource = ({ s2Enabled, hlsEnabled } = {}) => {
  if (s2Enabled && !hlsEnabled) return 's2';
  if (s2Enabled) return 'auto';
  return 'hls';
};

export const resolveValidValuesNdviCog = ({ baseDir = '/app/data', variables = {}, dataYear } = {}) => {
  const root = String(baseDir).replace(/\/$/, '');
  const year = parseInt(dataYear ?? variables.DATA_YEAR ?? variables.HLS_YEAR ?? '2024', 10);
  const yr = Number.isFinite(year) ? year : 2024;
  return `${root}/intermediary/ndvi/valid_values_NDVI_${yr}_COG.tif`;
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

export const formatLogEntry = (logEntry, timezone = DEFAULT_DISPLAY_TIMEZONE) => {
  const rawTs = logEntry?.timestamp;
  let ts = "";
  if (rawTs) {
    const s = String(rawTs).trim();
    const hasExplicitTz = /([zZ]|[+-]\d{2}:\d{2})$/.test(s);
    if (hasExplicitTz) {
      const d = new Date(s);
      ts = Number.isNaN(d.getTime())
        ? s
        : d.toLocaleString(undefined, { timeZone: timezone || DEFAULT_DISPLAY_TIMEZONE });
    } else {
      // DB log timestamps are currently persisted as local wall-time (UTC+7) without tzinfo.
      // Do not convert again; just format for display.
      ts = formatNaiveTimestampAsLocal(s);
    }
  }
  const level = logEntry?.level || 'INFO';
  return { timestamp: ts, level, module: logEntry?.module || '', message: logEntry?.message || '', exception: logEntry?.exception || '', raw: logEntry };
};

export const formatDateTimeWithTZ = (value, timezone = DEFAULT_DISPLAY_TIMEZONE) => {
  if (!value) return '-';
  try {
    const d = parseDateAssumeUtc(value);
    return d ? d.toLocaleString(undefined, { timeZone: timezone || DEFAULT_DISPLAY_TIMEZONE }) : String(value);
  } catch (_) {
    return String(value);
  }
};

/** e.g. "Aug 1, 2026 at 01:00 UTC" for schedule banners */
export const formatScheduleBannerWhen = (value, timezone = DEFAULT_DISPLAY_TIMEZONE) => {
  if (!value) return null;
  try {
    const d = parseDateAssumeUtc(value);
    if (!d) return String(value);
    const tz = timezone || DEFAULT_DISPLAY_TIMEZONE;
    const datePart = d.toLocaleDateString('en-US', {
      timeZone: tz,
      month: 'short',
      day: 'numeric',
      year: 'numeric',
    });
    const timePart = d.toLocaleTimeString('en-US', {
      timeZone: tz,
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    });
    const tzLabel = formatTimezoneLabel(tz);
    return `${datePart} at ${timePart} ${tzLabel}`;
  } catch (_) {
    return String(value);
  }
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