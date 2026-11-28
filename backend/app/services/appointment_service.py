from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Appointment, Doctor
from app.models.enums import AppointmentStatus as S
from app.services.errors import BusinessError

TRANSITIONS: dict[S, set[S]] = {
    S.SCHEDULED: {S.CHECKED_IN, S.CANCELLED, S.NO_SHOW},
    S.CHECKED_IN: {S.WAITING, S.IN_CONSULTATION, S.CANCELLED},
    S.WAITING: {S.IN_CONSULTATION, S.CANCELLED, S.NO_SHOW},
    S.IN_CONSULTATION: {S.COMPLETED},
    S.COMPLETED: set(),
    S.CANCELLED: set(),
    S.NO_SHOW: set(),
}
TERMINAL = {s for s, nxt in TRANSITIONS.items() if not nxt}
# Statuses that do not use up a doctor's daily capacity.
_FREES_CAPACITY = [S.CANCELLED.value, S.NO_SHOW.value]


def can_transition(current: S, new: S) -> bool:
    return new in TRANSITIONS[current]


def check_doctor_capacity(
    db: Session, doctor: Doctor, on: date, exclude_appointment_id: int | None = None
) -> None:
    """Raises 409 if the doctor already has max_daily_appointments on that date.

    Not race-proof under heavy concurrency (two requests could both pass); acceptable for
    scheduling, unlike bed assignment which is locked.
    """
    stmt = select(func.count()).select_from(Appointment).where(
        Appointment.doctor_id == doctor.id,
        Appointment.appointment_date == on,
        Appointment.status.notin_(_FREES_CAPACITY),
    )
    if exclude_appointment_id is not None:
        stmt = stmt.where(Appointment.id != exclude_appointment_id)
    if (db.scalar(stmt) or 0) >= doctor.max_daily_appointments:
        raise BusinessError("Doctor has reached the maximum appointments for that day", 409)
