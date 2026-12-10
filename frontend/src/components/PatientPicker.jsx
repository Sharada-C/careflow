import { useState } from "react";
import { Link } from "react-router-dom";
import { useApi } from "../hooks.js";
import { Problem } from "./ui.jsx";

/** Search patients by name, record number or phone and pick one. */
export default function PatientPicker({ selected, onSelect, label = "Find patient" }) {
  const [text, setText] = useState("");
  const term = text.trim();
  const found = useApi(term.length >= 2 && !selected ? `/api/patients?size=8&q=${encodeURIComponent(term)}` : null);
  const items = (found.data?.items || []).filter((p) => p.is_active);

  if (selected) {
    return (
      <p className="row">
        <span>Patient: <Link to={`/patients/${selected.id}`}>{selected.first_name} {selected.last_name}</Link>{" "}
          <span className="muted small">{selected.medical_record_number}</span></span>
        <button type="button" className="quiet" onClick={() => onSelect(null)}>Change</button>
      </p>
    );
  }
  return (
    <div>
      <label>{label}
        <input type="search" value={text} maxLength={80} onChange={(e) => setText(e.target.value)}
               placeholder="Name, record number or phone" />
      </label>
      <Problem error={found.error} onRetry={found.reload} />
      {term.length >= 2 && found.data && items.length === 0 && <p className="muted small">No matching patients.</p>}
      {items.length > 0 && (
        <ul className="plain">
          {items.map((p) => (
            <li key={p.id} className="row">
              <span>{p.first_name} {p.last_name} <span className="muted small">{p.medical_record_number}</span></span>
              <button type="button" className="quiet" onClick={() => onSelect(p)}
                      aria-label={`Select ${p.first_name} ${p.last_name}`}>Select</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
