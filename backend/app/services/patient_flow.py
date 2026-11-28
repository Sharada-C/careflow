"""Patient-flow state machine and journey metrics.

Every state change for a patient goes through `record_event`, which is the single place that
validates transitions and keeps the queue and appointments in sync with the flow log.
"""

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import as_utc, utcnow
from app.models import Appointment, Department, Doctor, Patient, PatientFlowEvent, QueueEntry
from app.models.enums import AppointmentStatus, Priority, QueueStatus
from app.models.enums import FlowEventType as E
from app.services.errors import BusinessError

# current state (latest event type, or None for a brand-new patient) -> allowed next events.
# DISCHARGED is the end of a visit, so the next visit starts again with ARRIVED.
TRANSITIONS: dict[E | None, set[E]] = {
    None: {E.ARRIVED},
    E.DISCHARGED: {E.ARRIVED},
    E.ARRIVED: {E.REGISTERED},
    E.REGISTERED: {E.TRIAGED},
    E.TRIAGED: {E.QUEUED},
    # DISCHARGED straight from the queue models "left without being seen".
    E.QUEUED: {E.DOCTOR_ASSIGNED, E.DISCHARGED},
    E.DOCTOR_ASSIGNED: {E.CONSULTATION_STARTED, E.DISCHARGED},
    E.CONSULTATION_STARTED: {E.CONSULTATION_ENDED},
    E.CONSULTATION_ENDED: {E.TEST_STARTED, E.TREATMENT_STARTED, E.ADMITTED, E.DISCHARGED},
    E.TEST_STARTED: {E.TEST_COMPLETED},
    E.TEST_COMPLETED: {E.TEST_STARTED, E.TREATMENT_STARTED, E.ADMITTED, E.DISCHARGED},
    E.TREATMENT_STARTED: {E.TEST_STARTED, E.ADMITTED, E.DISCHARGED},
    E.ADMITTED: {E.DISCHARGED},
}

# Events that carry the department/doctor forward from the previous event if not given.
_INHERIT = {
    E.DOCTOR_ASSIGNED, E.CONSULTATION_STARTED, E.CONSULTATION_ENDED, E.TEST_STARTED,
    E.TEST_COMPLETED, E.TREATMENT_STARTED, E.ADMITTED, E.DISCHARGED,
}
_ACTIVE_QUEUE = [QueueStatus.WAITING.value, QueueStatus.IN_CONSULTATION.value]


def allowed_next(current: E | None) -> set[E]:
    return TRANSITIONS.get(current, set())


def lock_patient(db: Session, patient_id: int) -> Patient:
    """Row-lock the patient so concurrent events/admissions for one patient are serialized."""
    patient = db.scalar(select(Patient).where(Patient.id == patient_id).with_for_update())
    if patient is None:
        raise BusinessError("Patient not found", 404)
    return patient


def latest_event(db: Session, patient_id: int) -> PatientFlowEvent | None:
    return db.scalar(
        select(PatientFlowEvent)
        .where(PatientFlowEvent.patient_id == patient_id)
        .order_by(PatientFlowEvent.timestamp.desc(), PatientFlowEvent.id.desc())
        .limit(1)
    )


def current_state(db: Session, patient_id: int) -> E | None:
    last = latest_event(db, patient_id)
    return E(last.event_type) if last else None


def _active_entry(db: Session, patient_id: int) -> QueueEntry | None:
    return db.scalar(
        select(QueueEntry)
        .where(QueueEntry.patient_id == patient_id, QueueEntry.status.in_(_ACTIVE_QUEUE))
        .order_by(QueueEntry.id.desc())
        .limit(1)
    )


def record_event(
    db: Session,
    patient_id: int,
    event_type: E,
    *,
    timestamp: datetime | None = None,
    department_id: int | None = None,
    doctor_id: int | None = None,
    notes: str | None = None,
    priority: Priority | None = None,
    appointment_id: int | None = None,
) -> PatientFlowEvent:
    """Validate and append one flow event. Does not commit; the caller owns the transaction."""
    patient = lock_patient(db, patient_id)
    if not patient.is_active:
        raise BusinessError("Patient is deactivated", 409)

    now = utcnow()
    ts = as_utc(timestamp) if timestamp else now
    if ts > now + timedelta(minutes=1):
        raise BusinessError("Event timestamp is in the future", 422)

    last = latest_event(db, patient_id)
    current = E(last.event_type) if last else None
    if event_type not in allowed_next(current):
        allowed = ", ".join(sorted(e.value for e in allowed_next(current))) or "none"
        raise BusinessError(
            f"Invalid transition {current.value if current else 'START'} -> {event_type.value}. "
            f"Allowed next events: {allowed}",
            409,
        )
    if last and ts < as_utc(last.timestamp):
        raise BusinessError("Event timestamp is earlier than the patient's previous event", 409)

    if last and event_type in _INHERIT:
        department_id = department_id or last.department_id
        doctor_id = doctor_id or last.doctor_id

    if event_type == E.QUEUED and department_id is None:
        raise BusinessError("department_id is required for QUEUED", 422)
    if event_type == E.DOCTOR_ASSIGNED and doctor_id is None:
        raise BusinessError("doctor_id is required for DOCTOR_ASSIGNED", 422)
    if department_id is not None:
        dept = db.get(Department, department_id)
        if dept is None or not dept.active:
            raise BusinessError("Department does not exist or is inactive", 400)
    if doctor_id is not None and db.get(Doctor, doctor_id) is None:
        raise BusinessError("Doctor not found", 400)

    event = PatientFlowEvent(
        patient_id=patient_id,
        event_type=event_type.value,
        timestamp=ts,
        department_id=department_id,
        doctor_id=doctor_id,
        notes=notes,
    )
    db.add(event)
    db.flush()
    _apply_side_effects(db, event, event_type, ts, priority, appointment_id)
    return event


def _set_appointment(db: Session, appointment_id: int | None, status: AppointmentStatus) -> None:
    if appointment_id is not None:
        appt = db.get(Appointment, appointment_id)
        if appt is not None:
            appt.status = status.value


def _apply_side_effects(
    db: Session,
    event: PatientFlowEvent,
    event_type: E,
    ts: datetime,
    priority: Priority | None,
    appointment_id: int | None,
) -> None:
    pid = event.patient_id
    if event_type == E.QUEUED:
        if _active_entry(db, pid) is not None:
            raise BusinessError("Patient is already in a queue", 409)
        if appointment_id is not None:
            appt = db.get(Appointment, appointment_id)
            if appt is None or appt.patient_id != pid or appt.department_id != event.department_id:
                raise BusinessError("Appointment does not match this patient and department", 400)
            if appt.status not in (AppointmentStatus.SCHEDULED.value, AppointmentStatus.CHECKED_IN.value):
                raise BusinessError(f"Appointment is {appt.status} and cannot be queued", 409)
            appt.status = AppointmentStatus.WAITING.value
        arrived = db.scalar(
            select(func.max(PatientFlowEvent.timestamp)).where(
                PatientFlowEvent.patient_id == pid, PatientFlowEvent.event_type == E.ARRIVED.value
            )
        )
        db.add(
            QueueEntry(
                department_id=event.department_id,
                patient_id=pid,
                appointment_id=appointment_id,
                priority=Priority(priority or Priority.NORMAL).value,
                arrival_time=arrived or ts,
                status=QueueStatus.WAITING.value,
            )
        )
        return

    if event_type not in {E.DOCTOR_ASSIGNED, E.CONSULTATION_STARTED, E.CONSULTATION_ENDED, E.DISCHARGED}:
        return

    entry = _active_entry(db, pid)
    if entry is None:
        if event_type == E.DISCHARGED:
            return  # discharged after the queue part of the visit is already over
        raise BusinessError("Patient has no active queue entry", 409)

    if event_type == E.DOCTOR_ASSIGNED:
        doctor = db.get(Doctor, event.doctor_id)
        if doctor.department_id != entry.department_id:
            raise BusinessError("Doctor does not belong to the queue's department", 400)
        entry.doctor_id = doctor.id
    elif event_type == E.CONSULTATION_STARTED:
        entry.status = QueueStatus.IN_CONSULTATION.value
        _set_appointment(db, entry.appointment_id, AppointmentStatus.IN_CONSULTATION)
    elif event_type == E.CONSULTATION_ENDED:
        entry.status = QueueStatus.DONE.value
        _set_appointment(db, entry.appointment_id, AppointmentStatus.COMPLETED)
    elif event_type == E.DISCHARGED:
        seen = entry.status == QueueStatus.IN_CONSULTATION.value
        entry.status = QueueStatus.DONE.value if seen else QueueStatus.LEFT.value


# --------------------------------------------------------------------------- metrics (pure)


def split_visits(events: list[tuple[E, datetime]]) -> list[dict[E, datetime]]:
    """Group chronologically ordered events into visits (a new visit starts at each ARRIVED).

    Each visit maps event type -> timestamp of its first occurrence in that visit.
    """
    visits: list[dict[E, datetime]] = []
    for event_type, ts in events:
        if event_type == E.ARRIVED or not visits:
            visits.append({})
        visits[-1].setdefault(event_type, ts)
    return visits


def _minutes(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return round((as_utc(end) - as_utc(start)).total_seconds() / 60, 1)


def visit_end(stamps: dict[E, datetime]) -> datetime | None:
    """A visit ends at admission (the ED journey is over) or, failing that, at discharge."""
    return stamps.get(E.ADMITTED) or stamps.get(E.DISCHARGED)


def visit_metrics(stamps: dict[E, datetime]) -> dict[str, float | bool | None]:
    end = visit_end(stamps)
    return {
        "registration_wait_min": _minutes(stamps.get(E.ARRIVED), stamps.get(E.REGISTERED)),
        "triage_wait_min": _minutes(stamps.get(E.REGISTERED), stamps.get(E.TRIAGED)),
        "doctor_wait_min": _minutes(stamps.get(E.QUEUED), stamps.get(E.CONSULTATION_STARTED)),
        "consultation_min": _minutes(
            stamps.get(E.CONSULTATION_STARTED), stamps.get(E.CONSULTATION_ENDED)
        ),
        "treatment_min": _minutes(stamps.get(E.TREATMENT_STARTED), end),
        "total_journey_min": _minutes(stamps.get(E.ARRIVED), end),
        "completed": end is not None,
    }
