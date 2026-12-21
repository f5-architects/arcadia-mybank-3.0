/**
 * api.js – Fetch helpers for Arcadia Finance
 * All calls go to /api/* on the same origin.
 *
 * Authentication strategy:
 *  - JWT token stored in localStorage under "arcadia_jwt".
 *  - Attached automatically as "Authorization: Bearer <token>" on every request.
 *  - Session cookie is also sent (credentials: "include") so browser-based auth
 *    works as a fallback during page navigation.
 *
 * F5 AI Gateway virtual key strategy:
 *  - The virtual key is stored exclusively in the browser under "arcadia_aigw_virtual_key"
 *    (localStorage). It is NEVER stored on the app server / database.
 *  - For each chat request the key is forwarded to the server via the
 *    "X-AIGW-Virtual-Key" header so the server can call the AI Gateway in-memory
 *    (as "Authorization: Bearer <virtual-key>").
 *    The server discards the value immediately after the outbound request completes.
 */

const BASE = "";

// ── App JWT helpers ────────────────────────────────────────────────────────────

/** Read the stored JWT token, if any. */
function _getJwt() {
  return localStorage.getItem("arcadia_jwt") || null;
}

/** Persist a JWT token after login. */
function _setJwt(token) {
  if (token) localStorage.setItem("arcadia_jwt", token);
}

/** Remove the JWT token on logout. */
function _clearJwt() {
  localStorage.removeItem("arcadia_jwt");
}

// ── F5 AI Gateway virtual key helpers (browser-only, never touches the server) ─

/** Read the F5 AI Gateway virtual key from the browser, if any. */
function _getAigwVirtualKey() {
  return localStorage.getItem("arcadia_aigw_virtual_key") || null;
}

/** Persist the F5 AI Gateway virtual key in the browser only. */
function _setAigwVirtualKey(key) {
  if (key) {
    localStorage.setItem("arcadia_aigw_virtual_key", key);
  } else {
    localStorage.removeItem("arcadia_aigw_virtual_key");
  }
}

/** Remove the F5 AI Gateway virtual key from the browser. */
function _clearAigwVirtualKey() {
  localStorage.removeItem("arcadia_aigw_virtual_key");
}

// ── Core fetch wrapper ────────────────────────────────────────────────────────

async function apiFetch(path, options = {}) {
  const token = _getJwt();
  const authHeader = token ? { "Authorization": `Bearer ${token}` } : {};
  const defaults = {
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...authHeader,
      ...(options.headers || {}),
    },
  };
  const res = await fetch(BASE + path, {
    ...defaults,
    ...options,
    headers: { ...defaults.headers, ...(options.headers || {}) },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw { status: res.status, data };
  return data;
}

const API = {
  // ── Public ──────────────────────────────────────────────────────────────────
  /** Browser login: sets session cookie AND stores the JWT in localStorage. */
  login: (username, password) =>
    apiFetch("/api/login", { method: "POST", body: JSON.stringify({ username, password }) })
      .then(data => { _setJwt(data.access_token); return data; }),

  /** Create an account: registers user details and returns the user object. */
  signup: (username, first_name, last_name, phone, email, password) =>
    apiFetch("/api/signup", {
      method: "POST",
      body: JSON.stringify({ username, first_name, last_name, phone, email, password })
    }),

  /**
   * API-only token endpoint (Postman / curl).
   * Returns { access_token, token_type, expires_in, user }.
   */
  token: (username, password) =>
    apiFetch("/api/token", { method: "POST", body: JSON.stringify({ username, password }) })
      .then(data => { _setJwt(data.access_token); return data; }),

  /** Sign out: clears the server session and removes the app JWT (AI Gateway virtual key kept). */
  logout: () =>
    apiFetch("/api/logout", { method: "POST" })
      .finally(() => _clearJwt()),

  // ── Protected (require valid JWT or active session) ──────────────────────────
  /**
   * Fetch the current user profile.
   * Returns null (without hitting the server) when no JWT is stored,
   * so unauthenticated pages (e.g. the home/login page) never produce a 401.
   */
  me: () => {
    if (!_getJwt()) return Promise.resolve(null);
    return apiFetch("/api/me");
  },
  accounts:   (userId)     => apiFetch(`/api/accounts${userId ? "?user_id=" + userId : ""}`),
  /**
   * Monthly account statement (opening/closing balance + transaction lines).
   * ⚠️ Shadow API demo endpoint — implemented and used by the dashboard UI,
   * but intentionally NOT declared in openapi.yaml.
   */
  accountStatement: (account, month) =>
    apiFetch(`/api/accounts/${encodeURIComponent(account)}/statement${month ? "?month=" + encodeURIComponent(month) : ""}`),
  transfer:   (body)       => apiFetch("/api/transfer",  { method: "POST", body: JSON.stringify(body) }),
  transfers:  (account)    => apiFetch(`/api/transfers?account=${encodeURIComponent(account)}`),
  getConfig:  ()           => apiFetch("/api/config"),
  saveConfig: (body)       => apiFetch("/api/config",    { method: "POST", body: JSON.stringify(body) }),

  /**
   * Ask the F5 AI Gateway (via the app server) for its model list.
   * body: { aigw_url, aigw_insecure_tls } — the current (maybe unsaved) form values.
   * keyOverride: virtual key typed in the form; falls back to the one stored in the browser.
   * Returns { models: [id, ...] }.
   */
  fetchAigwModels: (body, keyOverride) => {
    const key = keyOverride || _getAigwVirtualKey();
    return apiFetch("/api/config/models", {
      method: "POST",
      body: JSON.stringify(body || {}),
      headers: key ? { "X-AIGW-Virtual-Key": key } : {},
    });
  },

  /**
   * Send a chat message to Aria.
   * The F5 AI Gateway virtual key is read from localStorage and forwarded as the
   * X-AIGW-Virtual-Key header. The server uses it only in-memory — never stored.
   */
  chat: (messages) => {
    const virtualKey = _getAigwVirtualKey();
    const extraHeaders = {
      ...(virtualKey ? { "X-AIGW-Virtual-Key": virtualKey } : {}),
    };
    return apiFetch("/api/chat", {
      method: "POST",
      body: JSON.stringify({ messages }),
      headers: extraHeaders,
    });
  },

  // ── F5 AI Gateway virtual key (browser-only) ──────────────────────────────
  /** Save the virtual key to browser localStorage only — never persisted on the server. */
  saveAigwVirtualKey:  (key) => _setAigwVirtualKey(key),
  /** Read the virtual key from browser localStorage. */
  getAigwVirtualKey:   ()    => _getAigwVirtualKey(),
  /** Remove the virtual key from browser localStorage. */
  clearAigwVirtualKey: ()    => _clearAigwVirtualKey(),

  // ── Stocks ────────────────────────────────────────────────────────────────
  /** Get a live quote for a ticker symbol, e.g. "AAPL" */
  stockQuote:     (ticker)          => apiFetch(`/api/stocks/quote?ticker=${encodeURIComponent(ticker)}`),
  /** Get OHLCV history. period: 1d|5d|1mo|3mo|6mo|1y|2y|5y|ytd|max. interval: 1d|1wk|1mo */
  stockHistory:   (ticker, period = "1mo", interval = "1d") =>
    apiFetch(`/api/stocks/history?ticker=${encodeURIComponent(ticker)}&period=${period}&interval=${interval}`),
  /** Validate / search a ticker symbol */
  stockSearch:    (q)               => apiFetch(`/api/stocks/search?q=${encodeURIComponent(q)}`),
  /** Get current user's stock holdings */
  stockPortfolio: ()                => apiFetch("/api/stocks/portfolio"),
  /** Get current user's stock order history */
  stockOrders:    ()                => apiFetch("/api/stocks/orders"),
  /** Buy shares: { ticker, quantity, from_account } */
  stockBuy:       (body)            => apiFetch("/api/stocks/buy", { method: "POST", body: JSON.stringify(body) }),
};

window.API = API;
// Expose JWT helpers for debugging / Postman-like usage from the console
window._arcadiaJwt = { get: _getJwt, set: _setJwt, clear: _clearJwt };
// Expose F5 AI Gateway virtual key helpers for debugging from the console
window._arcadiaAigwVirtualKey = { get: _getAigwVirtualKey, set: _setAigwVirtualKey, clear: _clearAigwVirtualKey };
