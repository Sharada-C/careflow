from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db, utcnow
from app.core.deps import get_current_user, require_roles
from app.models import Appointment, Department, Doctor, Patient, User
from app.models.enums import AppointmentStatus, Role
from app.schemas.appointment import AppointmentCreate, AppointmentOut, AppointmentUpdate
from app.schemas.common import Page
from app.services.appointment_service import TERMINAL, can_transition, check_doctor_capacity
from app.services.audit import log_action
from app.services.errors import BusinessError

router = APIRouter(prefix="/api/appointments", tags=["appointments"])

_DOCTOR_MAY_SET = {AppointmentStatus.IN_CONSULTATION, AppointmentStatus.COMPLETED}
_NOT_NULL = ("appointment_date", "status", "priority")


def _get_or_404(db: Session, appointment_id: int) -> Appointment:
    appt = db.get(Appointment, appointment_id)
    if appt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Appointment not found")
    return appt


def _valid_doctor(db: Session, doctor_id: int, department_id: int) -> Doctor:
    doctor = db.get(Doctor, doctor_id)
    if doctor is None:
        raise BusinessError("Doctor not found", 400)
    if doctor.department_id != department_id:
        raise BusinessError("Doctor does not belong to that department", 400)
    return doctor


@router.post("", response_model=AppointmentOut, status_code=status.HTTP_201_CREATED)
def create_appointment(
    body: AppointmentCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADMIN, Role.STAFF)),
):
    patient = db.get(Patient, body.patient_id)
    if patient is None or not patient.is_active:
        raise BusinessError("Patient not found or deactivated", 400)
    dept = db.get(Department, body.department_id)
    if dept is None or not dept.active:
        raise BusinessError("Department does not exist or is inactive", 400)
    # One day of slack so a user in a timezone behind UTC can still book "today".
    if body.appointment_date < utcnow().date() - timedelta(days=1):
        raise BusinessError("appointment_date is in the past", 422)
    if body.doctor_id is not None:
        doctor = _valid_doctor(db, body.doctor_id, body.department_id)
        check_doctor_capacity(db, doctor, body.appointment_date)

    appt = Appointment(
        **body.model_dump(exclude={"priority"}),
        priority=body.priority.value,
        status=AppointmentStatus.SCHEDULED.value,
    )
    db.add(appt)
    db.flush()
    log_action(db, user, "CREATE_APPOINTMENT", "appointment", appt.id, {"patient_id": patient.id})
    db.commit()
    db.refresh(appt)
    return appt


@router.get("", response_model=Page[AppointmentOut])
def list_appointments(
    date_from: date | None = None,
    date_to: date | None = None,
    department_id: int | None = None,
    doctor_id: int | None = None,
    patient_id: int | None = None,
    status_: AppointmentStatus | None = Query(None, alias="status"),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    stmt = select(Appointment)
    if date_from:
        stmt = stmt.where(Appointment.appointment_date >= date_from)
    if date_to:
        stmt = stmt.where(Appointment.appointment_date <= date_to)
    if department_id:
        stmt = stmt.where(Appointment.department_id == department_id)
    if doctor_id:
        stmt = stmt.where(Appointment.doctor_id == doctor_id)
    if patient_id:
        stmt = stmt.where(Appointment.patient_id == patient_id)
    if status_:
        stmt = stmt.where(Appointment.status == status_.value)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(Appointment.appointment_date, Appointment.scheduled_time, Appointment.id)
        .offset((page - 1) * size)
        .limit(size)
    ).all()
    return Page(items=rows, total=total, page=page, size=size)


@router.get("/{appointment_id}", response_model=AppointmentOut)
def get_appointment(
    appointment_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)
):
    return _get_or_404(db, appointment_id)


@router.put("/{appointment_id}", response_model=AppointmentOut)
def update_appointment(
    appointment_id: int,
    body: AppointmentUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADMIN, Role.STAFF, Role.DOCTOR)),
):
    appt = _get_or_404(db, appointment_id)
    changes = body.model_dump(exclude_unset=True)

    if user.role == Role.DOCTOR.value:
        # Doctors only move an appointment through the consultation stages.
        if set(changes) - {"status"} or body.status not in _DOCTOR_MAY_SET:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient permissions")
    if any(k in changes and changes[k] is None for k in _NOT_NULL):
        raise BusinessError(f"{', '.join(_NOT_NULL)} cannot be null", 422)

    current = AppointmentStatus(appt.status)
    if current in TERMINAL:
        raise BusinessError(f"Appointment is {current.value} and can no longer be changed", 409)
    if body.status is not None and body.status != current and not can_transition(current, body.status):
        raise BusinessError(f"Cannot change status from {current.value} to {body.status.value}", 409)

    new_doctor_id = changes.get("doctor_id", appt.doctor_id)
    new_date = changes.get("appointment_date", appt.appointment_date)
    if new_doctor_id is not None and ({"doctor_id", "appointment_date"} & set(changes)):
        doctor = _valid_doctor(db, new_doctor_id, appt.department_id)
        check_doctor_capacity(db, doctor, new_date, exclude_appointment_id=appt.id)

    for key, value in changes.items():
        setattr(appt, key, value.value if hasattr(value, "value") else value)
    log_action(db, user, "UPDATE_APPOINTMENT", "appointment", appt.id, {"fields": sorted(changes)})
    db.commit()
    db.refresh(appt)
    return appt
