import { useState } from "react";
import { Link } from "react-router-dom";
import { Loading, PageHead, Problem } from "../components/ui.jsx";
import { useApi } from "../hooks.js";

export default function Patients() {
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const path = `/api/patients?page=${page}&size=15${query ? `&q=${encodeURIComponent(query)}` : ""}`;
  const patients = useApi(path);
  const data = patients.data;

  return (
    <>
      <PageHead title="Patients">Search by name, record number or phone. All records are synthetic.</PageHead>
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
