import { useEffect, useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { words } from "../format.js";
import {
  BED_TYPES, PRIORITIES, admissionPayload, buildActions, eventPayload, latestDepartmentId, queueAddPayload,
} from "../flow.js";
import { useAction, useApi } from "../hooks.js";
import { Problem } from "./ui.jsx";

const FORMS = new Set(["queue", "assign", "admit"]);

function QueueForm({ pending, onSubmit }) {
  const departments = useApi("/api/departments");
  const [dept, setDept] = useState("");
  const [priority, setPriority] = useState("NORMAL");
  const list = (departments.data || []).filter((d) => d.active);
  const chosen = dept || String(list[0]?.id ?? "");
  return (
    <form className="stepform" onSubmit={(e) => {
      e.preventDefault();
      onSubmit({ departmentId: chosen, departmentName: list.find((d) => String(d.id) === chosen)?.name, priority });
    }}>
      <Problem error={departments.error} onRetry={departments.reload} />
      <label>Department
        <select value={chosen} onChange={(e) => setDept(e.target.value)}>
          {list.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
      </label>
      <label>Priority
        <select value={priority} onChange={(e) => setPriority(e.target.value)}>
          {PRIORITIES.map((p) => <option key={p} value={p}>{words(p)}</option>)}
        </select>
      </label>
      <button disabled={pending || !chosen}>Add to queue</button>
    </form>
  );
}

function AssignForm({ departmentId, pending, onSubmit }) {
  const doctors = useApi(departmentId ? `/api/doctors?department_id=${departmentId}&size=100` : null);
  const [doctor, setDoctor] = useState("");
  if (!departmentId) {
    return <p className="muted small">This patient's department could not be found. Reload the page.</p>;
  }
  const list = doctors.data?.items || [];
  const chosen = doctor || String(list[0]?.id ?? "");
  return (
    <form className="stepform" onSubmit={(e) => { e.preventDefault(); onSubmit({ doctorId: chosen }); }}>
      <Problem error={doctors.error} onRetry={doctors.reload} />
      {doctors.data && list.length === 0 && (
        <p className="muted small">No doctors are registered in this department yet.</p>
      )}
      {list.length > 0 && (
        <label>Doctor
          <select value={chosen} onChange={(e) => setDoctor(e.target.value)}>
            {list.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name} · {d.specialization}{d.availability_status !== "AVAILABLE" ? ` (${words(d.availability_status)})` : ""}
              </option>
            ))}
          </select>
        </label>
      )}
      <button disabled={pending || !chosen}>Assign doctor</button>
    </form>
  );
}

function AdmitForm({ defaultDepartmentId, pending, onSubmit }) {
  const departments = useApi("/api/departments");
  const [dept, setDept] = useState(defaultDepartmentId ? String(defaultDepartmentId) : "");
  const [bedType, setBedType] = useState("");
  const [bedId, setBedId] = useState("");
  const [reason, setReason] = useState("");
  const [expected, setExpected] = useState("");
  const list = (departments.data || []).filter((d) => d.active);
  const chosen = dept || String(list[0]?.id ?? "");
  const beds = useApi(chosen ? `/api/beds/available?department_id=${chosen}${bedType ? `&bed_type=${bedType}` : ""}` : null);
  const free = beds.data || [];

  // A bed picked for one department or type is not valid for another.
  useEffect(() => { setBedId(""); }, [chosen, bedType]);

  return (
    <form className="stepform" onSubmit={(e) => {
      e.preventDefault();
      onSubmit({ departmentId: chosen, bedId, bedType, reason, expectedDischarge: expected });
    }}>
      <Problem error={departments.error} onRetry={departments.reload} />
      <Problem error={beds.error} onRetry={beds.reload} />
      <label>Department
        <select value={chosen} onChange={(e) => setDept(e.target.value)}>
          {list.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
      </label>
      <label>Bed type
        <select value={bedType} onChange={(e) => setBedType(e.target.value)}>
          <option value="">Any type</option>
          {BED_TYPES.map((t) => <option key={t} value={t}>{words(t)}</option>)}
        </select>
      </label>
      <label>Bed
        <select value={bedId} onChange={(e) => setBedId(e.target.value)} disabled={free.length === 0}>
          <option value="">Any free bed (automatic)</option>
          {free.map((b) => <option key={b.id} value={b.id}>{b.bed_number} · {words(b.bed_type)}</option>)}
        </select>
      </label>
      <label>Reason (optional)
        <input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
      </label>
      <label>Expected discharge (optional)
        <input type="datetime-local" value={expected} onChange={(e) => setExpected(e.target.value)} />
      </label>
      <button disabled={pending || !chosen || (beds.data && free.length === 0)}>Admit patient</button>
      {beds.data && (
        <p className={`small ${free.length === 0 ? "" : "muted"}`} role="status" style={{ flexBasis: "100%" }}>
          {free.length === 0 ? "No free beds match. Pick another department or bed type." : `${free.length} free ${free.length === 1 ? "bed" : "beds"} match.`}
        </p>
      )}
    </form>
  );
}

/**
 * The buttons for the patient's next step. What is offered comes from the server's `allowed_next`
 * (see flow.js); every change is a normal API call, and the screen reloads afterwards.
 */
export default function NextStep({ patient, flow, timeline, onChanged }) {
  const { user } = useAuth();
  const { run, pending, error } = useAction();
  const [form, setForm] = useState(null);       // id of the action whose form is open
  const [confirming, setConfirming] = useState(null);
  const [notice, setNotice] = useState(null);

  const current = flow.current_state;
  const { actions, blocked } = buildActions({ current, allowedNext: flow.allowed_next, role: user.role });
  const departmentId = latestDepartmentId(timeline);

  function requireDepartment() {
    if (!departmentId) throw new Error("This patient's department could not be found. Reload the page.");
    return departmentId;
  }

  async function execute(action, extra = {}) {
    const id = patient.id;
    switch (action.kind) {
      case "event":
        await api("/api/patient-flow/events", { method: "POST", body: eventPayload(id, action.event) });
        return `Recorded: ${words(action.event)}.`;
      case "queue": {
        const item = await api(`/api/queue/${extra.departmentId}/patients`,
          { method: "POST", body: queueAddPayload(id, extra.priority) });
        return `Added to the ${extra.departmentName} queue, position ${item.position}.`;
      }
      case "assign":
        await api(`/api/queue/${requireDepartment()}/patients/${id}`,
          { method: "PUT", body: { doctor_id: Number(extra.doctorId) } });
        return "Doctor assigned.";
      case "consult":
        await api(`/api/queue/${requireDepartment()}/patients/${id}`,
          { method: "PUT", body: { status: action.status } });
        return action.status === "DONE" ? "Consultation finished." : "Consultation started.";
      case "leave":
        await api(`/api/queue/${requireDepartment()}/patients/${id}`,
          { method: "PUT", body: { status: "LEFT" } });
        return "Recorded as left without being seen.";
      case "admit": {
        const admission = await api("/api/admissions", { method: "POST", body: admissionPayload({ patientId: id, ...extra }) });
        return `Admitted to bed ${admission.bed_number}.`;
      }
      case "discharge-admission": {
        // Closing the admission frees the bed and records DISCHARGED in one transaction.
        const active = await api(`/api/admissions?patient_id=${id}&status=ACTIVE`);
        if (!active.items.length) throw new Error("No active admission was found for this patient.");
        const admission = await api(`/api/admissions/${active.items[0].id}/discharge`, { method: "POST" });
        return `Discharged from bed ${admission.bed_number}. The bed is free again.`;
      }
      default:
        throw new Error(`Unsupported step: ${action.kind}`);
    }
  }

  async function perform(action, extra) {
    setNotice(null);
    const result = await run(() => execute(action, extra));
    if (result.ok) {
      setForm(null);
      setConfirming(null);
      setNotice(result.data);
      onChanged();
    }
  }

  function choose(action) {
    setNotice(null);
    if (action.confirm) {
      setForm(null);
      setConfirming(action.id);
    } else if (FORMS.has(action.kind)) {
      setConfirming(null);
      setForm(form === action.id ? null : action.id);
    } else {
      perform(action);
    }
  }

  if (!patient.is_active) {
    return (
      <section className="panel next-step" aria-labelledby="next-step-title">
        <h2 id="next-step-title">Next step</h2>
        <p className="muted">This patient record is deactivated, so their journey cannot be changed.</p>
      </section>
    );
  }

  return (
    <section className="panel next-step" aria-labelledby="next-step-title">
      <h2 id="next-step-title">Next step</h2>
      {notice && <div className="notice" role="status">{notice}</div>}
      <Problem error={error} />
      {actions.length > 0 && (
        <div className="actions">
          {actions.map((a) => (confirming === a.id ? (
            <span className="confirm" role="group" aria-label={`Confirm: ${a.label}`} key={a.id}>
              <span>{a.label}?</span>
              <button className="danger" disabled={pending} onClick={() => perform(a)}>Yes, confirm</button>
              <button className="quiet" disabled={pending} onClick={() => setConfirming(null)}>Cancel</button>
            </span>
          ) : (
            <button key={a.id} className={a.danger ? "quiet" : ""} disabled={pending}
                    aria-expanded={FORMS.has(a.kind) ? form === a.id : undefined}
                    onClick={() => choose(a)}>
              {a.label}
            </button>
          )))}
        </div>
      )}
      {form === "QUEUED" && <QueueForm pending={pending} onSubmit={(x) => perform(actions.find((a) => a.id === "QUEUED"), x)} />}
      {form === "DOCTOR_ASSIGNED" && (
        <AssignForm departmentId={departmentId} pending={pending}
                    onSubmit={(x) => perform(actions.find((a) => a.id === "DOCTOR_ASSIGNED"), x)} />)}
      {form === "ADMITTED" && (
        <AdmitForm defaultDepartmentId={departmentId} pending={pending}
                   onSubmit={(x) => perform(actions.find((a) => a.id === "ADMITTED"), x)} />)}
      {actions.length === 0 && blocked.length > 0 && (
        <p className="muted">The next step ({blocked.map(words).join(", ").toLowerCase()}) is handled by front-desk staff.</p>
      )}
      {actions.length > 0 && blocked.length > 0 && (
        <p className="muted small">Front-desk staff also handle: {blocked.map(words).join(", ").toLowerCase()}.</p>
      )}
      {actions.length === 0 && blocked.length === 0 && <p className="muted">No further steps for this visit.</p>}
    </section>
  );
}
