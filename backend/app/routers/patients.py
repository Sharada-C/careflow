import secrets

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user, require_roles
from app.models import Patient, User
from app.models.enums import Role
from app.schemas.common import Page
from app.schemas.patient import PatientCreate, PatientOut, PatientUpdate
from app.services.audit import log_action

router = APIRouter(prefix="/api/patients", tags=["patients"])

# Who may change patient records. Doctors and admins can read; doctors cannot edit.
_writers = require_roles(Role.ADMIN, Role.STAFF)


def _new_mrn() -> str:
    return f"MRN-{secrets.token_hex(5).upper()}"


def _get_or_404(db: Session, patient_id: int) -> Patient:
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient not found")
    return patient


@router.post("", response_model=PatientOut, status_code=status.HTTP_201_CREATED)
def create_patient(
    body: PatientCreate, db: Session = Depends(get_db), user: User = Depends(_writers)
):
    patient = Patient(medical_record_number=_new_mrn(), **body.model_dump())
    db.add(patient)
    db.flush()
    # Audit details carry ids only, never patient names or contact info.
    log_action(db, user, "CREATE_PATIENT", "patient", patient.id)
    db.commit()
    db.refresh(patient)
    return patient


@router.get("", response_model=Page[PatientOut])
def list_patients(
    q: str | None = Query(None, min_length=1, max_length=80, description="name, MRN or phone"),
    include_inactive: bool = False,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    stmt = select(Patient)
    if not include_inactive:
        stmt = stmt.where(Patient.is_active.is_(True))
    if q:
        like = f"%{q.strip().replace('%', r'\%').replace('_', r'\_')}%"
        stmt = stmt.where(
            or_(
                Patient.first_name.ilike(like, escape="\\"),
                Patient.last_name.ilike(like, escape="\\"),
                Patient.medical_record_number.ilike(like, escape="\\"),
                Patient.phone.ilike(like, escape="\\"),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Patient.id).offset((page - 1) * size).limit(size)).all()
    return Page(items=rows, total=total, page=page, size=size)


@router.get("/{patient_id}", response_model=PatientOut)
def get_patient(patient_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return _get_or_404(db, patient_id)


@router.put("/{patient_id}", response_model=PatientOut)
def update_patient(
    patient_id: int,
    body: PatientUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(_writers),
):
    patient = _get_or_404(db, patient_id)
    changes = body.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(patient, key, value)
    log_action(db, user, "UPDATE_PATIENT", "patient", patient.id, {"fields": sorted(changes)})
    db.commit()
    db.refresh(patient)
    return patient


@router.delete("/{patient_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_patient(
    patient_id: int, db: Session = Depends(get_db), user: User = Depends(_writers)
):
    """Soft delete: the record is kept (for history) but hidden from default listings."""
    patient = _get_or_404(db, patient_id)
    patient.is_active = False
    log_action(db, user, "DEACTIVATE_PATIENT", "patient", patient.id)
    db.commit()
