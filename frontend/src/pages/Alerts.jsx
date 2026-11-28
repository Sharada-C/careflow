import { useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { Loading, PageHead, Problem, Severity } from "../components/ui.jsx";
import { dateTime, words } from "../format.js";
import { useApi } from "../hooks.js";

const TABS = [["ACTIVE", "Active"], ["ACKNOWLEDGED", "Acknowledged"], ["RESOLVED", "Resolved"]];

export default function Alerts() {
  const { user } = useAuth();
  const isAdmin = user.role === "ADMIN";
  const [status, setStatus] = useState("ACTIVE");
  const alerts = useApi(`/api/alerts?status=${status}&limit=100`, { every: 30000 });
  const departments = useApi("/api/departments");
  const [error, setError] = useState(null);
  const [message, setMessage] = useState(null);
  const names = Object.fromEntries((departments.data || []).map((d) => [d.id, d.name]));

  async function run(call, done) {
    setError(null);
    setMessage(null);
    try {
      const result = await call();
      if (done) setMessage(done(result));
      alerts.reload();
    } catch (e) { setError(e); }
  }

  return (
    <>
      <PageHead title="Alerts"
        actions={isAdmin && (
          <button onClick={() => run(
            () => api("/api/alerts/refresh", { method: "POST" }),
            (r) => `Checked live data: ${r.created} new, ${r.updated} updated, ${r.resolved} cleared.`)}>
            Check live data now
          </button>)}>
        Raised when a department drifts away from its normal range. Cleared alerts close themselves when the problem goes away.
      </PageHead>
      <div className="tabs" role="group" aria-label="Alert status">
        {TABS.map(([key, label]) => (
          <button key={key} aria-pressed={status === key} onClick={() => setStatus(key)}>{label}</button>
        ))}
      </div>
      {message && <div className="notice" role="status">{message}</div>}
      <Problem error={error} />
      <Problem error={alerts.error} onRetry={alerts.reload} />
      {alerts.loading && !alerts.data && <Loading what="alerts" />}
      {alerts.data?.length === 0 && <p className="empty">No {status.toLowerCase()} alerts.</p>}
      {alerts.data?.length > 0 && (
        <div className="panel">
          {alerts.data.map((a) => (
            <div className="alert-row" key={a.id}>
              <Severity level={a.severity} />
              <div>
                <strong>{words(a.type)}</strong>
                <div>{a.message}</div>
                <div className="meta">{names[a.department_id] || "Hospital"} · raised {dateTime(a.created_at)}
                  {a.resolved_at && ` · resolved ${dateTime(a.resolved_at)}`}</div>
              </div>
              <div className="actions">
                {a.status === "ACTIVE" && (
                  <button className="quiet" onClick={() => run(() => api(`/api/alerts/${a.id}/acknowledge`, { method: "POST" }))}>Acknowledge</button>)}
                {isAdmin && a.status !== "RESOLVED" && (
                  <button className="quiet" onClick={() => run(() => api(`/api/alerts/${a.id}/resolve`, { method: "POST" }))}>Resolve</button>)}
              </div>
            </div>
          ))}
        </div>
      )}
    </>
  );
}
