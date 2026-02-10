/**
 * Simple auth utility for login/remember-me.
 * Uses localStorage for "remember me" (30 days).
 * No backend auth API - credentials validated client-side for demo.
 */

const AUTH_KEY = 'rice_monitoring_auth';
const REMEMBER_DAYS = 30;

export const isValidCredentials = (username, password) => {
  // Demo: accept admin/admin. Replace with API call when backend auth exists.
  return username === 'admin' && password === 'admin';
};

export const setLoggedIn = (username, rememberMe = false) => {
  const payload = {
    username,
    loggedAt: Date.now(),
  };
  if (rememberMe) {
    localStorage.setItem(AUTH_KEY, JSON.stringify(payload));
  } else {
    sessionStorage.setItem(AUTH_KEY, JSON.stringify(payload));
  }
};

export const isLoggedIn = () => {
  const fromStorage = localStorage.getItem(AUTH_KEY) || sessionStorage.getItem(AUTH_KEY);
  if (!fromStorage) return false;

  try {
    const data = JSON.parse(fromStorage);
    const ageMs = Date.now() - (data.loggedAt || 0);
    const maxAgeMs = REMEMBER_DAYS * 24 * 60 * 60 * 1000;

    if (ageMs > maxAgeMs) {
      logout();
      return false;
    }
    return true;
  } catch {
    return false;
  }
};

export const logout = () => {
  localStorage.removeItem(AUTH_KEY);
  sessionStorage.removeItem(AUTH_KEY);
};
