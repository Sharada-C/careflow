from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import as_utc, get_db
from app.core.deps import get_current_user, require_roles
from app.models import Admission, Department, Patient, PatientFlowEvent, User
from app.models.enums import AdmissionStatus, Role
from app.models.enums import FlowEventType as E
from app.schemas.flow import (
    FlowEventCreate,
    FlowEventOut,
    FlowSummary,
    TimelineItem,
    VisitMetrics,
    VisitOut,
)
from app.services.errors import BusinessError
from app.services.patient_flow import (
    allowed_next,
    record_event,
    split_visits,
    visit_end,
    visit_metrics,
)

router = APIRouter(prefix="/api/patient-flow", tags=["patient-flow"])

# Clinical events a doctor may record; everything else is front-desk/staff work.
_DOCTOR_EVENTS = {
    E.CONSULTATION_STARTED, E.CONSULTATION_ENDED, E.TEST_STARTED, E.TEST_COMPLETED,
    E.TREATMENT_STARTED,
}


def _require_patient(db: Session, patient_id: int) -> Patient:
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient not found")
    return patient


@router.post("/events", response_model=FlowEventOut, status_code=status.HTTP_201_CREATED)
def create_event(
    body: FlowEventCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADMIN, Role.STAFF, Role.DOCTOR)),
):
    """Record one step of the patient journey. Invalid transitions return 409."""
    et = body.event_type
    if user.role == Role.DOCTOR.value and et not in _DOCTOR_EVENTS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permissions")
    if et == E.ADMITTED:
        raise BusinessError("Admit patients with POST /api/admissions", 409)
    if et != E.QUEUED and (body.priority is not None or body.appointment_id is not None):
        raise BusinessError("priority and appointment_id are only valid for QUEUED", 422)
    if et == E.DISCHARGED and db.scalar(
        select(Admission.id).where(
            Admission.patient_id == body.patient_id,
            Admission.status == AdmissionStatus.ACTIVE.value,
        )
    ):
        raise BusinessError(
            "Patient has an active admission; use POST /api/admissions/{id}/discharge", 409
        )

    event = record_event(
        db,
        body.patient_id,
        et,
        timestamp=body.timestamp,
        department_id=body.department_id,
        doctor_id=body.doctor_id,
        notes=body.notes,
        priority=body.priority,
        appointment_id=body.appointment_id,
    )
    db.commit()
    db.refresh(event)
    return event


def _events(db: Session, patient_id: int) -> list[PatientFlowEvent]:
    return list(
        db.scalars(
            select(PatientFlowEvent)
            .where(PatientFlowEvent.patient_id == patient_id)
            .order_by(PatientFlowEvent.timestamp, PatientFlowEvent.id)
        )
    )


@router.get("/{patient_id}", response_model=FlowSummary)
def flow_summary(patient_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Current state, allowed next events, and per-visit waiting/treatment metrics."""
    _require_patient(db, patient_id)
    events = _events(db, patient_id)
    pairs = [(E(e.event_type), as_utc(e.timestamp)) for e in events]
    visits = [
        VisitOut(
            arrived_at=stamps.get(E.ARRIVED),
            ended_at=visit_end(stamps),
            metrics=VisitMetrics(**visit_metrics(stamps)),
        )
        for stamps in split_visits(pairs)
    ]
    current = pairs[-1][0] if pairs else None
    return FlowSummary(
        patient_id=patient_id,
        current_state=current,
        allowed_next=sorted(allowed_next(current), key=lambda e: e.value),
        visits=visits,
    )


@router.get("/{patient_id}/timeline", response_model=list[TimelineItem])
def timeline(patient_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    _require_patient(db, patient_id)
    rows = db.execute(
        select(PatientFlowEvent, Department.name)
        .outerjoin(Department, Department.id == PatientFlowEvent.department_id)
        .where(PatientFlowEvent.patient_id == patient_id)
        .order_by(PatientFlowEvent.timestamp, PatientFlowEvent.id)
    ).all()
    return [
        TimelineItem(
            id=e.id,
            timestamp=e.timestamp,
            event_type=e.event_type,
            department_id=e.department_id,
            department_name=name,
            doctor_id=e.doctor_id,
            notes=e.notes,
        )
        for e, name in rows
    ]
