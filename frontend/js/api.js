/**
 * Clean REST + WebSocket API wrapper for VideoPlayTool Linux.
 */

export function getAuthToken() {
  return localStorage.getItem("vpt_token") || "";
}

export function setAuthToken(token) {
  if (token) {
    localStorage.setItem("vpt_token", token);
  } else {
    localStorage.removeItem("vpt_token");
  }
}

export function wsOrigin() {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}`;
}

export function authWsUrl(url) {
  const token = getAuthToken();
  if (!token) return url;
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}token=${encodeURIComponent(token)}`;
}

export async function apiJson(path, options = {}) {
  const token = getAuthToken();
  const authHeaders = token ? { Authorization: `Bearer ${token}` } : {};
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...authHeaders, ...(options.headers || {}) },
    ...options,
  });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { raw: text };
  }
  if (!res.ok) {
    if (res.status === 401 && path !== "/api/auth/login") {
      setAuthToken("");
      window.dispatchEvent(new CustomEvent("vpt-auth-required"));
    }
    const detail = data?.detail || data?.error || res.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

export const api = {
  health: () => apiJson("/api/health"),
  authStatus: () => apiJson("/api/auth/status"),
  login: (username, password) =>
    apiJson("/api/auth/login", { method: "POST", body: JSON.stringify({ username, password }) }),
  logout: () => apiJson("/api/auth/logout", { method: "POST" }),
  me: () => apiJson("/api/auth/me"),
  updateMe: (body) => apiJson("/api/auth/me", { method: "PUT", body: JSON.stringify(body) }),
  listUsers: () => apiJson("/api/auth/users"),
  createUser: (body) => apiJson("/api/auth/users", { method: "POST", body: JSON.stringify(body) }),
  updateUser: (username, body) =>
    apiJson(`/api/auth/users/${encodeURIComponent(username)}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteUser: (username) => apiJson(`/api/auth/users/${encodeURIComponent(username)}`, { method: "DELETE" }),
  getAuditLogs: (limit = 100) => apiJson(`/api/auth/audit?limit=${limit}`),

  listDevices: () => apiJson("/api/devices"),
  addDevice: (body) => apiJson("/api/devices", { method: "POST", body: JSON.stringify(body) }),
  updateDevice: (id, body) => apiJson(`/api/devices/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteDevice: (id) => apiJson(`/api/devices/${id}`, { method: "DELETE" }),
  connectDevice: (id) => apiJson(`/api/devices/${id}/connect`, { method: "POST" }),
  disconnectDevice: (id) => apiJson(`/api/devices/${id}/disconnect`, { method: "POST" }),
  discoverLan: (timeout = 2.5) => apiJson(`/api/devices/discover?timeout=${timeout}`, { method: "POST" }),

  startRecord: (deviceId, channel) =>
    apiJson(`/api/live/${deviceId}/${channel}/record/start`, { method: "POST" }),
  stopRecord: (deviceId, channel) =>
    apiJson(`/api/live/${deviceId}/${channel}/record/stop`, { method: "POST" }),

  searchFiles: (deviceId, channel, startTime, endTime) => {
    const q = new URLSearchParams({ channel, start_time: startTime, end_time: endTime });
    return apiJson(`/api/playback/${deviceId}/files?${q.toString()}`);
  },

  sendPtz: (deviceId, channel, body) =>
    apiJson(`/api/ptz/${deviceId}/${channel}`, { method: "POST", body: JSON.stringify(body) }),

  listConfigSections: () => apiJson("/api/config/sections"),
  getSystemOverview: (deviceId) => apiJson(`/api/config/${deviceId}/system`),
  getUsers: (deviceId) => apiJson(`/api/config/${deviceId}/users`),
  getConfigSection: (deviceId, section) =>
    apiJson(`/api/config/${deviceId}/section/${encodeURIComponent(section)}`),
  setConfigSection: (deviceId, section, value) =>
    apiJson(`/api/config/${deviceId}/section/${encodeURIComponent(section)}`, {
      method: "PUT",
      body: JSON.stringify({ value }),
    }),
  rebootDevice: (deviceId) => apiJson(`/api/config/${deviceId}/reboot`, { method: "POST" }),

  testBridge: () =>
    apiJson("/Cmd-WebLocalCtrl", {
      method: "POST",
      body: JSON.stringify({ MainType: 1, SubType: 0, WebStyle: "general" }),
    }),
};
