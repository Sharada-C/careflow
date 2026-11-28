from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.database import get_db, utcnow
from app.core.deps import require_roles
from app.models import User
from app.models.enums import Role
from app.schemas.bottleneck import BottleneckResponse, DepartmentBottleneck
from app.services import bottleneck_service as svc

router = APIRouter(prefix="/api/bottlenecks", tags=["bottlenecks"])
_admin = require_roles(Role.ADMIN)


@router.get("", response_model=BottleneckResponse)
def list_bottlenecks(
    only_detected: bool = Query(False, description="hide departments with no finding"),
    baseline_days: int = Query(svc.BASELINE_DAYS, ge=7, le=90),
    db: Session = Depends(get_db),
    _: User = Depends(_admin),
):
    now = utcnow()
    results = svc.detect(db, now, baseline_days=baseline_days)
    rows = [svc.to_response(r) for r in results if r.detected or not only_detected]
    rows.sort(key=lambda r: -(svc.SEVERITY_RANK.get(r["severity"], 0) if r["severity"] else 0))
    return {"generated_at": now, "baseline_days": baseline_days, "departments": rows}


@router.get("/{department_id}", response_model=DepartmentBottleneck)
def department_bottleneck(
    department_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(_admin),
):
    results = svc.detect(db, utcnow(), department_id=department_id)
    if not results:
        raise HTTPException(status_code=404, detail="Department not found")
    return svc.to_response(results[0])
