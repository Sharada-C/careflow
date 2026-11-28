import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis, Legend } from "recharts";
import { Loading, PageHead, Problem } from "../components/ui.jsx";
import { percent } from "../format.js";
import { useApi } from "../hooks.js";

const STATUSES = [["OCCUPIED", "In use"], ["AVAILABLE", "Free"], ["RESERVED", "Reserved"], ["MAINTENANCE", "Out of service"]];

function Forecast() {
  const f = useApi("/api/predictions/bed-demand?days=7");
  if (f.loading) return <Loading what="the forecast" />;
  if (f.error) return <Problem error={f.error} onRetry={f.reload} />;
  const total = f.data.hospital_total.map((d) => ({
    day: d.date.slice(5), demand: d.expected_bed_demand, beds: d.beds_in_service,
  }));
  const short = f.data.departments
    .map((d) => ({ name: d.department, worst: Math.max(...d.days.map((x) => x.potential_shortage)) }))
    .filter((d) => d.worst > 0);
  return (
    <>
      <p className="muted small" style={{ marginBottom: "0.75rem" }}>
        Model: {f.data.model.algorithm.replaceAll("_", " ")}. {f.data.note}
      </p>
      <div className="panel chart">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={total}>
            <CartesianGrid stroke="#e3eae8" vertical={false} />
            <XAxis dataKey="day" tickLine={false} />
            <YAxis width={44} tickLine={false} axisLine={false} domain={[0, "auto"]} />
            <Tooltip />
            <Legend />
            <Line dataKey="demand" name="Expected demand" stroke="#0a6c74" strokeWidth={2.5} />
            <Line dataKey="beds" name="Beds in service" stroke="#9aa9a6" strokeDasharray="5 4" dot={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <p className="small" style={{ marginTop: "0.75rem" }}>
        {short.length
          ? `Possible shortage in the next 7 days: ${short.map((d) => `${d.name} (up to ${d.worst} beds short)`).join(", ")}.`
          : "No department is expected to run out of beds in the next 7 days."}
      </p>
    </>
  );
}

export default function Beds() {
  const depts = useApi("/api/departments");
  const beds = useApi("/api/beds?size=200");
  const loading = (depts.loading || beds.loading) && !beds.data;
  const grouped = {};
  for (const b of beds.data?.items || []) (grouped[b.department_id] ||= []).push(b);

  return (
    <>
      <PageHead title="Beds">Every bed in the hospital, grouped by ward. Hover a bed for its number.</PageHead>
      <Problem error={depts.error || beds.error} onRetry={beds.reload} />
      {loading && <Loading what="beds" />}
      {beds.data && (
        <div className="panel">
          <div className="legend">
            {STATUSES.map(([key, label]) => <span key={key}><span className={`bed ${key}`} />{label}</span>)}
          </div>
          {(depts.data || []).filter((d) => grouped[d.id]).map((d) => {
            const list = grouped[d.id];
            const usable = list.filter((b) => b.status !== "MAINTENANCE").length;
            const used = list.filter((b) => b.status === "OCCUPIED").length;
            return (
              <div className="ward" key={d.id}>
                <div className="ward-head">
                  <h3>{d.name}</h3>
                  <span className="small muted">{used} of {usable} in use · {percent(usable ? (used / usable) * 100 : null)}</span>
                </div>
                <div className="bedgrid">
                  {list.map((b) => <span key={b.id} className={`bed ${b.status}`} title={`${b.bed_number} · ${b.bed_type.toLowerCase()} · ${b.status.toLowerCase()}`} />)}
                </div>
              </div>
            );
          })}
        </div>
      )}
      <section className="section">
        <h2>Expected bed demand, next 7 days</h2>
        <Forecast />
      </section>
    </>
  );
}
