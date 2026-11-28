export const minutes = (value) =>
  value === null || value === undefined ? "n/a" : `${Math.round(value)} min`;

export const percent = (value) =>
  value === null || value === undefined ? "n/a" : `${Math.round(value)}%`;

export const clock = (iso) =>
  iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";

export const dateTime = (iso) =>
  iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";

export function since(iso, now = Date.now()) {
  if (!iso) return "";
  const mins = Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000));
  if (mins < 60) return `${mins} min`;
  const h = Math.floor(mins / 60);
  return `${h} h ${mins % 60} min`;
}

export const isoDay = (date) => date.toISOString().slice(0, 10);

export function daysAgo(n, from = new Date()) {
  const d = new Date(from);
  d.setUTCDate(d.getUTCDate() - n);
  return isoDay(d);
}

export const words = (code) =>
  code ? code.charAt(0) + code.slice(1).toLowerCase().replaceAll("_", " ") : "";

export const SEVERITY_ORDER = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];
