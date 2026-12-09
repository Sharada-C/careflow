import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { Loading, PageHead, Problem } from "../components/ui.jsx";
import { isoDay } from "../format.js";
import { BLOOD_GROUPS, STAFF, patientPayload } from "../flow.js";
import { useAction, useApi } from "../hooks.js";

function NewPatient({ onCancel }) {
  const navigate = useNavigate();
  const { run, pending, error } = useAction();
  const [form, setForm] = useState({
    first_name: "", last_name: "", date_of_birth: "", gender: "", phone: "", blood_group: "",
  });
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value });

  async function submit(e) {
    e.preventDefault();
    const result = await run(() => api("/api/patients", { method: "POST", body: patientPayload(form) }));
    // Land on the new patient's page, where "Start new visit" begins their journey.
    if (result.ok) navigate(`/patients/${result.data.id}`);
  }

  return (
    <form className="panel stepform newpatient" aria-label="New patient" onSubmit={submit}>
      <Problem error={error} />
      <label>First name
        <input required maxLength={80} value={form.first_name} onChange={set("first_name")} />
      </label>
      <label>Last name
        <input required maxLength={80} value={form.last_name} onChange={set("last_name")} />
      </label>
      <label>Date of birth
        <input type="date" required max={isoDay(new Date())} value={form.date_of_birth} onChange={set("date_of_birth")} />
      </label>
      <label>Gender (optional)
        <select value={form.gender} onChange={set("gender")}>
          <option value="">Not stated</option>
          <option value="female">Female</option>
          <option value="male">Male</option>
          <option value="other">Other</option>
        </select>
      </label>
      <label>Phone (optional)
        <input type="tel" maxLength={30} value={form.phone} onChange={set("phone")} />
      </label>
      <label>Blood group (optional)
        <select value={form.blood_group} onChange={set("blood_group")}>
          <option value="">Unknown</option>
          {BLOOD_GROUPS.map((g) => <option key={g}>{g}</option>)}
        </select>
      </label>
      <button disabled={pending}>Create patient</button>
      <button type="button" className="quiet" disabled={pending} onClick={onCancel}>Cancel</button>
    </form>
  );
}

export default function Patients() {
  const { user } = useAuth();
  const canCreate = STAFF.includes(user.role);
  const [creating, setCreating] = useState(false);
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const path = `/api/patients?page=${page}&size=15${query ? `&q=${encodeURIComponent(query)}` : ""}`;
  const patients = useApi(path);
  const data = patients.data;

  return (
    <>
      <PageHead title="Patients"
        actions={canCreate && !creating && <button onClick={() => setCreating(true)}>New patient</button>}>
        Search by name, record number or phone. All records are synthetic.
      </PageHead>
      {creating && <div style={{ marginBottom: "1.25rem" }}><NewPatient onCancel={() => setCreating(false)} /></div>}
      <form className="row" style={{ marginBottom: "1.25rem" }}
            onSubmit={(e) => { e.preventDefault(); setPage(1); setQuery(text.trim()); }}>
        <label>Search
          <input type="search" value={text} maxLength={80} onChange={(e) => setText(e.target.value)} />
        </label>
        <button>Search</button>
        {query && <button type="button" className="quiet" onClick={() => { setText(""); setQuery(""); setPage(1); }}>Clear</button>}
      </form>
      <Problem error={patients.error} onRetry={patients.reload} />
      {patients.loading && !data && <Loading what="patients" />}
      {data && data.items.length === 0 && <p className="empty">No patients match “{query}”. Check the spelling or try the record number.</p>}
      {data && data.items.length > 0 && (
        <>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Record no.</th><th>Name</th><th>Born</th><th>Gender</th><th>Blood group</th></tr></thead>
              <tbody>
                {data.items.map((p) => (
                  <tr key={p.id}>
                    <td>{p.medical_record_number}</td>
                    <td><Link to={`/patients/${p.id}`}>{p.first_name} {p.last_name}</Link></td>
                    <td>{p.date_of_birth}</td><td>{p.gender || "n/a"}</td><td>{p.blood_group || "n/a"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="row" style={{ marginTop: "1rem", alignItems: "center" }}>
            <button className="quiet" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
            <span className="muted small">Page {data.page} of {Math.max(1, Math.ceil(data.total / data.size))} · {data.total} patients</span>
            <button className="quiet" disabled={page * data.size >= data.total} onClick={() => setPage(page + 1)}>Next</button>
          </div>
        </>
      )}
    </>
  );
}
