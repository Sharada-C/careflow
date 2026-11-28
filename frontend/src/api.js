const KEY = "careflow.token";

export class ApiError extends Error {
  constructor(status, detail) {
    super(detail);
    this.status = status;
  }
}

export const getToken = () => {
  try { return sessionStorage.getItem(KEY); } catch { return null; }
};
export const setToken = (token) => {
  try {
    if (token) sessionStorage.setItem(KEY, token);
    else sessionStorage.removeItem(KEY);
  } catch { /* storage blocked: the session just will not survive a reload */ }
};

/** Turn FastAPI's error body (string or validation list) into one readable sentence. */
export function describeError(body, status) {
  const detail = body && body.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length) {
    return detail.map((d) => `${(d.loc || []).slice(1).join(".") || "input"}: ${d.msg}`).join("; ");
  }
  if (status === 403) return "Your role does not have access to this.";
  if (status === 401) return "Your session has ended. Sign in again.";
  return "Something went wrong. Try again.";
}

export async function api(path, { method = "GET", body, form, signal } = {}) {
  const headers = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload;
  if (form) payload = form;
  else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, { method, headers, body: payload, signal });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError(0, "Cannot reach the server. Check that the backend is running.");
  }
  let data = null;
  try { data = await response.json(); } catch { /* empty body */ }
  if (!response.ok) {
    if (response.status === 401 && token) window.dispatchEvent(new Event("careflow:unauthorized"));
    throw new ApiError(response.status, describeError(data, response.status));
  }
  return data;
}

export async function login(email, password) {
  const form = new URLSearchParams({ username: email, password });
  const response = await fetch("/api/auth/login", { method: "POST", body: form });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(response.status, describeError(data, response.status));
  return data.access_token;
}
