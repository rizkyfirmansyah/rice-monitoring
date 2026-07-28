/**
 * Auth utilities: session in localStorage/sessionStorage; credentials in Postgres via API.
 */
import { API_BASE_URL } from '@/components/ConfigManager/utils';

const AUTH_KEY = 'rice_monitoring_auth';
const REMEMBER_DAYS = 30;

const apiUrl = (path) => `${API_BASE_URL || ''}${path}`;

const readAuthPayload = () => {
  const fromStorage = localStorage.getItem(AUTH_KEY) || sessionStorage.getItem(AUTH_KEY);
  if (!fromStorage) return null;
  try {
    return JSON.parse(fromStorage);
  } catch {
    return null;
  }
};

export const loginWithCredentials = async (username, password) => {
  const resp = await fetch(apiUrl('/api/auth/login'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username: String(username || '').trim(), password: String(password || '') }),
  });

  let data = null;
  try {
    data = await resp.json();
  } catch {
    data = null;
  }

  if (!resp.ok) {
    const detail = data?.detail;
    const message =
      typeof detail === 'string'
        ? detail
        : Array.isArray(detail)
          ? detail.map((d) => d?.msg || String(d)).join(', ')
          : data?.message || 'Invalid username or password';
    const err = new Error(message);
    err.status = resp.status;
    throw err;
  }

  return data;
};

/** @deprecated Prefer loginWithCredentials — kept for callers that only need a boolean. */
export const isValidCredentials = async (username, password) => {
  try {
    await loginWithCredentials(username, password);
    return true;
  } catch {
    return false;
  }
};

export const setLoggedIn = (username, rememberMe = false, userMeta = null) => {
  const payload = {
    username,
    role: userMeta?.role === 'analyst' ? 'analyst' : 'administrator',
    roleName: userMeta?.roleName || (userMeta?.role === 'analyst' ? 'Analyst' : 'Administrator'),
    loggedAt: Date.now(),
  };
  if (rememberMe) {
    localStorage.setItem(AUTH_KEY, JSON.stringify(payload));
    sessionStorage.removeItem(AUTH_KEY);
  } else {
    sessionStorage.setItem(AUTH_KEY, JSON.stringify(payload));
    localStorage.removeItem(AUTH_KEY);
  }
  localStorage.removeItem('rice_monitoring_active_role');
  // Drop legacy client-side credential store if present.
  localStorage.removeItem('rice_monitoring_auth_creds');
};

export const isLoggedIn = () => {
  const data = readAuthPayload();
  if (!data) return false;

  const ageMs = Date.now() - (data.loggedAt || 0);
  const maxAgeMs = REMEMBER_DAYS * 24 * 60 * 60 * 1000;

  if (ageMs > maxAgeMs) {
    logout();
    return false;
  }
  return true;
};

export const getLoggedInUser = () => {
  const data = readAuthPayload();
  if (!data?.username) return null;

  const ageMs = Date.now() - (data.loggedAt || 0);
  const maxAgeMs = REMEMBER_DAYS * 24 * 60 * 60 * 1000;
  if (ageMs > maxAgeMs) {
    logout();
    return null;
  }

  const role = data.role === 'analyst' ? 'analyst' : 'administrator';
  return {
    username: data.username,
    role,
    roleName: data.roleName || (role === 'analyst' ? 'Analyst' : 'Administrator'),
  };
};

export const logout = () => {
  localStorage.removeItem(AUTH_KEY);
  sessionStorage.removeItem(AUTH_KEY);
  localStorage.removeItem('rice_monitoring_active_role');
};

/** Update session fields when the logged-in account is renamed/role-changed. */
export const patchLoggedInUser = (updates) => {
  const data = readAuthPayload();
  if (!data) return;
  const next = { ...data, ...updates };
  if (localStorage.getItem(AUTH_KEY)) {
    localStorage.setItem(AUTH_KEY, JSON.stringify(next));
  } else {
    sessionStorage.setItem(AUTH_KEY, JSON.stringify(next));
  }
};
