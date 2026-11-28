"""Operational analytics, computed from the same tables the API writes to.

Design notes
- Counts and groupings are SQL. Pairing "queued -> consultation started" for waiting times needs
  per-patient event order, so one narrow indexed query feeds a single in-Python pass
  (`fetch_visits`); this also keeps the code identical on PostgreSQL and SQLite.
- Everything is UTC. A "day" is a UTC calendar day.
- Waiting time = QUEUED -> CONSULTATION_STARTED (time in the doctor queue). Registration and
  triage waits are reported per patient by /api/patient-flow/{id}.
- The LLM never computes any of this (Day 4): it only explains these numbers.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import as_utc, utcnow
from app.models import (
    Admission,
    Alert,
    Bed,
    Department,
    Doctor,
    HospitalMetric,
    Patient,
    PatientFlowEvent,
    QueueEntry,
)
from app.models.enums import (
    AlertStatus,
    AvailabilityStatus,
    BedStatus,
    QueueStatus,
)
from app.models.enums import (
    FlowEventType as E,
)
from app.services.errors import BusinessError

ON_DUTY = [AvailabilityStatus.AVAILABLE.value, AvailabilityStatus.BUSY.value]
LOOKAHEAD = timedelta(hours=12)       # a visit queued before `end` may start its consult after it
MAX_RANGE_DAYS = 366
MAX_HOURLY_RANGE_DAYS = 14
_VISIT_EVENTS = [
    E.ARRIVED, E.QUEUED, E.CONSULTATION_STARTED, E.CONSULTATION_ENDED, E.TREATMENT_STARTED,
    E.ADMITTED, E.DISCHARGED,
]


# --------------------------------------------------------------------------- ranges


def parse_range(date_from: date | None, date_to: date | None, now: datetime | None = None):
    """Inclusive UTC date range -> (start, end, effective_end, span_days). Defaults to today."""
    now = now or utcnow()
    today = now.date()
    date_from = date_from or date_to or today
    date_to = date_to or today
    if date_to < date_from:
        raise BusinessError("date_to must not be before date_from", 422)
    if (date_to - date_from).days + 1 > MAX_RANGE_DAYS:
        raise BusinessError(f"Range is limited to {MAX_RANGE_DAYS} days", 422)
    start = datetime.combine(date_from, datetime.min.time(), tzinfo=UTC)
    end = datetime.combine(date_to + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    effective_end = min(end, now)
    if effective_end <= start:
        effective_end = start + timedelta(hours=1)   # range entirely in the future
    span_days = max((effective_end - start).total_seconds() / 86400.0, 1 / 24)
    return start, end, effective_end, span_days


# --------------------------------------------------------------------------- visit pairing


@dataclass(slots=True)
class VisitRec:
    patient_id: int
    arrived: datetime | None = None
    queued: datetime | None = None
    queue_dept: int | None = None
    doctor_id: int | None = None
    consult_start: datetime | None = None
    consult_end: datetime | None = None
    treatment_start: datetime | None = None
    treatment_end: datetime | None = None
    left_at: datetime | None = None

    @property
    def wait_min(self) -> float | None:
        if self.queued is None or self.consult_start is None:
            return None
        return (self.consult_start - self.queued).total_seconds() / 60.0


def fetch_visits(db: Session, since: datetime, until: datetime) -> list[VisitRec]:
    """Reconstruct visits from flow events in [since, until). A visit starts at ARRIVED (or at a
    QUEUED that isn't part of an already-queued visit). Visits are returned unfiltered; callers
    choose their own membership rule (queued in range, consult started in range, ...)."""
    rows = db.execute(
        select(
            PatientFlowEvent.patient_id, PatientFlowEvent.event_type, PatientFlowEvent.timestamp,
            PatientFlowEvent.department_id, PatientFlowEvent.doctor_id,
        )
        .where(
            PatientFlowEvent.event_type.in_([e.value for e in _VISIT_EVENTS]),
            PatientFlowEvent.timestamp >= since,
            PatientFlowEvent.timestamp < until,
        )
        .order_by(PatientFlowEvent.patient_id, PatientFlowEvent.timestamp, PatientFlowEvent.id)
    ).all()

    visits: list[VisitRec] = []
    current: VisitRec | None = None
    last_patient = None
    for patient_id, etype, ts, dept_id, doctor_id in rows:
        ts = as_utc(ts)
        if patient_id != last_patient:
            current, last_patient = None, patient_id
        if etype == E.ARRIVED.value:
            current = VisitRec(patient_id, arrived=ts)
            visits.append(current)
        elif etype == E.QUEUED.value:
            if current is None or current.queued is not None:
                current = VisitRec(patient_id)
                visits.append(current)
            current.queued, current.queue_dept = ts, dept_id
        elif current is None or current.queued is None:
            continue   # event from a visit that began before the window
        elif etype == E.CONSULTATION_STARTED.value and current.consult_start is None:
            current.consult_start, current.doctor_id = ts, doctor_id
        elif etype == E.CONSULTATION_ENDED.value and current.consult_end is None:
            current.consult_end = ts
        elif etype == E.TREATMENT_STARTED.value and current.treatment_start is None:
            current.treatment_start = ts
        elif etype in (E.ADMITTED.value, E.DISCHARGED.value):
            if current.treatment_start and current.treatment_end is None:
                current.treatment_end = ts
            if etype == E.DISCHARGED.value and current.consult_start is None and not current.left_at:
                current.left_at = ts   # left without being seen
    return visits


# --------------------------------------------------------------------------- pure helpers


def mean(values: list[float]) -> float | None:
    return round(float(np.mean(values)), 1) if values else None


def percentile(values: list[float], q: float) -> float | None:
    return round(float(np.percentile(values, q)), 1) if values else None


def pct(part: float, whole: float) -> float | None:
    return round(100.0 * part / whole, 1) if whole else None


def bucket_key(ts: datetime, granularity: str) -> str:
    ts = as_utc(ts)
    if granularity == "hour":
        return ts.strftime("%Y-%m-%dT%H:00:00Z")
    return ts.strftime("%Y-%m-%d")


def bucket_starts(start: datetime, end: datetime, granularity: str) -> list[str]:
    step = timedelta(hours=1) if granularity == "hour" else timedelta(days=1)
    keys, cur = [], start
    while cur < end:
        keys.append(bucket_key(cur, granularity))
        cur += step
    return keys


def check_granularity(granularity: str, start: datetime, end: datetime) -> None:
    if granularity == "hour" and (end - start).days + 1 > MAX_HOURLY_RANGE_DAYS:
        raise BusinessError(f"Hourly data is limited to {MAX_HOURLY_RANGE_DAYS} days", 422)


def _department(db: Session, department_id: int) -> Department:
    dept = db.get(Department, department_id)
    if dept is None:
        raise BusinessError("Department not found", 404)
    return dept


def _in_range(ts: datetime | None, start: datetime, end: datetime) -> bool:
    return ts is not None and start <= ts < end


# --------------------------------------------------------------------------- live state


def beds_now(db: Session, department_id: int | None = None) -> dict:
    stmt = select(Bed.status, func.count()).group_by(Bed.status)
    if department_id is not None:
        stmt = stmt.where(Bed.department_id == department_id)
    counts = {status: n for status, n in db.execute(stmt).all()}
    total = sum(counts.values())
    occupied = counts.get(BedStatus.OCCUPIED.value, 0)
    maintenance = counts.get(BedStatus.MAINTENANCE.value, 0)
    in_service = total - maintenance
    return {
        "total": total, "occupied": occupied, "available": counts.get(BedStatus.AVAILABLE.value, 0),
        "reserved": counts.get(BedStatus.RESERVED.value, 0), "maintenance": maintenance,
        "occupancy_pct": pct(occupied, in_service),
    }


def queue_lengths_now(db: Session) -> dict[int, int]:
    rows = db.execute(
        select(QueueEntry.department_id, func.count())
        .where(QueueEntry.status == QueueStatus.WAITING.value)
        .group_by(QueueEntry.department_id)
    ).all()
    return {dept: n for dept, n in rows}


def doctors_on_duty_now(db: Session) -> dict[int, int]:
    rows = db.execute(
        select(Doctor.department_id, func.count())
        .where(Doctor.availability_status.in_(ON_DUTY)).group_by(Doctor.department_id)
    ).all()
    return {dept: n for dept, n in rows}


# --------------------------------------------------------------------------- hospital level


def hospital_summary(db: Session, start: datetime, end: datetime, span_days: float,
                     now: datetime | None = None) -> dict:
    now = now or utcnow()

    def count_events(event: E) -> int:
        return db.scalar(
            select(func.count()).select_from(PatientFlowEvent).where(
                PatientFlowEvent.event_type == event.value,
                PatientFlowEvent.timestamp >= start, PatientFlowEvent.timestamp < end,
            )
        ) or 0

    arrivals, admissions, discharges = (
        count_events(E.ARRIVED), count_events(E.ADMITTED), count_events(E.DISCHARGED)
    )
    visits = fetch_visits(db, start - LOOKAHEAD, end + LOOKAHEAD)
    in_range = [v for v in visits if _in_range(v.queued, start, end)]
    waits = [v.wait_min for v in in_range if v.wait_min is not None]
    treatments = [
        (v.treatment_end - v.treatment_start).total_seconds() / 60.0
        for v in visits if _in_range(v.treatment_start, start, end) and v.treatment_end
    ]

    stays = [
        (as_utc(d) - as_utc(a)).total_seconds() / 86400.0
        for a, d in db.execute(
            select(Admission.admission_time, Admission.actual_discharge).where(
                Admission.actual_discharge >= start, Admission.actual_discharge < end
            )
        ).all()
    ]

    ed = db.scalar(select(Department).where(Department.name == "Emergency"))
    emergency = None
    if ed is not None:
        ed_visits = sum(1 for v in in_range if v.queue_dept == ed.id)
        emergency = {
            "department_id": ed.id,
            "waiting_now": queue_lengths_now(db).get(ed.id, 0),
            "doctors_available_now": doctors_on_duty_now(db).get(ed.id, 0),
            "share_of_visits_pct": pct(ed_visits, len(in_range)),
            "avg_wait_min": mean([v.wait_min for v in in_range
                                  if v.queue_dept == ed.id and v.wait_min is not None]),
        }

    return {
        "range": {"from": start.date(), "to": (end - timedelta(days=1)).date(), "days": round(span_days, 2)},
        "total_patients": db.scalar(select(func.count()).select_from(Patient)
                                    .where(Patient.is_active.is_(True))) or 0,
        "arrivals": arrivals,
        "admissions": admissions,
        "discharges": discharges,
        "admission_rate_pct": pct(admissions, arrivals),
        "admissions_per_day": round(admissions / span_days, 1),
        "discharges_per_day": round(discharges / span_days, 1),
        "avg_waiting_time_min": mean(waits),
        "avg_treatment_time_min": mean(treatments),
        "avg_length_of_stay_days": round(float(np.mean(stays)), 2) if stays else None,
        "left_without_being_seen": sum(1 for v in in_range if v.left_at is not None),
        "queue_length_now": sum(queue_lengths_now(db).values()),
        "bed_occupancy": beds_now(db),
        "emergency": emergency,
        "active_alerts": db.scalar(select(func.count()).select_from(Alert)
                                   .where(Alert.status == AlertStatus.ACTIVE.value)) or 0,
        "as_of": now,
    }


# --------------------------------------------------------------------------- department level


def doctor_capacity_minutes(db: Session, department_id: int, start: datetime, end: datetime):
    """Doctor-minutes available = sum of doctors_on_duty over the hourly snapshots."""
    total = db.scalar(
        select(func.sum(HospitalMetric.doctors_on_duty)).where(
            HospitalMetric.department_id == department_id,
            HospitalMetric.timestamp >= start, HospitalMetric.timestamp < end,
        )
    )
    return None if total is None else float(total) * 60.0


def department_summary(db: Session, start: datetime, end: datetime, effective_end: datetime,
                       span_days: float) -> list[dict]:
    visits = fetch_visits(db, start - LOOKAHEAD, end + LOOKAHEAD)
    queues, docs = queue_lengths_now(db), doctors_on_duty_now(db)
    out = []
    for dept in db.scalars(select(Department).where(Department.active.is_(True)).order_by(Department.id)):
        mine = [v for v in visits if v.queue_dept == dept.id and _in_range(v.queued, start, end)]
        waits = [v.wait_min for v in mine if v.wait_min is not None]
        consults = [
            (v.consult_end - v.consult_start).total_seconds() / 60.0
            for v in visits
            if v.queue_dept == dept.id and _in_range(v.consult_start, start, end) and v.consult_end
        ]
        completed = sum(1 for v in visits if v.queue_dept == dept.id
                        and _in_range(v.consult_end, start, end))
        capacity = doctor_capacity_minutes(db, dept.id, start, effective_end)
        utilization = pct(sum(consults), capacity) if capacity else None
        beds = beds_now(db, dept.id)
        out.append({
            "department_id": dept.id, "name": dept.name,
            "patient_volume": len(mine),
            "avg_waiting_time_min": mean(waits),
            "p90_waiting_time_min": percentile(waits, 90),
            "avg_consultation_min": mean(consults),
            "throughput_per_day": round(completed / span_days, 1),
            "doctor_utilization_pct": min(utilization, 100.0) if utilization is not None else None,
            "queue_length_now": queues.get(dept.id, 0),
            "doctors_available_now": docs.get(dept.id, 0),
            "beds_total": beds["total"], "beds_occupied": beds["occupied"],
            "bed_occupancy_pct": beds["occupancy_pct"] if beds["total"] else None,
        })
    return out


# --------------------------------------------------------------------------- series


def waiting_time_series(db: Session, start: datetime, end: datetime, department_id: int | None,
                        granularity: str) -> dict:
    if department_id is not None:
        _department(db, department_id)
    check_granularity(granularity, start, end)
    visits = fetch_visits(db, start, end + LOOKAHEAD)
    waits: dict[str, list[float]] = {key: [] for key in bucket_starts(start, end, granularity)}
    everything: list[float] = []
    for v in visits:
        if v.wait_min is None or not _in_range(v.queued, start, end):
            continue
        if department_id is not None and v.queue_dept != department_id:
            continue
        waits[bucket_key(v.queued, granularity)].append(v.wait_min)
        everything.append(v.wait_min)
    return {
        "granularity": granularity, "department_id": department_id,
        "overall": {"avg_min": mean(everything), "p90_min": percentile(everything, 90),
                    "count": len(everything)},
        "series": [{"bucket": k, "avg_wait_min": mean(w), "p90_wait_min": percentile(w, 90),
                    "count": len(w)} for k, w in waits.items()],
    }


def patient_volume_series(db: Session, start: datetime, end: datetime, department_id: int | None,
                          granularity: str) -> dict:
    if department_id is not None:
        _department(db, department_id)
    check_granularity(granularity, start, end)
    buckets = {k: {"arrivals": 0, "admissions": 0, "discharges": 0}
               for k in bucket_starts(start, end, granularity)}

    def timestamps(event: E):
        stmt = select(PatientFlowEvent.timestamp).where(
            PatientFlowEvent.event_type == event.value,
            PatientFlowEvent.timestamp >= start, PatientFlowEvent.timestamp < end,
        )
        if department_id is not None:
            stmt = stmt.where(PatientFlowEvent.department_id == department_id)
        return db.scalars(stmt)

    # Arrivals carry no department until QUEUED, so a department view counts its queued visits.
    for ts in timestamps(E.QUEUED if department_id is not None else E.ARRIVED):
        buckets[bucket_key(ts, granularity)]["arrivals"] += 1
    for ts in timestamps(E.ADMITTED):
        buckets[bucket_key(ts, granularity)]["admissions"] += 1
    for ts in timestamps(E.DISCHARGED):
        buckets[bucket_key(ts, granularity)]["discharges"] += 1
    return {
        "granularity": granularity, "department_id": department_id,
        "totals": {k: sum(b[k] for b in buckets.values()) for k in ("arrivals", "admissions", "discharges")},
        "series": [{"bucket": k, **v} for k, v in buckets.items()],
    }


def bed_occupancy_series(db: Session, start: datetime, end: datetime, effective_end: datetime,
                         department_id: int | None) -> dict:
    if department_id is not None:
        _department(db, department_id)
    stmt = select(Admission.admission_time, Admission.actual_discharge).where(
        Admission.admission_time < effective_end,
        (Admission.actual_discharge.is_(None)) | (Admission.actual_discharge > start),
    )
    bed_stmt = select(func.count()).select_from(Bed)
    if department_id is not None:
        stmt = stmt.where(Admission.department_id == department_id)
        bed_stmt = bed_stmt.where(Bed.department_id == department_id)
    intervals = [(as_utc(a), as_utc(d) if d else None) for a, d in db.execute(stmt).all()]
    total_beds = db.scalar(bed_stmt) or 0

    series, day_start = [], start
    while day_start < effective_end:
        day_end = min(day_start + timedelta(days=1), effective_end)
        minutes = (day_end - day_start).total_seconds() / 60.0
        occupied_minutes = 0.0
        for admitted, discharged in intervals:
            lo, hi = max(admitted, day_start), min(discharged or day_end, day_end)
            if hi > lo:
                occupied_minutes += (hi - lo).total_seconds() / 60.0
        avg_occupied = occupied_minutes / minutes
        series.append({
            "bucket": day_start.strftime("%Y-%m-%d"),
            "avg_occupied_beds": round(avg_occupied, 1), "total_beds": total_beds,
            "occupancy_pct": pct(avg_occupied, total_beds),
        })
        day_start += timedelta(days=1)

    by_department = []
    for dept in db.scalars(select(Department).where(Department.active.is_(True)).order_by(Department.id)):
        beds = beds_now(db, dept.id)
        if beds["total"]:
            by_department.append({"department_id": dept.id, "name": dept.name, **beds})
    return {"department_id": department_id, "series": series, "current": beds_now(db, department_id),
            "current_by_department": by_department,
            "note": "History uses today's bed inventory as the denominator."}


# --------------------------------------------------------------------------- live snapshot


def record_snapshot(db: Session, now: datetime | None = None) -> int:
    """Upsert one hospital_metrics row per department for the current hour from live data.

    Point-in-time fields (queue, doctors, beds) are read now; arrivals / waits cover the last
    60 minutes. Calling it more than once in an hour just refreshes that hour's row. Run it
    from cron (e.g. every 15 minutes) to keep baselines growing on a live system.
    """
    now = (now or utcnow()).astimezone(UTC)
    hour = now.replace(minute=0, second=0, microsecond=0)
    since = now - timedelta(minutes=60)
    visits = fetch_visits(db, since - timedelta(hours=8), now + timedelta(seconds=1))
    queues, docs = queue_lengths_now(db), doctors_on_duty_now(db)
    written = 0
    for dept in db.scalars(select(Department).where(Department.active.is_(True))):
        arrivals = sum(1 for v in visits if v.queue_dept == dept.id and v.queued and v.queued >= since)
        started = [v.wait_min for v in visits if v.queue_dept == dept.id
                   and v.consult_start and v.consult_start >= since and v.wait_min is not None]
        beds = beds_now(db, dept.id)
        row = db.scalar(select(HospitalMetric).where(
            HospitalMetric.timestamp == hour, HospitalMetric.department_id == dept.id))
        if row is None:
            row = HospitalMetric(timestamp=hour, department_id=dept.id)
            db.add(row)
        row.queue_length = queues.get(dept.id, 0)
        row.doctors_on_duty = docs.get(dept.id, 0)
        row.arrivals = arrivals
        row.consultations_started = len(started)
        row.avg_wait_min = mean(started)
        row.occupied_beds = beds["occupied"]
        row.total_beds = beds["total"]
        written += 1
    return written
