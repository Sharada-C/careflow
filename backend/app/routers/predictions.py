from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user, require_roles
from app.models import ModelVersion, User
from app.models.enums import Role
from app.schemas.predictions import (
    BedDemandResponse,
    ModelVersionOut,
    WaitTimePrediction,
    WaitTimeRequest,
)
from app.services import prediction_service as svc

router = APIRouter(prefix="/api/predictions", tags=["predictions"])


@router.post("/wait-time", response_model=WaitTimePrediction)
def wait_time(body: WaitTimeRequest, db: Session = Depends(get_db),
              _: User = Depends(get_current_user)):
    return svc.predict_wait(db, body)


@router.get("/bed-demand", response_model=BedDemandResponse)
def bed_demand(
    days: int = Query(7, ge=1, le=7),
    department_id: int | None = Query(None, ge=1),
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(Role.ADMIN, Role.STAFF)),
):
    return svc.predict_bed_demand(db, days, department_id)


@router.get("/models", response_model=list[ModelVersionOut])
def models(db: Session = Depends(get_db), _: User = Depends(require_roles(Role.ADMIN))):
    return db.scalars(select(ModelVersion).order_by(ModelVersion.id.desc())).all()
