from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user, require_roles
from app.core.security import hash_password
from app.models import Department, Doctor, User
from app.models.enums import Role
from app.schemas.common import Page
from app.schemas.doctor import DoctorCreate, DoctorOut, DoctorUpdate
from app.services.audit import log_action

router = APIRouter(prefix="/api/doctors", tags=["doctors"])


def _out(doctor: Doctor) -> DoctorOut:
    return DoctorOut(
        id=doctor.id,
        user_id=doctor.user_id,
        name=doctor.user.name,
        email=doctor.user.email,
        department_id=doctor.department_id,
        specialization=doctor.specialization,
        license_number=doctor.license_number,
        availability_status=doctor.availability_status,
        max_daily_appointments=doctor.max_daily_appointments,
    )


def _require_department(db: Session, department_id: int) -> None:
    dept = db.get(Department, department_id)
    if dept is None or not dept.active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Department does not exist or is inactive")


@router.post("", response_model=DoctorOut, status_code=status.HTTP_201_CREATED)
def create_doctor(
    body: DoctorCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(Role.ADMIN)),
):
    """Creates the doctor's login (role DOCTOR) and profile in one transaction."""
    _require_department(db, body.department_id)
    email = body.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    if db.scalar(select(Doctor).where(Doctor.license_number == body.license_number)):
        raise HTTPException(status.HTTP_409_CONFLICT, "License number already registered")

    user = User(
        name=body.name,
        email=email,
        password_hash=hash_password(body.password),
        role=Role.DOCTOR.value,
    )
    db.add(user)
    db.flush()
    doctor = Doctor(
        user_id=user.id,
        department_id=body.department_id,
        specialization=body.specialization,
        license_number=body.license_number,
        max_daily_appointments=body.max_daily_appointments,
    )
    db.add(doctor)
    db.flush()
    log_action(db, admin, "CREATE_DOCTOR", "doctor", doctor.id)
    db.commit()
    return _out(doctor)


@router.get("", response_model=Page[DoctorOut])
def list_doctors(
    department_id: int | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    stmt = select(Doctor)
    if department_id is not None:
        stmt = stmt.where(Doctor.department_id == department_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Doctor.id).offset((page - 1) * size).limit(size)).unique().all()
    return Page(items=[_out(d) for d in rows], total=total, page=page, size=size)


@router.get("/{doctor_id}", response_model=DoctorOut)
def get_doctor(doctor_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    doctor = db.get(Doctor, doctor_id)
    if doctor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Doctor not found")
    return _out(doctor)


@router.put("/{doctor_id}", response_model=DoctorOut)
def update_doctor(
    doctor_id: int,
    body: DoctorUpdate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles(Role.ADMIN)),
):
    doctor = db.get(Doctor, doctor_id)
    if doctor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Doctor not found")
    changes = body.model_dump(exclude_unset=True)
    if "department_id" in changes:
        if changes["department_id"] is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "department_id cannot be null")
        _require_department(db, changes["department_id"])
    for key, value in changes.items():
        setattr(doctor, key, value.value if hasattr(value, "value") else value)
    log_action(db, admin, "UPDATE_DOCTOR", "doctor", doctor.id, {"fields": sorted(changes)})
    db.commit()
    return _out(doctor)
