const TOKEN_KEY = 'klh_access_token';
const LEGACY_REFRESH_KEY = 'klh_refresh_token';
const USER_KEY = 'klh_user';

let refreshPromise = null;
const authExpiredListeners = new Set();

export function onAuthExpired(listener) {
  authExpiredListeners.add(listener);
  return () => authExpiredListeners.delete(listener);
}

function notifyAuthExpired(reason = 'Your session expired. Please sign in again.') {
  clearAuth();
  for (const listener of authExpiredListeners) {
    try {
      listener(reason);
    } catch {
      // ignore listener errors
    }
  }
}

export function getAuth() {
  try {
    const accessToken = localStorage.getItem(TOKEN_KEY) || '';
    const userRaw = localStorage.getItem(USER_KEY);
    const user = userRaw ? JSON.parse(userRaw) : null;
    return { accessToken, user };
  } catch {
    return { accessToken: '', user: null };
  }
}

export function setAuth(data) {
  if (data?.access_token) {
    localStorage.setItem(TOKEN_KEY, data.access_token);
  }
  // Never store refresh tokens in localStorage; the backend sets an HttpOnly cookie.
  localStorage.removeItem(LEGACY_REFRESH_KEY);
  if (data?.user) {
    localStorage.setItem(USER_KEY, JSON.stringify(data.user));
  }
}

export function setStoredUser(user) {
  if (user) {
    localStorage.setItem(USER_KEY, JSON.stringify(user));
  } else {
    localStorage.removeItem(USER_KEY);
  }
}

export function clearAuth() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(LEGACY_REFRESH_KEY);
  localStorage.removeItem(USER_KEY);
}

function parseJwtExp(token) {
  try {
    const parts = String(token || '').split('.');
    if (parts.length !== 3) return null;
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    const padded = base64 + '='.repeat((4 - (base64.length % 4)) % 4);
    const payload = JSON.parse(atob(padded));
    return typeof payload?.exp === 'number' ? payload.exp : null;
  } catch {
    return null;
  }
}

function isTokenExpiringSoon(token, bufferSeconds = 10) {
  if (!token) return true;
  const exp = parseJwtExp(token);
  if (!exp) return false;
  return Date.now() / 1000 >= exp - bufferSeconds;
}

export function extractErrorMessage(json, status) {
  if (!json) return `Request failed (HTTP ${status})`;
  if (typeof json.detail === 'string' && json.detail.trim()) return json.detail;
  if (Array.isArray(json.detail) && json.detail.length > 0) {
    return json.detail
      .map((item) => item?.msg || item?.message || JSON.stringify(item))
      .join('; ');
  }
  if (typeof json.message === 'string' && json.message.trim()) return json.message;
  return `Request failed (HTTP ${status})`;
}

async function parseResponseBody(resp) {
  if (resp.status === 204) return null;
  const text = await resp.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return { detail: text };
  }
}

export function refreshSession() {
  if (refreshPromise) return refreshPromise;
  refreshPromise = (async () => {
    try {
      const resp = await fetch('/api/auth/refresh', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      if (!resp.ok) {
        return false;
      }
      const data = await resp.json();
      if (!data?.access_token) {
        return false;
      }
      setAuth(data);
      return true;
    } catch {
      return false;
    } finally {
      refreshPromise = null;
    }
  })();
  return refreshPromise;
}

export async function logoutRequest() {
  try {
    await fetch('/api/auth/logout', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
  } catch {
    // Always clear local state even if backend is unreachable
  } finally {
    clearAuth();
  }
}

function isAuthBypassPath(path) {
  return (
    path.includes('/api/auth/login') ||
    path.includes('/api/auth/refresh') ||
    path.includes('/api/auth/logout')
  );
}

export async function apiFetch(path, options = {}, retry = true) {
  const bypassAuth = isAuthBypassPath(path);
  let { accessToken } = getAuth();

  // Proactive single-flight refresh before firing a doomed request with an expired token
  if (!bypassAuth && retry && accessToken && isTokenExpiringSoon(accessToken)) {
    const refreshed = await refreshSession();
    if (refreshed) {
      accessToken = getAuth().accessToken;
    }
  }

  const headers = new Headers(options.headers || {});
  if (!bypassAuth && accessToken) {
    headers.set('Authorization', `Bearer ${accessToken}`);
  }
  const isFormData = options.body instanceof FormData;
  if (options.body && !isFormData && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  const resp = await fetch(path, {
    ...options,
    headers,
    credentials: 'same-origin',
  });

  if (resp.status === 401 && retry && !bypassAuth) {
    const refreshed = await refreshSession();
    if (refreshed) {
      return apiFetch(path, options, false);
    }
    notifyAuthExpired('Your session expired. Please sign in again.');
  }

  const json = await parseResponseBody(resp);
  if (!resp.ok) {
    const err = new Error(extractErrorMessage(json, resp.status));
    err.status = resp.status;
    err.payload = json;
    throw err;
  }
  return json;
}
