import { useState } from "react";
import { api } from "../api.js";
import { useAuth } from "../auth.jsx";
import { Loading, PageHead, Problem } from "../components/ui.jsx";
import { dateTime } from "../format.js";
import { useApi } from "../hooks.js";

export default function Documents() {
  const { user } = useAuth();
  const isAdmin = user.role === "ADMIN";
  const docs = useApi("/api/documents");
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [message, setMessage] = useState(null);

  async function guard(fn) {
    setError(null);
    setMessage(null);
    setBusy(true);
    try { await fn(); } catch (e) { setError(e); } finally { setBusy(false); }
  }

  const ask = (e) => {
    e.preventDefault();
    guard(async () => setAnswer(await api("/api/documents/ask", { method: "POST", body: { question } })));
  };
  const upload = (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    guard(async () => {
      const form = new FormData();
      form.append("file", file);
      await api("/api/documents/upload", { method: "POST", form });
      setMessage(`${file.name} uploaded. Select “Process documents” to make it searchable.`);
      docs.reload();
    });
  };
  const ingest = () => guard(async () => {
    const r = await api("/api/documents/ingest", { method: "POST" });
    setMessage(`Processed ${r.documents_ingested} documents into ${r.chunks_created} searchable passages.`);
    docs.reload();
  });

  return (
    <>
      <PageHead title="Policies">Search hospital policy documents or ask a question and see which document the answer came from.</PageHead>
      <form className="row" onSubmit={ask}>
        <label style={{ flex: 1, minWidth: "16rem" }}>Question
          <input value={question} maxLength={500} onChange={(e) => setQuestion(e.target.value)} />
        </label>
        <button disabled={busy || question.trim().length < 3}>Ask</button>
      </form>
      <Problem error={error} />
      {message && <div className="notice" role="status" style={{ marginTop: "1rem" }}>{message}</div>}
      {answer && (
        <div className="msg" style={{ marginTop: "1rem", maxWidth: "52rem" }}>
          {answer.answer}
          {answer.note && <p className="muted small" style={{ marginTop: "0.6rem" }}>{answer.note}</p>}
          {answer.sources.length > 0 && (
            <p className="small muted" style={{ marginTop: "0.6rem" }}>
              Sources: {answer.sources.map((s) => `${s.title}${s.heading ? ` › ${s.heading}` : ""}`).join("; ")}
            </p>)}
        </div>
      )}
      <section className="section">
        <div className="page-head" style={{ marginBottom: "0.75rem" }}>
          <h2>Documents</h2>
          {isAdmin && (
            <div className="row">
              <label className="button" style={{ fontWeight: 600 }}>
                Upload .md or .txt
                <input type="file" accept=".md,.txt,text/plain,text/markdown" onChange={upload} hidden />
              </label>
              <button className="quiet" onClick={ingest} disabled={busy}>Process documents</button>
            </div>)}
        </div>
        <Problem error={docs.error} onRetry={docs.reload} />
        {docs.loading && !docs.data && <Loading what="documents" />}
        {docs.data?.length === 0 && <p className="empty">No documents yet.{isAdmin ? " Select “Process documents” to load the shipped policies." : ""}</p>}
        {docs.data?.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Title</th><th>File</th><th>Status</th><th>Added</th></tr></thead>
              <tbody>
                {docs.data.map((d) => (
                  <tr key={d.id}><td>{d.title}</td><td>{d.filename}</td>
                    <td>{d.status === "INGESTED" ? "Searchable" : "Waiting to be processed"}</td>
                    <td>{dateTime(d.created_at)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>)}
      </section>
    </>
  );
}
