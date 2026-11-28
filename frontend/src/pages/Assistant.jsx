import { useRef, useState } from "react";
import { api } from "../api.js";
import { PageHead, Problem } from "../components/ui.jsx";

const SUGGESTIONS = [
  "Which department currently has the highest waiting time?",
  "Why is Emergency waiting time high?",
  "How many beds are likely to be required tomorrow?",
  "Which patients are at high risk of excessive waiting?",
  "What is the hospital policy for emergency bed allocation?",
];

export default function Assistant() {
  const [messages, setMessages] = useState([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const end = useRef(null);

  async function ask(question) {
    const q = question.trim();
    if (q.length < 3 || busy) return;
    setMessages((m) => [...m, { role: "me", text: q }]);
    setText("");
    setBusy(true);
    setError(null);
    try {
      const r = await api("/api/assistant/chat", { method: "POST", body: { question: q } });
      setMessages((m) => [...m, { role: "bot", ...r }]);
    } catch (e) { setError(e); }
    finally {
      setBusy(false);
      setTimeout(() => end.current?.scrollIntoView({ block: "end" }), 50);
    }
  }

  return (
    <>
      <PageHead title="Assistant">
        Ask about waiting times, queues, beds, bottlenecks or hospital policy. Numbers are calculated by the
        system; the language model only explains them. Each question stands alone.
      </PageHead>
      <div className="chat">
        {messages.length === 0 && (
          <div className="suggest">
            {SUGGESTIONS.map((s) => <button key={s} className="quiet" onClick={() => ask(s)}>{s}</button>)}
          </div>
        )}
        {messages.map((m, i) => m.role === "me" ? (
          <div key={i} className="msg me">{m.text}</div>
        ) : (
          <div key={i} className="msg">
            {m.answer}
            {m.note && <p className="muted small" style={{ marginTop: "0.6rem" }}>{m.note}</p>}
            <div className="chips">
              {m.tools_used.map((t) => <span className="chip" key={t}>{t.replace("get_", "").replace("search_", "").replaceAll("_", " ")}</span>)}
              <span className="chip">{m.llm_used ? "explained by language model" : "calculated metrics only"}</span>
            </div>
            {m.sources.length > 0 && (
              <p className="small muted" style={{ marginTop: "0.6rem" }}>
                Sources: {m.sources.map((s) => s.title).join(", ")}
              </p>)}
            {Object.keys(m.data).length > 0 && (
              <details style={{ marginTop: "0.6rem" }}>
                <summary>Show the calculated data</summary>
                <pre>{JSON.stringify(m.data, null, 2)}</pre>
              </details>)}
          </div>
        ))}
        {busy && <div className="msg muted" role="status">Working it out…</div>}
        <Problem error={error} />
        <form className="row" onSubmit={(e) => { e.preventDefault(); ask(text); }}>
          <label style={{ flex: 1, minWidth: "16rem" }}>Your question
            <input value={text} maxLength={500} onChange={(e) => setText(e.target.value)} />
          </label>
          <button disabled={busy || text.trim().length < 3}>Ask</button>
        </form>
        <div ref={end} />
      </div>
    </>
  );
}
