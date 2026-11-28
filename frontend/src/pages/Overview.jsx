import { Link } from "react-router-dom";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis, Bar, BarChart } from "recharts";
import { useAuth } from "../auth.jsx";
import Board from "../components/Board.jsx";
import { Loading, PageHead, Problem, Severity } from "../components/ui.jsx";
import { daysAgo, minutes, percent, words } from "../format.js";
import { useApi } from "../hooks.js";

function AdminOverview() {
  const board = useApi("/api/bottlenecks", { every: 30000 });
  const hospital = useApi("/api/analytics/hospital");
  const range = `date_from=${daysAgo(6)}&date_to=${daysAgo(0)}`;
  const waits = useApi(`/api/analytics/waiting-times?${range}`);
  const volume = useApi(`/api/analytics/patient-volume?${range}`);
  const alerts = useApi("/api/alerts?status=ACTIVE&limit=5");

  const departments = board.data?.departments || [];
  const flagged = departments.filter((d) => d.detected);
  const h = hospital.data;

  return (
    <>
      <PageHead title="Overview"
        actions={<Link className="button" to="/assistant">Ask the assistant</Link>}>
        {board.data
          ? flagged.length
            ? `${flagged.length} of ${departments.length} departments are outside their normal range right now.`
            : "Every department is within its normal range right now."
          : "Live state of every department, refreshed every 30 seconds."}
      </PageHead>

      <Problem error={board.error} onRetry={board.reload} />
      {board.loading && !board.data && <Loading what="departments" />}
      {board.data && <Board departments={departments} />}

      {h && (
        <section className="section" aria-label="Today">
          <div className="kpis">
            <div className="kpi"><b>{h.arrivals}</b><span>arrivals today</span></div>
            <div className="kpi"><b>{minutes(h.avg_waiting_time_min)}</b><span>average wait</span></div>
            <div className="kpi"><b>{percent(h.bed_occupancy.occupancy_pct)}</b><span>beds occupied</span></div>
            <div className="kpi"><b>{h.admissions}</b><span>admitted</span></div>
            <div className="kpi"><b>{h.discharges}</b><span>discharged</span></div>
            <div className="kpi"><b>{h.left_without_being_seen}</b><span>left without being seen</span></div>
          </div>
        </section>
      )}
      <Problem error={hospital.error} />

      <section className="section two">
        <div>
          <h2>Average wait, last 7 days</h2>
          <div className="panel chart">
            {waits.data && (
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={waits.data.series.map((p) => ({ day: p.bucket.slice(5, 10), avg: p.avg_wait_min, p90: p.p90_wait_min }))}>
                  <CartesianGrid stroke="#e3eae8" vertical={false} />
                  <XAxis dataKey="day" tickLine={false} />
                  <YAxis unit=" min" width={64} tickLine={false} axisLine={false} />
                  <Tooltip formatter={(v) => (v == null ? "n/a" : `${Math.round(v)} min`)} />
                  <Line type="monotone" dataKey="avg" name="Average" stroke="#0a6c74" strokeWidth={2.5} dot={false} connectNulls />
                  <Line type="monotone" dataKey="p90" name="Slowest 10%" stroke="#c2501c" strokeWidth={2} strokeDasharray="5 4" dot={false} connectNulls />
                </LineChart>
              </ResponsiveContainer>
            )}
            {waits.loading && <Loading />}
            <Problem error={waits.error} />
          </div>
        </div>
        <div>
          <h2>Arrivals and discharges, last 7 days</h2>
          <div className="panel chart">
            {volume.data && (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={volume.data.series.map((p) => ({ day: p.bucket.slice(5, 10), arrivals: p.arrivals, discharges: p.discharges }))}>
                  <CartesianGrid stroke="#e3eae8" vertical={false} />
                  <XAxis dataKey="day" tickLine={false} />
                  <YAxis width={48} tickLine={false} axisLine={false} />
                  <Tooltip />
                  <Bar dataKey="arrivals" name="Arrivals" fill="#0a6c74" radius={[3, 3, 0, 0]} />
                  <Bar dataKey="discharges" name="Discharges" fill="#9bbcc0" radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            )}
            {volume.loading && <Loading />}
            <Problem error={volume.error} />
          </div>
        </div>
      </section>

      <section className="section">
        <h2>Open alerts</h2>
        <div className="panel">
          {alerts.data?.length === 0 && <p className="empty">No open alerts. Use Alerts to refresh them from live data.</p>}
          {alerts.data?.map((a) => (
            <div className="alert-row" key={a.id}>
              <Severity level={a.severity} />
              <div><strong>{words(a.type)}</strong><div className="meta">{a.message}</div></div>
              <Link to="/alerts">Open</Link>
            </div>
          ))}
          <Problem error={alerts.error} />
        </div>
      </section>
    </>
  );
}

function StaffOverview() {
  return (
    <>
      <PageHead title="Overview">Hospital-wide analytics are for administrators. Your tools are below.</PageHead>
      <div className="row">
        <Link className="button" to="/queue">Open queues</Link>
        <Link className="button" to="/beds">Check beds</Link>
        <Link className="button" to="/patients">Find a patient</Link>
      </div>
    </>
  );
}

export default function Overview() {
  const { user } = useAuth();
  return user.role === "ADMIN" ? <AdminOverview /> : <StaffOverview />;
}
