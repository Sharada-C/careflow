import { useState } from "react";
import { Link } from "react-router-dom";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis, Legend } from "recharts";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import PatientPicker from "../components/PatientPicker.jsx";
import { Loading, PageHead, Problem } from "../components/ui.jsx";
import { BED_STATUS_LABEL, BED_TYPES, admissionPayload, bedActions, bedAssignPayload, STAFF } from "../flow.js";
import { dateTime, percent, words } from "../format.js";
import { useAction, useApi } from "../hooks.js";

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


function AdmitForm({ title, pending, onSubmit, withBedType }) {
  const [patient, setPatient] = useState(null);
  const [bedType, setBedType] = useState("");
  const [reason, setReason] = useState("");
  const [expected, setExpected] = useState("");
  const [invalid, setInvalid] = useState(null);
  return (
    <form className="stepform" onSubmit={(e) => {
      e.preventDefault();
      setInvalid(null);
      try {
        onSubmit({ patient, bedType, reason, expected });
      } catch (err) { setInvalid(err.message); }
    }}>
      <h3 style={{ flexBasis: "100%" }}>{title}</h3>
      <div style={{ flexBasis: "100%" }}>
        <PatientPicker selected={patient} onSelect={setPatient} />
      </div>
      {withBedType && (
        <label>Bed type
          <select value={bedType} onChange={(e) => setBedType(e.target.value)}>
            <option value="">Any type</option>
            {BED_TYPES.map((t) => <option key={t} value={t}>{words(t)}</option>)}
          </select>
        </label>
      )}
      <label>Reason (optional)
        <input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
      </label>
      <label>Expected discharge (optional)
        <input type="datetime-local" value={expected} onChange={(e) => setExpected(e.target.value)} />
      </label>
      <button disabled={pending || !patient}>Admit patient</button>
      {invalid && <div className="notice error" role="alert" style={{ flexBasis: "100%" }}>{invalid}</div>}
    </form>
  );
}

/** Details of the selected bed: who is in it, and what the front desk can do about it. */
function BedPanel({ bed, wardName, role, onChanged, onClose }) {
  const { run, pending, error, clearError } = useAction();
  const [notice, setNotice] = useState(null);
  const [confirming, setConfirming] = useState(false);
  const occupied = bed.status === "OCCUPIED";
  const occupant = useApi(occupied ? `/api/admissions?bed_id=${bed.id}&status=ACTIVE&size=1` : null);
  const admission = occupant.data?.items?.[0];
  const actions = bedActions({ bed, role });
  const can = (id) => actions.some((a) => a.id === id);

  async function admit({ patient, reason, expected }) {
    const body = bedAssignPayload({ patientId: patient?.id, reason, expectedDischarge: expected });
    setNotice(null);
    const result = await run(() => api(`/api/beds/${bed.id}/assign`, { method: "POST", body }));
    if (result.ok) { setNotice(`${result.data.patient_name} admitted to bed ${bed.bed_number}.`); onChanged(); }
  }

  async function discharge() {
    setNotice(null);
    // Closing the admission frees the bed and records DISCHARGED in one transaction.
    const result = await run(() => api(`/api/admissions/${admission.id}/discharge`, { method: "POST" }));
    if (result.ok) {
      setConfirming(false);
      setNotice(`${result.data.patient_name} discharged from bed ${bed.bed_number}. The bed is free again.`);
      onChanged();
    } else if (result.error) onChanged(); // someone else may have changed this bed
  }

  return (
    <section className="panel next-step" aria-labelledby="bed-title">
      <div className="ward-head">
        <h2 id="bed-title">Bed {bed.bed_number}</h2>
        <button className="quiet" onClick={onClose}>Close</button>
      </div>
      <p className="muted small">{wardName} · {words(bed.bed_type)} · {BED_STATUS_LABEL[bed.status] ?? bed.status.toLowerCase()}</p>
      {notice && <div className="notice" role="status">{notice}</div>}
      <Problem error={error || occupant.error} onRetry={occupant.reload} />
      {occupied && occupant.loading && !admission && <Loading what="the occupant" />}
      {occupied && occupant.data && !admission && (
        <p className="muted">This bed is marked in use, but no active admission was found. Reload the page.</p>
      )}
      {admission && (
        <>
          <p>
            <Link to={`/patients/${admission.patient_id}`}>{admission.patient_name}</Link>{" "}
            <span className="muted small">{admission.medical_record_number}</span>
          </p>
          <p className="small muted">
            Admitted {dateTime(admission.admission_time)}
            {admission.expected_discharge ? ` · expected out ${dateTime(admission.expected_discharge)}` : ""}
            {admission.admission_reason ? ` · ${admission.admission_reason}` : ""}
          </p>
          {can("discharge") && (confirming ? (
            <span className="confirm" role="group" aria-label="Confirm: Discharge patient">
              <span>Discharge patient?</span>
              <button className="danger" disabled={pending} onClick={discharge}>Yes, confirm</button>
              <button className="quiet" disabled={pending} onClick={() => setConfirming(false)}>Cancel</button>
            </span>
          ) : (
            <button className="quiet" disabled={pending} onClick={() => { clearError(); setConfirming(true); }}>Discharge patient</button>
          ))}
        </>
      )}
      {can("admit") && <AdmitForm title="Admit a patient to this bed" pending={pending} onSubmit={admit} />}
      {bed.status === "AVAILABLE" && !can("admit") && <p className="muted">This bed is free.</p>}
      {["RESERVED", "MAINTENANCE"].includes(bed.status) && <p className="muted">This bed is {BED_STATUS_LABEL[bed.status]}, so it cannot take a patient.</p>}
    </section>
  );
}

/** Ward-level admission: the server picks a free bed. */
function WardAdmit({ ward, onChanged, onClose }) {
  const { run, pending, error } = useAction();
  const [notice, setNotice] = useState(null);
  async function admit({ patient, bedType, reason, expected }) {
    const body = admissionPayload({
      patientId: patient?.id, departmentId: ward.id, bedType, reason, expectedDischarge: expected,
    });
    setNotice(null);
    const result = await run(() => api("/api/admissions", { method: "POST", body }));
    if (result.ok) { setNotice(`${result.data.patient_name} admitted to bed ${result.data.bed_number}.`); onChanged(); }
  }
  return (
    <section className="panel next-step" aria-labelledby="ward-admit-title">
      <div className="ward-head">
        <h2 id="ward-admit-title">Admit to any free bed in {ward.name}</h2>
        <button className="quiet" onClick={onClose}>Close</button>
      </div>
      {notice && <div className="notice" role="status">{notice}</div>}
      <Problem error={error} />
      <AdmitForm title="Patient" pending={pending} onSubmit={admit} withBedType />
    </section>
  );
}

export default function Beds() {
  const { user } = useAuth();
  const canAct = STAFF.includes(user.role);
  const depts = useApi("/api/departments");
  const beds = useApi("/api/beds?size=200");
  const [selectedId, setSelectedId] = useState(null);
  const [admitWard, setAdmitWard] = useState(null);
  const loading = (depts.loading || beds.loading) && !beds.data;
  const grouped = {};
  for (const b of beds.data?.items || []) (grouped[b.department_id] ||= []).push(b);
  const selected = (beds.data?.items || []).find((b) => b.id === selectedId);
  const wardOf = (id) => (depts.data || []).find((d) => d.id === id);

  return (
    <>
      <PageHead title="Beds">Every bed in the hospital, grouped by ward. Select a bed to see who is in it{canAct ? ", admit a patient or discharge one" : ""}.</PageHead>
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
                  {canAct && (
                    <button className="quiet" aria-expanded={admitWard === d.id}
                            onClick={() => { setSelectedId(null); setAdmitWard(admitWard === d.id ? null : d.id); }}>
                      Admit to any bed…
                    </button>
                  )}
                </div>
                <div className="bedgrid">
                  {list.map((b) => (
                    <button key={b.id} className={`bed ${b.status}`} aria-pressed={selectedId === b.id}
                            aria-label={`Bed ${b.bed_number}, ${words(b.bed_type).toLowerCase()}, ${BED_STATUS_LABEL[b.status] ?? b.status.toLowerCase()}`}
                            title={`${b.bed_number} · ${b.bed_type.toLowerCase()} · ${BED_STATUS_LABEL[b.status] ?? b.status.toLowerCase()}`}
                            onClick={() => { setAdmitWard(null); setSelectedId(selectedId === b.id ? null : b.id); }} />
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}
      {selected && (
        <BedPanel key={selected.id} bed={selected} wardName={wardOf(selected.department_id)?.name ?? "Ward"} role={user.role}
                  onChanged={beds.reload} onClose={() => setSelectedId(null)} />
      )}
      {admitWard && wardOf(admitWard) && (
        <WardAdmit key={admitWard} ward={wardOf(admitWard)} onChanged={beds.reload} onClose={() => setAdmitWard(null)} />
      )}
      <section className="section">
        <h2>Expected bed demand, next 7 days</h2>
        <Forecast />
      </section>
    </>
  );
}
