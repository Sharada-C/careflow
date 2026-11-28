from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user, require_roles
from app.models import Department, User
from app.models.enums import Role
from app.schemas.department import DepartmentCreate, DepartmentOut
from app.services.audit import log_action

router = APIRouter(prefix="/api/departments", tags=["departments"])


@router.post("", response_model=DepartmentOut, status_code=status.HTTP_201_CREATED)
def create_department(
    body: DepartmentCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(Role.ADMIN)),
):
    if db.scalar(select(Department).where(Department.name == body.name)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Department name already exists")
    dept = Department(**body.model_dump())
    db.add(dept)
    db.flush()
    log_action(db, user, "CREATE_DEPARTMENT", "department", dept.id, {"name": dept.name})
    db.commit()
    return dept


@router.get("", response_model=list[DepartmentOut])
def list_departments(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return db.scalars(select(Department).order_by(Department.name)).all()


@router.get("/{department_id}", response_model=DepartmentOut)
def get_department(
    department_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)
):
    dept = db.get(Department, department_id)
    if dept is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Department not found")
    return dept
