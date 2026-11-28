"""Turns detected bottlenecks into persistent, de-duplicated alerts.

Lifecycle (driven by `sync_alerts`, called from POST /api/alerts/refresh):
  - a finding with no open alert        -> new ACTIVE alert
  - a finding with an open alert        -> that alert is refreshed (severity, values); an
                                           ACKNOWLEDGED alert stays acknowledged
  - an open alert whose finding is gone -> RESOLVED automatically
"Open" means ACTIVE or ACKNOWLEDGED. There is at most one open alert per (type, department).
A person who resolves an alert by hand while the problem persists will see it come back on the
next refresh: resolving means "handled", not "muted".
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.models import Alert
from app.models.enums import AlertStatus, AlertType
from app.models.enums import BottleneckCategory as C
from app.models.enums import Severity as S
from app.services.bottleneck_service import SEVERITY_RANK, BottleneckResult

OPEN = [AlertStatus.ACTIVE.value, AlertStatus.ACKNOWLEDGED.value]
CATEGORY_TO_ALERT = {
    C.HIGH_WAIT_TIME: AlertType.HIGH_WAIT_TIME,
    C.HIGH_QUEUE: AlertType.HIGH_QUEUE,
    C.DOCTOR_SHORTAGE: AlertType.DOCTOR_SHORTAGE,
    C.HIGH_OCCUPANCY: AlertType.HIGH_OCCUPANCY,
    C.BED_SHORTAGE: AlertType.BED_SHORTAGE,
    # HIGH_PATIENT_VOLUME has no alert type of its own: it shows up as a contributor.
}
EMERGENCY_OVERLOAD_MIN_SEVERITY = S.HIGH


def desired_alerts(results: list[BottleneckResult]) -> dict[tuple[str, int], dict]:
    wanted: dict[tuple[str, int], dict] = {}
    for result in results:
        dept = result.state
        for finding in result.findings:
            alert_type = CATEGORY_TO_ALERT.get(finding.category)
            if alert_type is None:
                continue
            wanted[(alert_type.value, dept.department_id)] = {
                "severity": finding.severity.value,
                "message": f"{dept.name}: {finding.message}",
                "metric": finding.metric,
                "current_value": float(finding.current),
                "threshold_value": finding.threshold,
            }
        primary = result.primary
        if (dept.name == "Emergency" and primary is not None
                and SEVERITY_RANK[result.severity] >= SEVERITY_RANK[EMERGENCY_OVERLOAD_MIN_SEVERITY]):
            wanted[(AlertType.EMERGENCY_OVERLOAD.value, dept.department_id)] = {
                "severity": result.severity.value,
                "message": f"Emergency department overloaded. {primary.message}",
                "metric": primary.metric,
                "current_value": float(primary.current),
                "threshold_value": primary.threshold,
            }
    return wanted


def sync_alerts(db: Session, results: list[BottleneckResult], now: datetime | None = None) -> dict:
    """Reconcile stored alerts with the detection results. Does not commit."""
    now = now or utcnow()
    scope = {r.state.department_id for r in results}
    wanted = desired_alerts(results)
    open_alerts = db.scalars(
        select(Alert).where(Alert.status.in_(OPEN), Alert.department_id.in_(scope))
        .order_by(Alert.id.desc())
    ).all()

    existing: dict[tuple[str, int], Alert] = {}
    created = updated = resolved = 0
    for alert in open_alerts:
        key = (alert.type, alert.department_id)
        if key in existing:                      # duplicate open alert: keep the newest only
            alert.status, alert.resolved_at = AlertStatus.RESOLVED.value, now
            resolved += 1
        else:
            existing[key] = alert

    for key, data in wanted.items():
        alert = existing.get(key)
        if alert is None:
            db.add(Alert(type=key[0], department_id=key[1], status=AlertStatus.ACTIVE.value, **data))
            created += 1
        else:
            for field_name, value in data.items():
                setattr(alert, field_name, value)
            updated += 1

    for key, alert in existing.items():
        if key not in wanted:
            alert.status, alert.resolved_at = AlertStatus.RESOLVED.value, now
            resolved += 1
    return {"created": created, "updated": updated, "resolved": resolved}
