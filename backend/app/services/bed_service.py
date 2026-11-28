"""Transactional bed assignment, admission and discharge.

Concurrency strategy (two layers):
  1. Row locks: the bed row is locked with SELECT ... FOR UPDATE (auto-assign uses
     SKIP LOCKED so concurrent requests pick *different* free beds instead of queueing on
     the same one). A second request for a locked bed waits, then sees it OCCUPIED -> 409.
  2. Database constraint: a partial unique index allows only one ACTIVE admission per bed
     and per patient, so even a bug in (1) cannot create a double booking.

Lock order is always patient -> bed, which avoids deadlocks between admit and discharge.
Nothing here commits; the router commits once, so any failure rolls everything back.
"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import as_utc, utcnow
from app.models import Admission, Bed, Department, User
from app.models.enums import AdmissionStatus, BedStatus, BedType, FlowEventType
from app.services.audit import log_action
from app.services.errors import BusinessError
from app.services.patient_flow import lock_patient, record_event


def admit_patient(
    db: Session,
    user: User,
    *,
    patient_id: int,
    department_id: int | None,
    bed_id: int | None,
    bed_type: BedType | None = None,
    reason: str | None = None,
    expected_discharge: datetime | None = None,
) -> tuple[Admission, Bed]:
    if bed_id is None and department_id is None:
        raise BusinessError("Provide bed_id or department_id", 422)
    if expected_discharge is not None and as_utc(expected_discharge) <= utcnow():
        raise BusinessError("expected_discharge must be in the future", 422)

    patient = lock_patient(db, patient_id)
    if not patient.is_active:
        raise BusinessError("Patient is deactivated", 409)

    if bed_id is not None:
        bed = db.scalar(select(Bed).where(Bed.id == bed_id).with_for_update())
        if bed is None:
            raise BusinessError("Bed not found", 404)
        if department_id is not None and department_id != bed.department_id:
            raise BusinessError("Bed does not belong to that department", 400)
        if bed.status != BedStatus.AVAILABLE.value:
            raise BusinessError(f"Bed {bed.bed_number} is not available (status {bed.status})", 409)
    else:
        dept = db.get(Department, department_id)
        if dept is None or not dept.active:
            raise BusinessError("Department does not exist or is inactive", 400)
        stmt = (
            select(Bed)
            .where(Bed.department_id == department_id, Bed.status == BedStatus.AVAILABLE.value)
            .order_by(Bed.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if bed_type is not None:
            stmt = stmt.where(Bed.bed_type == bed_type.value)
        bed = db.scalar(stmt)
        if bed is None:
            raise BusinessError("No available bed in that department", 409)

    if db.scalar(
        select(Admission.id).where(
            Admission.patient_id == patient_id, Admission.status == AdmissionStatus.ACTIVE.value
        )
    ):
        raise BusinessError("Patient already has an active admission", 409)

    # Validates the patient is in a state from which admission is legal.
    record_event(db, patient_id, FlowEventType.ADMITTED, department_id=bed.department_id)

    admission = Admission(
        patient_id=patient_id,
        department_id=bed.department_id,
        bed_id=bed.id,
        admission_time=utcnow(),
        expected_discharge=expected_discharge,
        admission_reason=reason,
        status=AdmissionStatus.ACTIVE.value,
    )
    db.add(admission)
    bed.status = BedStatus.OCCUPIED.value
    db.flush()  # a violated unique index surfaces here, before commit
    log_action(db, user, "ASSIGN_BED", "bed", bed.id, {"bed_number": bed.bed_number})
    log_action(db, user, "ADMIT_PATIENT", "admission", admission.id, {"patient_id": patient_id})
    return admission, bed


def discharge_admission(db: Session, user: User, admission_id: int) -> tuple[Admission, Bed]:
    first = db.get(Admission, admission_id)
    if first is None:
        raise BusinessError("Admission not found", 404)

    lock_patient(db, first.patient_id)
    admission = db.scalar(
        select(Admission)
        .where(Admission.id == admission_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if admission.status != AdmissionStatus.ACTIVE.value:
        raise BusinessError(f"Admission is already {admission.status}", 409)

    bed = db.scalar(select(Bed).where(Bed.id == admission.bed_id).with_for_update())
    now = utcnow()
    admission.status = AdmissionStatus.DISCHARGED.value
    admission.actual_discharge = now
    bed.status = BedStatus.AVAILABLE.value
    record_event(
        db, admission.patient_id, FlowEventType.DISCHARGED,
        department_id=admission.department_id, timestamp=now,
    )
    db.flush()
    log_action(db, user, "DISCHARGE_PATIENT", "admission", admission.id, {"patient_id": admission.patient_id})
    log_action(db, user, "RELEASE_BED", "bed", bed.id, {"bed_number": bed.bed_number})
    return admission, bed


def active_admission_for_bed(db: Session, bed_id: int) -> Admission | None:
    return db.scalar(
        select(Admission).where(
            Admission.bed_id == bed_id, Admission.status == AdmissionStatus.ACTIVE.value
        )
    )
