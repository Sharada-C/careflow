"""Turns ML models into API/assistant-ready predictions. Raises BusinessError for any problem a
caller can act on (model missing, bad input) so nothing leaks as a 500."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.database import as_utc, utcnow
from app.ml import bed_forecast, registry, wait_model
from app.models import Bed, Department, ModelVersion, QueueEntry
from app.models.enums import BedStatus, QueueStatus
from app.schemas.predictions import WaitTimeRequest
from app.services import analytics_service as an
from app.services.errors import BusinessError

NOT_TRAINED = "Prediction model is not available yet. Train it with: python -m app.ml.train"
BED_NOTE = ("Demand = expected daily peak of occupied beds, from hourly snapshots (UTC days). "
            "It excludes patients boarding outside a bed.")


def _info(db: Session, name: str, bundle: dict) -> dict:
    mv = db.scalar(select(ModelVersion).where(ModelVersion.model_name == name,
                                              ModelVersion.is_active.is_(True))
                   .order_by(ModelVersion.id.desc()))
    return {"name": name, "algorithm": bundle["algorithm"], "version": mv.version if mv else None}


def _bundle(name: str) -> dict:
    try:
        return registry.load_bundle(name)
    except registry.ModelUnavailable as exc:
        raise BusinessError(NOT_TRAINED, 503) from exc


def predict_wait(db: Session, req: WaitTimeRequest, now: datetime | None = None) -> dict:
    now = as_utc(req.at) if req.at else (now or utcnow())
    dept_id, priority = req.department_id, req.priority
    if req.patient_id is not None:
        entry = db.scalar(select(QueueEntry).where(
            QueueEntry.patient_id == req.patient_id,
            QueueEntry.status == QueueStatus.WAITING.value).order_by(QueueEntry.id.desc()))
        if entry is None:
            raise BusinessError("Patient is not currently waiting in a queue", 404)
        dept_id, priority = entry.department_id, priority or entry.priority
    dept = db.get(Department, dept_id)
    if dept is None:
        raise BusinessError("Department not found", 404)
    priority = priority or "NORMAL"

    # The model was trained on "patients ahead": people queued earlier and still waiting. For a
    # patient already in the queue that is NOT the whole queue (which includes them and everyone
    # behind them). A brand-new arrival (department_id only) is behind everyone waiting.
    live_q = an.queue_lengths_now(db).get(dept_id, 0)
    if req.patient_id is not None:
        live_q = db.scalar(select(func.count()).select_from(QueueEntry).where(
            QueueEntry.department_id == dept_id,
            QueueEntry.status == QueueStatus.WAITING.value,
            or_(QueueEntry.arrival_time < entry.arrival_time,
                and_(QueueEntry.arrival_time == entry.arrival_time, QueueEntry.id < entry.id)),
        )) or 0
    live_docs = an.doctors_on_duty_now(db).get(dept_id, 0)
    recent = an.fetch_visits(db, now - timedelta(hours=2), now + timedelta(seconds=1))
    live_arr = sum(1 for v in recent if v.queue_dept == dept_id and v.queued
                   and v.queued >= now - timedelta(hours=1))
    values = {"queue_length": req.queue_length, "doctors_available": req.doctors_available,
              "arrivals_last_hour": req.arrivals_last_hour}
    live = {"queue_length": live_q, "doctors_available": live_docs, "arrivals_last_hour": live_arr}
    inputs = {k: float(v if v is not None else live[k]) for k, v in values.items()}
    sources = {k: ("provided" if values[k] is not None else "live") for k in values}

    bundle = _bundle("wait_time")
    try:
        minutes = wait_model.predict_minutes(
            bundle, dept=dept_id, priority=priority, at=now, queue_ahead=inputs["queue_length"],
            doctors=inputs["doctors_available"], arrivals_prev_hour=inputs["arrivals_last_hour"])
    except KeyError as exc:
        raise BusinessError("The model has no history for this department; retrain it", 409) from exc
    return {"department_id": dept_id, "department": dept.name, "priority": priority,
            "predicted_wait_minutes": minutes, "model": _info(db, "wait_time", bundle),
            "inputs": inputs, "input_sources": sources}


def predict_bed_demand(db: Session, horizon: int, department_id: int | None,
                       today: date | None = None) -> dict:
    today = today or datetime.now(UTC).date()
    bundle = _bundle("bed_forecast")
    depts = {d.id: d.name for d in db.scalars(select(Department))}
    if department_id is not None and department_id not in depts:
        raise BusinessError("Department not found", 404)
    totals = {}
    for dept_id in depts:
        beds = db.execute(select(Bed.status).where(Bed.department_id == dept_id)).scalars().all()
        totals[dept_id] = sum(1 for s in beds if s != BedStatus.MAINTENANCE.value)
    rows = bed_forecast.forecast(db, bundle, today, horizon,
                                 [department_id] if department_id is not None else None, totals)
    if not rows:
        raise BusinessError("Not enough recent bed history to forecast. Record hourly snapshots "
                            "(POST /api/analytics/snapshot) or regenerate synthetic data.", 409)
    per_dept: dict[int, list[dict]] = {}
    for r in rows:
        per_dept.setdefault(r["department_id"], []).append(r)
    by_day: dict[date, dict] = {}
    for r in rows:
        agg = by_day.setdefault(r["date"], {"date": r["date"], "expected_bed_demand": 0,
                                            "beds_in_service": 0, "potential_shortage": 0})
        agg["expected_bed_demand"] += r["expected_bed_demand"]
        agg["beds_in_service"] += r["beds_in_service"]
        agg["potential_shortage"] += r["potential_shortage"]
    strip = {"date", "expected_bed_demand", "beds_in_service", "potential_shortage"}
    return {
        "model": _info(db, "bed_forecast", bundle), "horizon_days": horizon, "note": BED_NOTE,
        "departments": [{"department_id": d, "department": depts[d],
                         "days": [{k: v for k, v in r.items() if k in strip} for r in rs]}
                        for d, rs in per_dept.items()],
        "hospital_total": [by_day[k] for k in sorted(by_day)],
    }
