from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db, utcnow
from app.core.deps import require_roles
from app.models import User
from app.models.enums import Role
from app.schemas.analytics import (
    BedOccupancy,
    DepartmentsResponse,
    HospitalSummary,
    PatientVolume,
    SnapshotResult,
    WaitingTimes,
)
from app.services import analytics_service as svc
from app.services.audit import log_action

router = APIRouter(prefix="/api/analytics", tags=["analytics"])

# Analytics is an administrator view (see the permissions table in the README).
_admin = require_roles(Role.ADMIN)
Granularity = Literal["day", "hour"]


@router.get("/hospital", response_model=HospitalSummary)
def hospital(
    date_from: date | None = Query(None, description="UTC date; defaults to today"),
    date_to: date | None = Query(None, description="inclusive; defaults to date_from / today"),
    db: Session = Depends(get_db),
    _: User = Depends(_admin),
):
    now = utcnow()
    start, end, _eff, span = svc.parse_range(date_from, date_to, now)
    return svc.hospital_summary(db, start, end, span, now)


@router.get("/departments", response_model=DepartmentsResponse)
def departments(
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(_admin),
):
    start, end, eff_end, span = svc.parse_range(date_from, date_to)
    return {
        "range": {"from": start.date(), "to": date_to or start.date(), "days": round(span, 2)},
        "departments": svc.department_summary(db, start, end, eff_end, span),
    }


@router.get("/waiting-times", response_model=WaitingTimes)
def waiting_times(
    date_from: date | None = None,
    date_to: date | None = None,
    department_id: int | None = None,
    granularity: Granularity = "day",
    db: Session = Depends(get_db),
    _: User = Depends(_admin),
):
    start, end, _eff, _span = svc.parse_range(date_from, date_to)
    return svc.waiting_time_series(db, start, end, department_id, granularity)


@router.get("/bed-occupancy", response_model=BedOccupancy)
def bed_occupancy(
    date_from: date | None = None,
    date_to: date | None = None,
    department_id: int | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(_admin),
):
    start, end, eff_end, _span = svc.parse_range(date_from, date_to)
    return svc.bed_occupancy_series(db, start, end, eff_end, department_id)


@router.get("/patient-volume", response_model=PatientVolume)
def patient_volume(
    date_from: date | None = None,
    date_to: date | None = None,
    department_id: int | None = None,
    granularity: Granularity = "day",
    db: Session = Depends(get_db),
    _: User = Depends(_admin),
):
    start, end, _eff, _span = svc.parse_range(date_from, date_to)
    return svc.patient_volume_series(db, start, end, department_id, granularity)


@router.post("/snapshot", response_model=SnapshotResult)
def snapshot(db: Session = Depends(get_db), user: User = Depends(_admin)):
    """Record this hour's hospital_metrics row for every department from live data.
    Call from cron to keep bottleneck baselines growing."""
    written = svc.record_snapshot(db)
    log_action(db, user, "RECORD_SNAPSHOT", "hospital_metrics", None, {"departments": written})
    db.commit()
    return {"departments_recorded": written}
