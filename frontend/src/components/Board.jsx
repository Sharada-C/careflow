import { Link } from "react-router-dom";
import { minutes, percent } from "../format.js";
import { Severity } from "./ui.jsx";

const MAX_DOTS = 36;

function Dots({ count, hot }) {
  if (!count) return <div className="dots"><span className="none">No one waiting</span></div>;
  const shown = Math.min(count, MAX_DOTS);
  return (
    <div className={`dots ${hot ? "hot" : ""}`} role="img" aria-label={`${count} waiting`}>
      {Array.from({ length: shown }, (_, i) => <span className="dot" key={i} />)}
      {count > shown && <span className="more">+{count - shown}</span>}
      <span className="more">{count} waiting</span>
    </div>
  );
}

function Ticks({ now, typical }) {
  const total = Math.max(Math.round(typical || 0), now);
  if (!total) return <span className="muted">none rostered</span>;
  return (
    <div className="ticks" role="img" aria-label={`${now} doctors available${typical ? `, typically ${Math.round(typical)}` : ""}`}>
      {Array.from({ length: Math.min(total, 14) }, (_, i) => <span key={i} className={`tick ${i < now ? "" : "off"}`} />)}
      <span className="small" style={{ marginLeft: 6 }}>{now}{typical ? ` of ${Math.round(typical)}` : ""}</span>
    </div>
  );
}

function BedBar({ current }) {
  if (!current.beds_in_service) return <span className="muted">no beds</span>;
  const used = current.beds_in_service - current.beds_available;
  const pct = (used / current.beds_in_service) * 100;
  const cls = pct >= 100 ? "full" : pct >= 90 ? "hot" : "";
  return (
    <div className="bedbar">
      <div className="bar" role="img" aria-label={`${used} of ${current.beds_in_service} beds in use`}>
        <div className={`fill ${cls}`} style={{ width: `${pct}%` }} />
      </div>
      <span className="small">{used}/{current.beds_in_service} beds · {percent(current.bed_occupancy_pct)}</span>
    </div>
  );
}

export default function Board({ departments }) {
  return (
    <div className="board" role="table" aria-label="Departments right now">
      <div className="board-head" role="row">
        <span>Department</span><span>Wait now</span><span>Queue</span><span>Doctors</span><span>Beds</span>
      </div>
      {departments.map((d) => (
        <Link key={d.department_id} to={`/queue?dept=${d.department_id}`} role="row"
              className={`board-row ${d.severity || ""}`}>
          <div className="board-dept" role="cell">
            {d.department}
            <small>{d.detected ? <Severity level={d.severity} /> : "Within normal range"}</small>
          </div>
          <div className="wait-now" role="cell">
            {minutes(d.current.waiting_time_min)}
            <small>{d.baseline?.wait_min ? `usually ${minutes(d.baseline.wait_min)}` : "no baseline yet"}</small>
          </div>
          <div role="cell"><Dots count={d.current.queue_length} hot={d.severity === "HIGH" || d.severity === "CRITICAL"} /></div>
          <div role="cell"><Ticks now={d.current.doctors_available} typical={d.baseline?.doctors} /></div>
          <div role="cell"><BedBar current={d.current} /></div>
          {d.primary && <p className="board-note">{d.primary.message}</p>}
        </Link>
      ))}
    </div>
  );
}
