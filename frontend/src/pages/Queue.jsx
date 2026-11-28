import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../auth.jsx";
import { Loading, PageHead, Priority, Problem } from "../components/ui.jsx";
import { api } from "../api.js";
import { clock, since } from "../format.js";
import { useApi } from "../hooks.js";

const PRIORITIES = ["LOW", "NORMAL", "HIGH", "EMERGENCY"];

export default function Queue() {
  const { user } = useAuth();
  const canEdit = user.role === "ADMIN" || user.role === "STAFF";
  const [params, setParams] = useSearchParams();
  const departments = useApi("/api/departments");
  const dept = params.get("dept") || (departments.data?.[0] && String(departments.data[0].id));
  const queue = useApi(dept ? `/api/queue/${dept}` : null, { every: 20000 });
  const [predicted, setPredicted] = useState({});
  const [actionError, setActionError] = useState(null);

  useEffect(() => { setPredicted({}); setActionError(null); }, [dept]);

  async function predict(patientId) {
    setActionError(null);
    try {
      const r = await api("/api/predictions/wait-time", { method: "POST", body: { patient_id: patientId } });
      setPredicted((p) => ({ ...p, [patientId]: r.predicted_wait_minutes }));
    } catch (e) { setActionError(e); }
  }

  async function changePriority(patientId, priority) {
    setActionError(null);
    try {
      await api(`/api/queue/${dept}/patients/${patientId}`, { method: "PUT", body: { priority } });
      queue.reload();
    } catch (e) { setActionError(e); }
  }

  const q = queue.data;
  return (
    <>
      <PageHead title="Queues"
        actions={
          <label>Department
            <select value={dept || ""} onChange={(e) => setParams({ dept: e.target.value })}>
              {departments.data?.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </select>
          </label>}>
        Patients waiting for a doctor, in the order they will be seen: highest priority first, then arrival time.
      </PageHead>
      <Problem error={departments.error || queue.error} onRetry={queue.reload} />
      <Problem error={actionError} />
      {queue.loading && !q && <Loading what="the queue" />}
      {q && (
        <>
          <div className="kpis" style={{ marginBottom: "1.25rem" }}>
            <div className="kpi"><b>{q.length}</b><span>waiting</span></div>
            <div className="kpi"><b>{q.doctors_on_duty}</b><span>doctors on duty</span></div>
            <div className="kpi"><b>{q.avg_consult_minutes} min</b><span>assumed per consultation</span></div>
          </div>
          {q.entries.length === 0 ? (
            <p className="empty">No one is waiting in {q.department_name}.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>#</th><th>Patient</th><th>Priority</th><th>Arrived</th><th>Waiting</th>
                      <th className="right">Rule-of-thumb wait</th><th className="right">Model prediction</th></tr>
                </thead>
                <tbody>
                  {q.entries.map((e) => (
                    <tr key={e.queue_entry_id}>
                      <td>{e.position}</td>
                      <td><Link to={`/patients/${e.patient_id}`}>{e.patient_name}</Link>
                        <div className="muted small">{e.medical_record_number}</div></td>
                      <td>
                        {canEdit ? (
                          <select aria-label={`Priority for ${e.patient_name}`} value={e.priority}
                                  onChange={(ev) => changePriority(e.patient_id, ev.target.value)}>
                            {PRIORITIES.map((p) => <option key={p}>{p}</option>)}
                          </select>
                        ) : <Priority level={e.priority} />}
                      </td>
                      <td>{clock(e.arrival_time)}</td>
                      <td>{since(e.arrival_time)}</td>
                      <td className="right">{e.estimated_wait_minutes ?? "n/a"} min</td>
                      <td className="right">
                        {predicted[e.patient_id] !== undefined
                          ? `${Math.round(predicted[e.patient_id])} min`
                          : <button className="quiet" onClick={() => predict(e.patient_id)}>Predict</button>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </>
  );
}
