import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../auth.jsx";
import { Loading, PageHead, Priority, Problem } from "../components/ui.jsx";
import { api } from "../api.js";
import { clock, since, words } from "../format.js";
import { PRIORITIES, STAFF, queueAddPayload, queueRowActions } from "../flow.js";
import { useAction, useApi } from "../hooks.js";

const VIEWS = [
  { id: "WAITING", label: "Waiting" },
  { id: "IN_CONSULTATION", label: "In consultation" },
];

function AssignInline({ doctors, pending, onAssign, onCancel }) {
  const [doctor, setDoctor] = useState("");
  const list = doctors || [];
  const chosen = doctor || String(list[0]?.id ?? "");
  if (list.length === 0) {
    return <span className="muted small">No doctors in this department. <button className="quiet" onClick={onCancel}>Close</button></span>;
  }
  return (
    <span className="stepform">
      <select aria-label="Doctor" value={chosen} onChange={(e) => setDoctor(e.target.value)}>
        {list.map((d) => (
          <option key={d.id} value={d.id}>
            {d.name}{d.availability_status !== "AVAILABLE" ? ` (${words(d.availability_status)})` : ""}
          </option>
        ))}
      </select>
      <button disabled={pending} onClick={() => onAssign(chosen)}>Assign</button>
      <button className="quiet" disabled={pending} onClick={onCancel}>Cancel</button>
    </span>
  );
}

function AddPatient({ departmentName, pending, onAdd }) {
  const [text, setText] = useState("");
  const [priority, setPriority] = useState("NORMAL");
  const term = text.trim();
  const found = useApi(term.length >= 2 ? `/api/patients?size=8&q=${encodeURIComponent(term)}` : null);
  const items = (found.data?.items || []).filter((p) => p.is_active);
  return (
    <section className="panel next-step" aria-labelledby="add-to-queue-title">
      <h2 id="add-to-queue-title">Add a patient to the {departmentName} queue</h2>
      <p className="muted small">
        The patient must already be triaged. Anyone else is refused with the reason; open their page to take
        the earlier steps first.
      </p>
      <div className="stepform">
        <label>Find patient
          <input type="search" value={text} maxLength={80} onChange={(e) => setText(e.target.value)}
                 placeholder="Name, record number or phone" />
        </label>
        <label>Priority
          <select value={priority} onChange={(e) => setPriority(e.target.value)}>
            {PRIORITIES.map((p) => <option key={p} value={p}>{words(p)}</option>)}
          </select>
        </label>
      </div>
      <Problem error={found.error} onRetry={found.reload} />
      {term.length >= 2 && found.data && items.length === 0 && <p className="muted small">No matching patients.</p>}
      {items.length > 0 && (
        <ul className="plain">
          {items.map((p) => (
            <li key={p.id} className="row">
              <span><Link to={`/patients/${p.id}`}>{p.first_name} {p.last_name}</Link>
                {" "}<span className="muted small">{p.medical_record_number}</span></span>
              <button disabled={pending} onClick={() => onAdd(p, priority)}
                      aria-label={`Add ${p.first_name} ${p.last_name} to the queue`}>Add to queue</button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export default function Queue() {
  const { user } = useAuth();
  const canEdit = STAFF.includes(user.role);
  const [params, setParams] = useSearchParams();
  const departments = useApi("/api/departments");
  const dept = params.get("dept") || (departments.data?.[0] && String(departments.data[0].id));
  const view = params.get("view") === "IN_CONSULTATION" ? "IN_CONSULTATION" : "WAITING";
  const queue = useApi(dept ? `/api/queue/${dept}?status=${view}` : null, { every: 20000 });
  const doctors = useApi(dept ? `/api/doctors?department_id=${dept}&size=100` : null);
  const [predicted, setPredicted] = useState({});
  const [actionError, setActionError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [assigning, setAssigning] = useState(null);
  const [confirming, setConfirming] = useState(null);
  const [adding, setAdding] = useState(false);
  const { run, pending, error, clearError } = useAction();

  useEffect(() => {
    setPredicted({}); setActionError(null); setNotice(null); setAssigning(null); setConfirming(null);
    clearError();
  }, [dept, view]); // eslint-disable-line react-hooks/exhaustive-deps

  const setQuery = (next) => setParams({ ...(dept ? { dept } : {}), view, ...next });
  const doctorName = (id) => doctors.data?.items?.find((d) => d.id === id)?.name ?? `Doctor ${id}`;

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
    } catch (e) { setActionError(e); queue.reload(); }
  }

  async function perform(entry, body, message) {
    setNotice(null);
    const result = await run(() => api(`/api/queue/${dept}/patients/${entry.patient_id}`, { method: "PUT", body }));
    if (result.ok) {
      setAssigning(null); setConfirming(null);
      setNotice(`${entry.patient_name}: ${message}`);
      queue.reload();
    } else if (result.error) {
      queue.reload(); // the row may have changed under us (someone else moved the patient)
    }
  }

  async function addToQueue(patient, priority) {
    setNotice(null);
    const result = await run(() => api(`/api/queue/${dept}/patients`, { method: "POST", body: queueAddPayload(patient.id, priority) }));
    if (result.ok) {
      setNotice(`${patient.first_name} ${patient.last_name} added, position ${result.data.position}.`);
      queue.reload();
    }
  }

  function start(entry, action) {
    if (action.confirm) { setAssigning(null); setConfirming(`${entry.queue_entry_id}:${action.id}`); }
    else if (action.kind === "assign") { setConfirming(null); setAssigning(entry.queue_entry_id); }
    else perform(entry, { status: action.status }, action.id === "start" ? "consultation started." : "consultation finished.");
  }

  const q = queue.data;
  const departmentName = q?.department_name ?? departments.data?.find((d) => String(d.id) === dept)?.name ?? "";
  const showActions = q && q.entries.some((e) => queueRowActions({ entry: e, role: user.role }).length > 0);
  return (
    <>
      <PageHead title="Queues"
        actions={
          <label>Department
            <select value={dept || ""} onChange={(e) => setParams({ dept: e.target.value, view })}>
              {departments.data?.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </select>
          </label>}>
        Patients in the order they will be seen: highest priority first, then arrival time.
      </PageHead>
      <div className="tabs" role="group" aria-label="Queue view">
        {VIEWS.map((v) => (
          <button key={v.id} aria-pressed={view === v.id} onClick={() => setQuery({ view: v.id })}>{v.label}</button>
        ))}
        {canEdit && dept && (
          <button className="quiet" style={{ marginLeft: "auto" }} aria-expanded={adding} onClick={() => setAdding(!adding)}>
            Add patient…
          </button>
        )}
      </div>
      <Problem error={departments.error || queue.error} onRetry={queue.reload} />
      <Problem error={actionError || error} />
      {notice && <div className="notice" role="status">{notice}</div>}
      {adding && canEdit && dept && (
        <AddPatient departmentName={departmentName} pending={pending} onAdd={addToQueue} />
      )}
      {queue.loading && !q && <Loading what="the queue" />}
      {q && (
        <>
          <div className="kpis" style={{ marginBottom: "1.25rem" }}>
            <div className="kpi"><b>{q.length}</b><span>{view === "WAITING" ? "waiting" : "in consultation"}</span></div>
            <div className="kpi"><b>{q.doctors_on_duty}</b><span>doctors on duty</span></div>
            <div className="kpi"><b>{q.avg_consult_minutes} min</b><span>assumed per consultation</span></div>
          </div>
          {q.entries.length === 0 ? (
            <p className="empty">
              {view === "WAITING" ? `No one is waiting in ${q.department_name}.` : `No one is in consultation in ${q.department_name}.`}
            </p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>#</th><th>Patient</th><th>Priority</th><th>Doctor</th><th>Arrived</th><th>Waiting</th>
                      {view === "WAITING" && <><th className="right">Rule-of-thumb wait</th><th className="right">Model prediction</th></>}
                      {showActions && <th>Actions</th>}</tr>
                </thead>
                <tbody>
                  {q.entries.map((e) => {
                    const actions = queueRowActions({ entry: e, role: user.role });
                    return (
                      <tr key={e.queue_entry_id}>
                        <td>{e.position}</td>
                        <td><Link to={`/patients/${e.patient_id}`}>{e.patient_name}</Link>
                          <div className="muted small">{e.medical_record_number}</div></td>
                        <td>
                          {canEdit && e.status === "WAITING" ? (
                            <select aria-label={`Priority for ${e.patient_name}`} value={e.priority}
                                    onChange={(ev) => changePriority(e.patient_id, ev.target.value)}>
                              {PRIORITIES.map((p) => <option key={p}>{p}</option>)}
                            </select>
                          ) : <Priority level={e.priority} />}
                        </td>
                        <td>{e.doctor_id ? doctorName(e.doctor_id) : <span className="muted">Not assigned</span>}</td>
                        <td>{clock(e.arrival_time)}</td>
                        <td>{since(e.arrival_time)}</td>
                        {view === "WAITING" && (
                          <>
                            <td className="right">{e.estimated_wait_minutes ?? "n/a"} min</td>
                            <td className="right">
                              {predicted[e.patient_id] !== undefined
                                ? `${Math.round(predicted[e.patient_id])} min`
                                : <button className="quiet" onClick={() => predict(e.patient_id)}>Predict</button>}
                            </td>
                          </>
                        )}
                        {showActions && (
                          <td>
                            {assigning === e.queue_entry_id ? (
                              <AssignInline doctors={doctors.data?.items} pending={pending}
                                            onCancel={() => setAssigning(null)}
                                            onAssign={(id) => perform(e, { doctor_id: Number(id) }, "doctor assigned.")} />
                            ) : (
                              <span className="actions">
                                {actions.map((a) => (confirming === `${e.queue_entry_id}:${a.id}` ? (
                                  <span className="confirm" role="group" aria-label={`Confirm: ${a.label} for ${e.patient_name}`} key={a.id}>
                                    <span>{a.label}?</span>
                                    <button className="danger" disabled={pending}
                                            onClick={() => perform(e, { status: "LEFT" }, "recorded as left without being seen.")}>Yes, confirm</button>
                                    <button className="quiet" disabled={pending} onClick={() => setConfirming(null)}>Cancel</button>
                                  </span>
                                ) : (
                                  <button key={a.id} className={a.danger ? "quiet" : ""} disabled={pending}
                                          aria-label={`${a.label}: ${e.patient_name}`} onClick={() => start(e, a)}>{a.label}</button>
                                )))}
                              </span>
                            )}
                          </td>
                        )}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </>
  );
}
