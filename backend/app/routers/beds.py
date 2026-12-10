from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user, require_roles
from app.models import Bed, Department, Patient, User
from app.models.enums import BedStatus, BedType, Role
from app.routers.admissions import to_out
from app.schemas.admission import AdmissionOut, BedAssign
from app.schemas.bed import BedCreate, BedOut, BedUpdate
from app.schemas.common import Page
from app.services.audit import log_action
from app.services.bed_service import active_admission_for_bed, admit_patient, discharge_admission
from app.services.errors import BusinessError

router = APIRouter(prefix="/api/beds", tags=["beds"])


@router.post("", response_model=BedOut, status_code=status.HTTP_201_CREATED)
def create_bed(
    body: BedCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADMIN)),
):
    dept = db.get(Department, body.department_id)
    if dept is None or not dept.active:
        raise BusinessError("Department does not exist or is inactive", 400)
    if db.scalar(select(Bed).where(Bed.bed_number == body.bed_number)):
        raise BusinessError("Bed number already exists", 409)
    bed = Bed(
        bed_number=body.bed_number, department_id=body.department_id, bed_type=body.bed_type.value
    )
    db.add(bed)
    db.flush()
    log_action(db, user, "CREATE_BED", "bed", bed.id, {"bed_number": bed.bed_number})
    db.commit()
    return bed


@router.get("", response_model=Page[BedOut])
def list_beds(
    department_id: int | None = None,
    bed_type: BedType | None = None,
    status_: BedStatus | None = Query(None, alias="status"),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    stmt = select(Bed)
    if department_id:
        stmt = stmt.where(Bed.department_id == department_id)
    if bed_type:
        stmt = stmt.where(Bed.bed_type == bed_type.value)
    if status_:
        stmt = stmt.where(Bed.status == status_.value)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Bed.id).offset((page - 1) * size).limit(size)).all()
    return Page(items=rows, total=total, page=page, size=size)


@router.get("/available", response_model=list[BedOut])
def available_beds(
    department_id: int | None = None,
    bed_type: BedType | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    stmt = select(Bed).where(Bed.status == BedStatus.AVAILABLE.value)
    if department_id:
        stmt = stmt.where(Bed.department_id == department_id)
    if bed_type:
        stmt = stmt.where(Bed.bed_type == bed_type.value)
    return db.scalars(stmt.order_by(Bed.id)).all()


@router.put("/{bed_id}", response_model=BedOut)
def update_bed(
    bed_id: int,
    body: BedUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADMIN)),
):
    bed = db.scalar(select(Bed).where(Bed.id == bed_id).with_for_update())
    if bed is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bed not found")
    if bed.status == BedStatus.OCCUPIED.value:
        raise BusinessError("Bed is occupied; discharge the patient first", 409)
    changes = body.model_dump(exclude_unset=True)
    for key, value in changes.items():
        if value is None:
            raise BusinessError(f"{key} cannot be null", 422)
        setattr(bed, key, value.value if hasattr(value, "value") else value)
    log_action(db, user, "UPDATE_BED", "bed", bed.id, {"fields": sorted(changes)})
    db.commit()
    return bed


@router.post("/{bed_id}/assign", response_model=AdmissionOut, status_code=status.HTTP_201_CREATED)
def assign_bed(
    bed_id: int,
    body: BedAssign,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADMIN, Role.STAFF)),
):
    """Admit a patient into this specific bed (same transaction as POST /api/admissions)."""
    admission, bed = admit_patient(
        db, user, patient_id=body.patient_id, department_id=None, bed_id=bed_id,
        reason=body.admission_reason, expected_discharge=body.expected_discharge,
    )
    db.commit()
    return to_out(admission, bed, db.get(Patient, admission.patient_id))


@router.post("/{bed_id}/release", response_model=AdmissionOut)
def release_bed(
    bed_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADMIN, Role.STAFF)),
):
    """Discharge whoever occupies this bed and free it."""
    if db.get(Bed, bed_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bed not found")
    active = active_admission_for_bed(db, bed_id)
    if active is None:
        raise BusinessError("Bed has no active admission", 409)
    admission, bed = discharge_admission(db, user, active.id)
    db.commit()
    return to_out(admission, bed, db.get(Patient, admission.patient_id))
