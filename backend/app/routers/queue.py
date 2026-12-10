from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user, require_roles
from app.models import Department, Doctor, Patient, QueueEntry, User
from app.models.enums import AvailabilityStatus, QueueStatus, Role
from app.models.enums import FlowEventType as E
from app.schemas.queue import QueueAdd, QueueItem, QueueUpdate, QueueView
from app.services.audit import log_action
from app.services.errors import BusinessError
from app.services.patient_flow import record_event
from app.services.queue_service import DEFAULT_AVG_CONSULT_MINUTES, estimate_wait_minutes, order_queue

router = APIRouter(prefix="/api/queue", tags=["queue"])

_ON_DUTY = [AvailabilityStatus.AVAILABLE.value, AvailabilityStatus.BUSY.value]
_ACTIVE = [QueueStatus.WAITING.value, QueueStatus.IN_CONSULTATION.value]


def _department(db: Session, department_id: int) -> Department:
    dept = db.get(Department, department_id)
    if dept is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Department not found")
    return dept


def _doctors_on_duty(db: Session, department_id: int) -> int:
    return db.scalar(
        select(func.count()).select_from(Doctor).where(
            Doctor.department_id == department_id, Doctor.availability_status.in_(_ON_DUTY)
        )
    ) or 0


def _items(db: Session, department_id: int, queue_status: QueueStatus) -> list[QueueItem]:
    rows = db.execute(
        select(QueueEntry, Patient)
        .join(Patient, Patient.id == QueueEntry.patient_id)
        .where(QueueEntry.department_id == department_id, QueueEntry.status == queue_status.value)
    ).all()
    patients = {entry.id: patient for entry, patient in rows}
    doctors = _doctors_on_duty(db, department_id)
    items = []
    for index, entry in enumerate(order_queue([entry for entry, _ in rows])):
        patient = patients[entry.id]
        waiting = queue_status == QueueStatus.WAITING
        items.append(
            QueueItem(
                position=index + 1,
                queue_entry_id=entry.id,
                patient_id=patient.id,
                medical_record_number=patient.medical_record_number,
                patient_name=f"{patient.first_name} {patient.last_name}",
                priority=entry.priority,
                arrival_time=entry.arrival_time,
                doctor_id=entry.doctor_id,
                status=entry.status,
                estimated_wait_minutes=estimate_wait_minutes(index, doctors) if waiting else None,
            )
        )
    return items


def _item_for(db: Session, department_id: int, patient_id: int, queue_status: str) -> QueueItem:
    for item in _items(db, department_id, QueueStatus(queue_status)):
        if item.patient_id == patient_id:
            return item
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Queue entry not found")


@router.get("/{department_id}", response_model=QueueView)
def get_queue(
    department_id: int,
    queue_status: QueueStatus = Query(QueueStatus.WAITING, alias="status"),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Priority-ordered queue (EMERGENCY > HIGH > NORMAL > LOW, then earliest arrival)."""
    dept = _department(db, department_id)
    entries = _items(db, department_id, queue_status)
    return QueueView(
        department_id=dept.id,
        department_name=dept.name,
        status=queue_status,
        doctors_on_duty=_doctors_on_duty(db, department_id),
        avg_consult_minutes=DEFAULT_AVG_CONSULT_MINUTES,
        length=len(entries),
        entries=entries,
    )


@router.post("/{department_id}/patients", response_model=QueueItem, status_code=status.HTTP_201_CREATED)
def add_to_queue(
    department_id: int,
    body: QueueAdd,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.ADMIN, Role.STAFF)),
):
    """Records a QUEUED flow event (the patient must be TRIAGED) and creates the queue entry."""
    _department(db, department_id)
    record_event(
        db, body.patient_id, E.QUEUED,
        department_id=department_id, priority=body.priority, appointment_id=body.appointment_id,
    )
    db.commit()
    return _item_for(db, department_id, body.patient_id, QueueStatus.WAITING.value)


@router.put("/{department_id}/patients/{patient_id}", response_model=QueueItem)
def update_queue_entry(
    department_id: int,
    patient_id: int,
    body: QueueUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADMIN, Role.STAFF, Role.DOCTOR)),
):
    """Change priority, assign a doctor, or move the patient through the consultation."""
    _department(db, department_id)
    entry = db.scalar(
        select(QueueEntry)
        .where(
            QueueEntry.department_id == department_id,
            QueueEntry.patient_id == patient_id,
            QueueEntry.status.in_(_ACTIVE),
        )
        .order_by(QueueEntry.id.desc())
    )
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient is not in this department's queue")

    if user.role == Role.DOCTOR.value:
        # Doctors only move a patient through the consultation, nothing else.
        only_consultation = (
            body.priority is None
            and body.doctor_id is None
            and body.status in ("IN_CONSULTATION", "DONE")
        )
        if not only_consultation:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permissions")

    if body.priority is not None:
        if entry.status != QueueStatus.WAITING.value:
            raise BusinessError("Priority can only change while the patient is waiting", 409)
        if entry.priority != body.priority.value:
            # Priority decides who is seen first and is not a flow event, so it is audited here.
            log_action(
                db, user, "CHANGE_QUEUE_PRIORITY", "queue_entry", entry.id,
                {"patient_id": patient_id, "department_id": department_id,
                 "from": entry.priority, "to": body.priority.value},
            )
        entry.priority = body.priority.value
    if body.doctor_id is not None:
        record_event(db, patient_id, E.DOCTOR_ASSIGNED, department_id=department_id, doctor_id=body.doctor_id)
    if body.status == "IN_CONSULTATION":
        record_event(db, patient_id, E.CONSULTATION_STARTED)
    elif body.status == "DONE":
        record_event(db, patient_id, E.CONSULTATION_ENDED)
    elif body.status == "LEFT":
        record_event(db, patient_id, E.DISCHARGED, notes="Left without being seen")

    final_status = entry.status
    db.commit()
    return _item_for(db, department_id, patient_id, final_status)
