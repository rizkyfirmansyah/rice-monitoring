/**
 * Simple auth utility for login/remember-me.
 * Uses localStorage for "remember me" (30 days).
 * No backend auth API - credentials validated client-side for demo.
 */

const AUTH_KEY = 'rice_monitoring_auth';
const CREDS_KEY = 'rice_monitoring_auth_creds';
const REMEMBER_DAYS = 30;

const DEFAULT_ADMINS = [{
  id: 'default',
  username: 'admin',
  password: 'admin',
  roleName: 'Administrator',
  role: 'administrator',
  updatedAt: new Date().toISOString(),
  isSystem: true,
}];

export const loadAdministrators = () => {
  const stored = localStorage.getItem(CREDS_KEY);
  if (!stored) return [...DEFAULT_ADMINS];

  try {
    const parsed = JSON.parse(stored);
    if (Array.isArray(parsed)) {
      const users = parsed.length > 0 ? parsed : [...DEFAULT_ADMINS];
      return users.map((user) => ({
        ...user,
        roleName: user.roleName || (user.role === 'analyst' ? 'Analyst' : 'Administrator'),
        role: user.role === 'analyst' ? 'analyst' : 'administrator',
        updatedAt: user.updatedAt || new Date().toISOString(),
      }));
    }
    if (parsed?.username) {
      return [{
        id: 'default',
        username: parsed.username,
        password: parsed.password || 'admin',
        roleName: 'Administrator',
        role: 'administrator',
        updatedAt: new Date().toISOString(),
        isSystem: true,
      }];
    }
  } catch (e) {
    console.error(e);
  }

  return [...DEFAULT_ADMINS];
};

export const saveAdministrators = (admins) => {
  localStorage.setItem(CREDS_KEY, JSON.stringify(admins));
};

export const isValidCredentials = (username, password) => {
  return loadAdministrators().some(
    (admin) => admin.username === username && admin.password === password,
  );
};

const readAuthPayload = () => {
  const fromStorage = localStorage.getItem(AUTH_KEY) || sessionStorage.getItem(AUTH_KEY);
  if (!fromStorage) return null;
  try {
    return JSON.parse(fromStorage);
  } catch {
    return null;
  }
};

export const setLoggedIn = (username, rememberMe = false) => {
  const user = loadAdministrators().find((admin) => admin.username === username);
  const payload = {
    username,
    role: user?.role === 'analyst' ? 'analyst' : 'administrator',
    loggedAt: Date.now(),
  };
  if (rememberMe) {
    localStorage.setItem(AUTH_KEY, JSON.stringify(payload));
  } else {
    sessionStorage.setItem(AUTH_KEY, JSON.stringify(payload));
  }
  // Clear legacy UI role-override key if present.
  localStorage.removeItem('rice_monitoring_active_role');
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

  const stored = loadAdministrators().find((admin) => admin.username === data.username);
  // Prefer the account record; fall back to the login session payload.
  const role = (stored?.role ?? data.role) === 'analyst' ? 'analyst' : 'administrator';

  return {
    username: data.username,
    role,
    roleName: stored?.roleName || (role === 'analyst' ? 'Analyst' : 'Administrator'),
  };
};

export const logout = () => {
  localStorage.removeItem(AUTH_KEY);
  sessionStorage.removeItem(AUTH_KEY);
  localStorage.removeItem('rice_monitoring_active_role');
};
