from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user, require_roles
from app.models import Admission, Bed, Patient, User
from app.models.enums import AdmissionStatus, Role
from app.schemas.admission import AdmissionCreate, AdmissionOut
from app.schemas.common import Page
from app.services.bed_service import admit_patient, discharge_admission

router = APIRouter(prefix="/api/admissions", tags=["admissions"])


def to_out(admission: Admission, bed: Bed, patient: Patient) -> AdmissionOut:
    return AdmissionOut(
        id=admission.id,
        patient_id=admission.patient_id,
        patient_name=f"{patient.first_name} {patient.last_name}",
        medical_record_number=patient.medical_record_number,
        department_id=admission.department_id,
        bed_id=admission.bed_id,
        bed_number=bed.bed_number,
        admission_time=admission.admission_time,
        expected_discharge=admission.expected_discharge,
        actual_discharge=admission.actual_discharge,
        admission_reason=admission.admission_reason,
        status=admission.status,
    )


@router.post("", response_model=AdmissionOut, status_code=status.HTTP_201_CREATED)
def create_admission(
    body: AdmissionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADMIN, Role.STAFF)),
):
    """Atomically: lock a bed, record the ADMITTED flow event, create the admission, mark the
    bed OCCUPIED. Any failure rolls all of it back. 409 if the bed is taken."""
    admission, bed = admit_patient(
        db, user, patient_id=body.patient_id, department_id=body.department_id,
        bed_id=body.bed_id, bed_type=body.bed_type, reason=body.admission_reason,
        expected_discharge=body.expected_discharge,
    )
    db.commit()
    return to_out(admission, bed, db.get(Patient, admission.patient_id))


@router.get("", response_model=Page[AdmissionOut])
def list_admissions(
    status_: AdmissionStatus | None = Query(None, alias="status"),
    patient_id: int | None = None,
    department_id: int | None = None,
    bed_id: int | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    stmt = (
        select(Admission, Bed, Patient)
        .join(Bed, Bed.id == Admission.bed_id)
        .join(Patient, Patient.id == Admission.patient_id)
    )
    if status_:
        stmt = stmt.where(Admission.status == status_.value)
    if patient_id:
        stmt = stmt.where(Admission.patient_id == patient_id)
    if department_id:
        stmt = stmt.where(Admission.department_id == department_id)
    if bed_id:
        stmt = stmt.where(Admission.bed_id == bed_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(
        stmt.order_by(Admission.id.desc()).offset((page - 1) * size).limit(size)
    ).all()
    return Page(items=[to_out(a, b, p) for a, b, p in rows], total=total, page=page, size=size)


@router.get("/{admission_id}", response_model=AdmissionOut)
def get_admission(
    admission_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)
):
    row = db.execute(
        select(Admission, Bed, Patient)
        .join(Bed, Bed.id == Admission.bed_id)
        .join(Patient, Patient.id == Admission.patient_id)
        .where(Admission.id == admission_id)
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Admission not found")
    return to_out(*row)


@router.post("/{admission_id}/discharge", response_model=AdmissionOut)
def discharge(
    admission_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADMIN, Role.STAFF)),
):
    """Atomically: close the admission, free the bed, record the DISCHARGED flow event."""
    admission, bed = discharge_admission(db, user, admission_id)
    db.commit()
    return to_out(admission, bed, db.get(Patient, admission.patient_id))
