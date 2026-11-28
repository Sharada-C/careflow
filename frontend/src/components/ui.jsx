import { words } from "../format.js";

export function Problem({ error, onRetry }) {
  if (!error) return null;
  const tone = error.status === 403 ? "warn" : "error";
  return (
    <div className={`notice ${tone}`} role="alert">
      <p>{error.message}</p>
      {onRetry && error.status !== 403 && (
        <p style={{ marginTop: "0.5rem" }}>
          <button className="quiet" onClick={onRetry}>Try again</button>
        </p>
      )}
    </div>
  );
}

export const Loading = ({ what = "data" }) => <p className="empty" role="status">Loading {what}…</p>;

export function Severity({ level }) {
  if (!level) return <span className="sev NONE">Normal</span>;
  return <span className={`sev ${level}`}>{words(level)}</span>;
}

export const Priority = ({ level }) => <span className={`prio ${level}`}>{words(level)}</span>;

export function PageHead({ title, children, actions }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {children && <p className="muted">{children}</p>}
      </div>
      {actions}
    </div>
  );
}
