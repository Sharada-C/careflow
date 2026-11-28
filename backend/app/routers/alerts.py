from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db, utcnow
from app.core.deps import require_roles
from app.models import Alert, User
from app.models.enums import AlertStatus, AlertType, Role, Severity
from app.schemas.bottleneck import AlertOut, RefreshResult
from app.services import alert_service, bottleneck_service
from app.services.audit import log_action
from app.services.errors import BusinessError

router = APIRouter(prefix="/api/alerts", tags=["alerts"])
_admin = require_roles(Role.ADMIN)
_ops = require_roles(Role.ADMIN, Role.STAFF)   # staff can see and acknowledge, not resolve/refresh


@router.get("", response_model=list[AlertOut])
def list_alerts(
    status: AlertStatus | None = None,
    severity: Severity | None = None,
    type: AlertType | None = None,
    department_id: int | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _: User = Depends(_ops),
):
    stmt = select(Alert)
    if status:
        stmt = stmt.where(Alert.status == status.value)
    if severity:
        stmt = stmt.where(Alert.severity == severity.value)
    if type:
        stmt = stmt.where(Alert.type == type.value)
    if department_id is not None:
        stmt = stmt.where(Alert.department_id == department_id)
    stmt = stmt.order_by(Alert.created_at.desc(), Alert.id.desc()).limit(limit).offset(offset)
    return db.scalars(stmt).all()


@router.post("/refresh", response_model=RefreshResult)
def refresh_alerts(db: Session = Depends(get_db), user: User = Depends(_admin)):
    now = utcnow()
    results = bottleneck_service.detect(db, now)
    counts = alert_service.sync_alerts(db, results, now)
    log_action(db, user, "REFRESH_ALERTS", "alert", None, counts)
    db.commit()
    open_count = db.scalar(select(func.count()).select_from(Alert).where(
        Alert.status.in_(alert_service.OPEN))) or 0
    return {**counts, "open_alerts": open_count}


def _get(db: Session, alert_id: int) -> Alert:
    alert = db.get(Alert, alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return alert


@router.post("/{alert_id}/acknowledge", response_model=AlertOut)
def acknowledge(alert_id: int, db: Session = Depends(get_db), user: User = Depends(_ops)):
    alert = _get(db, alert_id)
    if alert.status != AlertStatus.ACTIVE.value:
        raise BusinessError("Only an ACTIVE alert can be acknowledged", 409)
    alert.status = AlertStatus.ACKNOWLEDGED.value
    log_action(db, user, "ACKNOWLEDGE_ALERT", "alert", alert.id, {"type": alert.type})
    db.commit()
    return alert


@router.post("/{alert_id}/resolve", response_model=AlertOut)
def resolve(alert_id: int, db: Session = Depends(get_db), user: User = Depends(_admin)):
    alert = _get(db, alert_id)
    if alert.status == AlertStatus.RESOLVED.value:
        raise BusinessError("Alert is already resolved", 409)
    alert.status = AlertStatus.RESOLVED.value
    alert.resolved_at = utcnow()
    log_action(db, user, "RESOLVE_ALERT", "alert", alert.id, {"type": alert.type})
    db.commit()
    return alert
