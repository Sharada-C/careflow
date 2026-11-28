"""Bottleneck detection: compare a department's current state with its own historical baseline.

Three layers, so the rules can be unit-tested without a database:
  1. `gather_states` / `compute_baseline`  read the database (live state and hospital_metrics).
  2. `evaluate`                            PURE function: state + baseline -> findings + severity.
  3. `detect`                              glues 1 and 2 together.

Baseline = the same department, the same hour of day (+/- 1 hour) and the same kind of day
(weekday vs weekend) over the previous 28 full days, read from `hospital_metrics`. Today is
excluded so an ongoing surge cannot contaminate its own baseline.

Every threshold below is a plain constant: adjust them to the hospital. None is clinical advice.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import as_utc, utcnow
from app.models import Department, HospitalMetric
from app.models.enums import BottleneckCategory as C
from app.models.enums import Severity as S
from app.services import analytics_service as an

SEVERITY_RANK = {S.LOW: 1, S.MEDIUM: 2, S.HIGH: 3, S.CRITICAL: 4}

# (limit, severity): the highest limit reached wins.
WAIT_STEPS = [(25, S.LOW), (50, S.MEDIUM), (75, S.HIGH), (150, S.CRITICAL)]       # % above baseline
QUEUE_STEPS = [(1.5, S.LOW), (2.0, S.MEDIUM), (3.0, S.HIGH), (5.0, S.CRITICAL)]  # x baseline
VOLUME_STEPS = [(1.4, S.LOW), (1.8, S.MEDIUM), (2.5, S.HIGH), (4.0, S.CRITICAL)]  # x baseline
DOCTOR_STEPS = [(0.75, S.LOW), (0.60, S.MEDIUM), (0.50, S.HIGH), (0.25, S.CRITICAL)]  # <= x baseline
OCCUPANCY_STEPS = [(90, S.LOW), (94, S.MEDIUM), (97, S.HIGH), (100, S.CRITICAL)]  # % of beds in use

WAIT_MIN_ABSOLUTE_MIN = 15.0     # ignore "+80%" when it is only 4 minutes vs 2
QUEUE_MIN_LENGTH = 5
VOLUME_MIN_ARRIVALS = 4
DOCTOR_MIN_BASELINE = 2.0
BED_MIN_IN_SERVICE = 4
BASELINE_DAYS = 28
BASELINE_MIN_ROWS = 10
BASELINE_MIN_WAITS = 20          # consultations needed for a trustworthy baseline wait
RECENT_WINDOW = timedelta(minutes=60)
LOOKBACK = timedelta(hours=8)

ACTIONS = {
    C.HIGH_WAIT_TIME: "Prioritise triage, call in additional clinicians and consider a fast-track "
                      "stream for low-priority patients.",
    C.HIGH_QUEUE: "Open an extra consultation room or redirect suitable patients to a less busy "
                  "department.",
    C.DOCTOR_SHORTAGE: "Recall off-duty clinicians or arrange cross-cover from other departments.",
    C.HIGH_PATIENT_VOLUME: "Activate the surge protocol and speed up discharges to free capacity.",
    C.HIGH_OCCUPANCY: "Review expected discharges and begin discharge planning early.",
    C.BED_SHORTAGE: "Escalate to bed management and consider diverting non-urgent admissions.",
}
# Order in which findings are listed as "possible contributors" to the primary finding.
CONTRIBUTOR_ORDER = [C.HIGH_PATIENT_VOLUME, C.DOCTOR_SHORTAGE, C.HIGH_QUEUE, C.HIGH_OCCUPANCY,
                     C.BED_SHORTAGE, C.HIGH_WAIT_TIME]
PRIMARY_ORDER = [C.HIGH_WAIT_TIME, C.HIGH_QUEUE, C.DOCTOR_SHORTAGE, C.HIGH_PATIENT_VOLUME,
                 C.HIGH_OCCUPANCY, C.BED_SHORTAGE]


@dataclass
class DeptState:
    department_id: int
    name: str
    current_wait_min: float | None = None
    wait_observations: int = 0
    queue_length: int = 0
    doctors_available: int = 0
    arrivals_last_hour: int = 0
    beds_in_service: int = 0
    beds_available: int = 0
    occupancy_pct: float | None = None


@dataclass
class Baseline:
    samples: int = 0
    wait_min: float | None = None
    queue_length: float | None = None
    doctors: float | None = None
    arrivals: float | None = None


@dataclass
class Finding:
    category: C
    metric: str
    current: float
    baseline: float | None
    deviation_pct: float | None
    threshold: float | None
    severity: S
    message: str


@dataclass
class BottleneckResult:
    state: DeptState
    baseline: Baseline | None
    findings: list[Finding] = field(default_factory=list)

    @property
    def detected(self) -> bool:
        return bool(self.findings)

    @property
    def severity(self) -> S | None:
        return max((f.severity for f in self.findings), key=SEVERITY_RANK.get, default=None)

    @property
    def primary(self) -> Finding | None:
        if not self.findings:
            return None
        return max(self.findings, key=lambda f: (SEVERITY_RANK[f.severity],
                                                 -PRIMARY_ORDER.index(f.category)))

    @property
    def contributors(self) -> list[Finding]:
        primary = self.primary
        rest = [f for f in self.findings if f is not primary]
        return sorted(rest, key=lambda f: CONTRIBUTOR_ORDER.index(f.category))

    @property
    def recommended_actions(self) -> list[str]:
        ordered = sorted(self.findings, key=lambda f: -SEVERITY_RANK[f.severity])
        return [ACTIONS[f.category] for f in ordered]


# --------------------------------------------------------------------------- pure rules


def grade_high(value: float, steps: list[tuple[float, S]]) -> S | None:
    """Severity of the highest limit that `value` reaches (value >= limit)."""
    result = None
    for limit, severity in steps:
        if value >= limit:
            result = severity
    return result


def grade_low(value: float, steps: list[tuple[float, S]]) -> S | None:
    """Severity of the lowest limit that `value` falls to (value <= limit)."""
    result = None
    for limit, severity in steps:
        if value <= limit:
            result = severity
    return result


def evaluate(state: DeptState, baseline: Baseline | None) -> BottleneckResult:
    result = BottleneckResult(state=state, baseline=baseline)
    add = result.findings.append
    has_baseline = baseline is not None and baseline.samples >= BASELINE_MIN_ROWS

    if (has_baseline and baseline.wait_min and state.current_wait_min is not None
            and state.current_wait_min >= WAIT_MIN_ABSOLUTE_MIN):
        deviation = (state.current_wait_min / baseline.wait_min - 1) * 100
        severity = grade_high(deviation, WAIT_STEPS)
        if severity:
            add(Finding(
                C.HIGH_WAIT_TIME, "waiting_time_min", state.current_wait_min, baseline.wait_min,
                round(deviation, 1), round(baseline.wait_min * (1 + WAIT_STEPS[0][0] / 100), 1),
                severity,
                f"Waiting time is {state.current_wait_min:.0f} min vs a typical "
                f"{baseline.wait_min:.0f} min at this time ({deviation:+.0f}%)",
            ))

    if has_baseline and baseline.queue_length is not None and state.queue_length >= QUEUE_MIN_LENGTH:
        base = max(baseline.queue_length, 1.0)
        ratio = state.queue_length / base
        severity = grade_high(ratio, QUEUE_STEPS)
        if severity:
            add(Finding(
                C.HIGH_QUEUE, "queue_length", state.queue_length, round(base, 1),
                round((ratio - 1) * 100, 1), round(base * QUEUE_STEPS[0][0], 1), severity,
                f"{state.queue_length} patients waiting vs a typical {base:.0f} ({ratio:.1f}x)",
            ))

    if has_baseline and baseline.arrivals is not None and state.arrivals_last_hour >= VOLUME_MIN_ARRIVALS:
        base = max(baseline.arrivals, 1.0)
        ratio = state.arrivals_last_hour / base
        severity = grade_high(ratio, VOLUME_STEPS)
        if severity:
            add(Finding(
                C.HIGH_PATIENT_VOLUME, "arrivals_last_hour", state.arrivals_last_hour, round(base, 1),
                round((ratio - 1) * 100, 1), round(base * VOLUME_STEPS[0][0], 1), severity,
                f"{state.arrivals_last_hour} arrivals in the last hour vs a typical {base:.0f} "
                f"({ratio:.1f}x)",
            ))

    if has_baseline and baseline.doctors is not None and baseline.doctors >= DOCTOR_MIN_BASELINE:
        ratio = state.doctors_available / baseline.doctors
        severity = grade_low(ratio, DOCTOR_STEPS)
        if severity:
            add(Finding(
                C.DOCTOR_SHORTAGE, "doctors_available", state.doctors_available,
                round(baseline.doctors, 1), round((ratio - 1) * 100, 1),
                round(baseline.doctors * DOCTOR_STEPS[0][0], 1), severity,
                f"{state.doctors_available} doctors available vs a typical {baseline.doctors:.0f}",
            ))

    if state.beds_in_service >= BED_MIN_IN_SERVICE and state.occupancy_pct is not None:
        severity = grade_high(state.occupancy_pct, OCCUPANCY_STEPS)
        if severity:
            add(Finding(
                C.HIGH_OCCUPANCY, "bed_occupancy_pct", state.occupancy_pct, None, None,
                float(OCCUPANCY_STEPS[0][0]), severity,
                f"Bed occupancy is {state.occupancy_pct:.0f}% "
                f"({state.beds_available} of {state.beds_in_service} beds free)",
            ))
        if state.beds_available == 0:
            add(Finding(
                C.BED_SHORTAGE, "beds_available", 0, None, None, 1.0, S.HIGH,
                f"No beds available out of {state.beds_in_service} in service",
            ))
    return result


# --------------------------------------------------------------------------- data access


def gather_states(db: Session, now: datetime, department_id: int | None = None) -> list[DeptState]:
    visits = an.fetch_visits(db, now - LOOKBACK, now + timedelta(seconds=1))
    queues, docs = an.queue_lengths_now(db), an.doctors_on_duty_now(db)
    recent_from = now - RECENT_WINDOW
    stmt = select(Department).where(Department.active.is_(True)).order_by(Department.id)
    if department_id is not None:
        stmt = stmt.where(Department.id == department_id)
    states = []
    for dept in db.scalars(stmt):
        mine = [v for v in visits if v.queue_dept == dept.id]
        observed = [v.wait_min for v in mine
                    if v.consult_start and v.consult_start >= recent_from and v.wait_min is not None]
        # Patients still waiting have not finished waiting yet; their elapsed time is a lower bound.
        observed += [(now - v.queued).total_seconds() / 60.0 for v in mine
                     if v.queued and v.consult_start is None and v.left_at is None and v.queued <= now]
        beds = an.beds_now(db, dept.id)
        in_service = beds["total"] - beds["maintenance"]
        states.append(DeptState(
            department_id=dept.id, name=dept.name,
            current_wait_min=an.mean(observed), wait_observations=len(observed),
            queue_length=queues.get(dept.id, 0), doctors_available=docs.get(dept.id, 0),
            arrivals_last_hour=sum(1 for v in mine if v.queued and v.queued >= recent_from),
            beds_in_service=in_service, beds_available=beds["available"],
            occupancy_pct=beds["occupancy_pct"] if in_service else None,
        ))
    return states


def compute_baseline(db: Session, department_id: int, now: datetime,
                     days: int = BASELINE_DAYS) -> Baseline:
    today = datetime.combine(now.date(), datetime.min.time(), tzinfo=UTC)
    rows = db.scalars(
        select(HospitalMetric).where(
            HospitalMetric.department_id == department_id,
            HospitalMetric.timestamp >= today - timedelta(days=days),
            HospitalMetric.timestamp < today,
        )
    ).all()
    band = {(now.hour + d) % 24 for d in (-1, 0, 1)}
    weekend = now.weekday() >= 5
    used = []
    for row in rows:
        ts = as_utc(row.timestamp)
        if ts.hour in band and (ts.weekday() >= 5) == weekend:
            used.append(row)
    if not used:
        return Baseline()
    started = sum(r.consultations_started for r in used)
    weighted = sum(r.avg_wait_min * r.consultations_started for r in used if r.avg_wait_min is not None)
    n = len(used)
    return Baseline(
        samples=n,
        wait_min=round(weighted / started, 1) if started >= BASELINE_MIN_WAITS else None,
        queue_length=round(sum(r.queue_length for r in used) / n, 2),
        doctors=round(sum(r.doctors_on_duty for r in used) / n, 2),
        arrivals=round(sum(r.arrivals for r in used) / n, 2),
    )


def detect(db: Session, now: datetime | None = None, department_id: int | None = None,
           baseline_days: int = BASELINE_DAYS) -> list[BottleneckResult]:
    now = (now or utcnow()).astimezone(UTC)
    return [
        evaluate(state, compute_baseline(db, state.department_id, now, baseline_days))
        for state in gather_states(db, now, department_id)
    ]


def to_response(result: BottleneckResult) -> dict:
    """Plain-dict view of a result, shaped for the API schema."""
    def finding(f: Finding) -> dict:
        return {"category": f.category.value, "metric": f.metric, "current": float(f.current),
                "baseline": f.baseline, "deviation_pct": f.deviation_pct, "threshold": f.threshold,
                "severity": f.severity.value, "message": f.message}

    st, bl = result.state, result.baseline
    return {
        "department_id": st.department_id, "department": st.name,
        "detected": result.detected,
        "severity": result.severity.value if result.severity else None,
        "primary": finding(result.primary) if result.primary else None,
        "contributors": [finding(f) for f in result.contributors],
        "findings": [finding(f) for f in result.findings],
        "recommended_actions": result.recommended_actions,
        "current": {
            "waiting_time_min": None if st.current_wait_min is None else round(st.current_wait_min, 1),
            "wait_observations": st.wait_observations, "queue_length": st.queue_length,
            "doctors_available": st.doctors_available, "arrivals_last_hour": st.arrivals_last_hour,
            "beds_in_service": st.beds_in_service, "beds_available": st.beds_available,
            "bed_occupancy_pct": st.occupancy_pct,
        },
        "baseline": None if bl is None else {
            "samples": bl.samples, "wait_min": bl.wait_min, "queue_length": bl.queue_length,
            "doctors": bl.doctors, "arrivals": bl.arrivals},
    }
