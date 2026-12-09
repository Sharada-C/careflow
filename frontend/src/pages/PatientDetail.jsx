import { Link, useParams } from "react-router-dom";
import NextStep from "../components/NextStep.jsx";
import { Loading, PageHead, Problem } from "../components/ui.jsx";
import { dateTime, minutes, words } from "../format.js";
import { useApi } from "../hooks.js";

export default function PatientDetail() {
  const { id } = useParams();
  const patient = useApi(`/api/patients/${id}`);
  const flow = useApi(`/api/patient-flow/${id}`);
  const timeline = useApi(`/api/patient-flow/${id}/timeline`);
  const p = patient.data;
  const latest = flow.data?.visits?.[flow.data.visits.length - 1];

  return (
    <>
      <PageHead title={p ? `${p.first_name} ${p.last_name}` : "Patient"}
        actions={<Link to="/patients">All patients</Link>}>
        {p && `${p.medical_record_number} · born ${p.date_of_birth}`}
      </PageHead>
      <Problem error={patient.error} onRetry={patient.reload} />
      {patient.loading && !p && <Loading what="the patient" />}
      {flow.data && (
        <div className="kpis">
          <div className="kpi"><b>{flow.data.current_state ? words(flow.data.current_state) : "No visits yet"}</b><span>current step</span></div>
          {latest && <>
            <div className="kpi"><b>{minutes(latest.metrics.doctor_wait_min)}</b><span>waited for a doctor, latest visit</span></div>
            <div className="kpi"><b>{minutes(latest.metrics.consultation_min)}</b><span>consultation</span></div>
            <div className="kpi"><b>{minutes(latest.metrics.total_journey_min)}</b><span>whole journey</span></div>
          </>}
        </div>
      )}
      <Problem error={flow.error} />
      {p && flow.data && timeline.data && (
        <NextStep patient={p} flow={flow.data} timeline={timeline.data}
                  onChanged={() => { flow.reload(); timeline.reload(); }} />
      )}
      <section className="section">
        <h2>Journey</h2>
        {timeline.loading && <Loading what="the timeline" />}
        <Problem error={timeline.error} />
        {timeline.data?.length === 0 && <p className="empty">This patient has no recorded visits.</p>}
        {timeline.data?.length > 0 && (
          <ol className="timeline">
            {timeline.data.map((t) => (
              <li key={t.id}>
                <time dateTime={t.timestamp}>{dateTime(t.timestamp)}</time>
                <strong>{words(t.event_type)}</strong>
                {t.department_name && <span className="muted"> · {t.department_name}</span>}
                {t.notes && <div className="muted small">{t.notes}</div>}
              </li>
            ))}
          </ol>
        )}
      </section>
    </>
  );
}
