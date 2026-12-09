"""Waiting-time prediction: how long will a patient queued now wait for a consultation?

Honest scope notes
- Target = QUEUED -> CONSULTATION_STARTED, in minutes. Patients who left without being seen never
  get a wait, so they are excluded from training: predictions describe patients who *are* seen.
- Split by TIME (oldest 70% train, next 15% validation, newest 15% test). A random split would let
  the model peek at neighbouring minutes of the same busy period and overstate accuracy.
- Candidates: two no-ML baselines (the training median, and the mean wait for that department and
  hour), linear regression and a random forest. The winner is chosen on VALIDATION MAE; the TEST set
  is only reported. A model only earns its place if it beats the median baseline.
- All features are known at the moment the patient is queued (no leakage from the future).
"""

from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import as_utc
from app.models import HospitalMetric, QueueEntry
from app.services import analytics_service as an

PRIORITY_ORDER = {"LOW": 0, "NORMAL": 1, "HIGH": 2, "EMERGENCY": 3}
BASE_FEATURES = ["priority", "hour_sin", "hour_cos", "is_weekend", "dow_sin", "dow_cos",
                 "queue_ahead", "doctors_available", "arrivals_prev_hour", "hist_avg_wait"]
MIN_TRAIN_ROWS = 200
SPLIT = (0.70, 0.15)       # train fraction, validation fraction (rest = test)


@dataclass
class Row:
    queued: datetime
    dept: int
    priority: int
    queue_ahead: int
    doctors: int
    arrivals_prev_hour: int
    wait: float


def feature_names(dept_ids: list[int]) -> list[str]:
    return BASE_FEATURES + [f"dept_{d}" for d in dept_ids]


def hour_dow(ts: datetime) -> tuple[int, int]:
    ts = as_utc(ts)
    return ts.hour, ts.weekday()


def make_vector(dept_ids: list[int], hist: dict, *, dept: int, priority: str, at: datetime,
                queue_ahead: float, doctors: float, arrivals_prev_hour: float) -> list[float]:
    hour, dow = hour_dow(at)
    overall = hist.get("overall", 15.0)
    hist_wait = hist.get("by_dept_hour", {}).get(f"{dept}:{hour}", hist.get("by_dept", {}).get(
        str(dept), overall))
    return [
        float(PRIORITY_ORDER[priority]),
        math.sin(2 * math.pi * hour / 24), math.cos(2 * math.pi * hour / 24),
        1.0 if dow >= 5 else 0.0,
        math.sin(2 * math.pi * dow / 7), math.cos(2 * math.pi * dow / 7),
        float(queue_ahead), float(doctors), float(arrivals_prev_hour), float(hist_wait),
        *[1.0 if dept == d else 0.0 for d in dept_ids],
    ]


# --------------------------------------------------------------------------- dataset


def build_rows(db: Session) -> tuple[list[Row], dict]:
    """One Row per visit that waited and was seen. Also returns dataset facts for the version row."""
    since = datetime(2000, 1, 1, tzinfo=UTC)
    until = datetime(2100, 1, 1, tzinfo=UTC)
    visits = an.fetch_visits(db, since, until)

    # Priority is stored on the queue entry, keyed by (patient, arrival time).
    prio = {(pid, as_utc(t)): p for pid, t, p in db.execute(
        select(QueueEntry.patient_id, QueueEntry.arrival_time, QueueEntry.priority))}
    duty = {(m.department_id, as_utc(m.timestamp)): m.doctors_on_duty
            for m in db.scalars(select(HospitalMetric))}

    by_dept: dict[int, list] = {}
    for v in visits:
        if v.queued and v.queue_dept is not None:
            by_dept.setdefault(v.queue_dept, []).append(v)

    rows: list[Row] = []
    matched = total = 0
    for dept, vs in by_dept.items():
        vs.sort(key=lambda v: v.queued)
        times = [v.queued for v in vs]
        # Patients "ahead" = queued earlier, not yet seen / gone when this patient joined.
        leave = [(v.consult_start or v.left_at) for v in vs]
        for i, v in enumerate(vs):
            if v.wait_min is None:
                continue
            total += 1
            key = (v.patient_id, v.arrived) if v.arrived else None
            priority = prio.get(key)
            matched += priority is not None
            ahead = sum(1 for j in range(max(0, i - 400), i) if leave[j] is None or leave[j] > v.queued)
            lo = bisect_left(times, v.queued - timedelta(hours=1))
            hour_start = v.queued.replace(minute=0, second=0, microsecond=0)
            rows.append(Row(v.queued, dept, PRIORITY_ORDER.get(priority or "NORMAL", 1), ahead,
                            duty.get((dept, hour_start), 0), i - lo, v.wait_min))
    rows.sort(key=lambda r: r.queued)
    facts = {"rows": len(rows), "priority_match_pct": round(100 * matched / total, 1) if total else 0.0,
             "first": rows[0].queued.isoformat() if rows else None,
             "last": rows[-1].queued.isoformat() if rows else None}
    return rows, facts


def history_table(rows: list[Row]) -> dict:
    """Mean wait per (department, hour) from the TRAINING rows only."""
    cell: dict[str, list[float]] = {}
    dept_all: dict[str, list[float]] = {}
    for r in rows:
        cell.setdefault(f"{r.dept}:{r.queued.hour}", []).append(r.wait)
        dept_all.setdefault(str(r.dept), []).append(r.wait)
    overall = float(np.mean([r.wait for r in rows])) if rows else 15.0
    return {
        "overall": round(overall, 2),
        "by_dept": {k: round(float(np.mean(v)), 2) for k, v in dept_all.items()},
        "by_dept_hour": {k: round(float(np.mean(v)), 2) for k, v in cell.items() if len(v) >= 5},
    }


def matrix(rows: list[Row], dept_ids: list[int], hist: dict):
    X = np.array([make_vector(dept_ids, hist, dept=r.dept, priority=_name(r.priority), at=r.queued,
                              queue_ahead=r.queue_ahead, doctors=r.doctors,
                              arrivals_prev_hour=r.arrivals_prev_hour) for r in rows])
    y = np.array([r.wait for r in rows])
    return X, y


def _name(code: int) -> str:
    return next(k for k, v in PRIORITY_ORDER.items() if v == code)


def metrics(y_true, y_pred) -> dict:
    return {"mae": round(float(mean_absolute_error(y_true, y_pred)), 3),
            "rmse": round(float(math.sqrt(mean_squared_error(y_true, y_pred))), 3),
            "r2": round(float(r2_score(y_true, y_pred)), 4)}


class MedianBaseline:
    """No-ML baseline: always predict the median wait of the TRAINING rows.

    Waits are right-skewed (most patients wait a few minutes, a few wait very long). The mean is
    pulled up by that tail, whereas the median is the constant that minimises MAE, so this is the
    honest "do nothing clever" reference when models are compared on MAE."""

    def __init__(self, median: float):
        self.median = float(median)

    def predict(self, X):
        return np.full(len(X), self.median)


class HistBaseline:
    """No-ML baseline: the historical mean wait for the department and hour."""

    def predict(self, X):
        return X[:, BASE_FEATURES.index("hist_avg_wait")]


# --------------------------------------------------------------------------- training


def train(db: Session, seed: int = 42) -> dict:
    rows, facts = build_rows(db)
    return train_from_rows(rows, facts, seed)


def train_from_rows(rows: list[Row], facts: dict | None = None, seed: int = 42) -> dict:
    facts = facts or {}
    rows = sorted(rows, key=lambda r: r.queued)
    if len(rows) < MIN_TRAIN_ROWS:
        raise ValueError(f"Not enough completed visits to train ({len(rows)} < {MIN_TRAIN_ROWS}). "
                         "Generate synthetic data first.")
    n = len(rows)
    a, b = int(n * SPLIT[0]), int(n * (SPLIT[0] + SPLIT[1]))
    train_rows, val_rows, test_rows = rows[:a], rows[a:b], rows[b:]
    dept_ids = sorted({r.dept for r in rows})
    hist = history_table(train_rows)
    Xtr, ytr = matrix(train_rows, dept_ids, hist)
    Xva, yva = matrix(val_rows, dept_ids, hist)
    Xte, yte = matrix(test_rows, dept_ids, hist)

    candidates = {
        "baseline_train_median": MedianBaseline(np.median(ytr)),
        "baseline_dept_hour_mean": HistBaseline(),
        "linear_regression": LinearRegression().fit(Xtr, ytr),
        "random_forest": RandomForestRegressor(
            n_estimators=150, max_depth=12, min_samples_leaf=20, n_jobs=1, random_state=seed
        ).fit(Xtr, ytr),
    }
    report = {}
    for name, model in candidates.items():
        report[name] = {"validation": metrics(yva, np.clip(model.predict(Xva), 0, None)),
                        "test": metrics(yte, np.clip(model.predict(Xte), 0, None))}
    winner = min(report, key=lambda k: report[k]["validation"]["mae"])
    return {
        "bundle": {"model": candidates[winner], "algorithm": winner, "dept_ids": dept_ids,
                   "hist": hist, "features": feature_names(dept_ids)},
        "report": report, "winner": winner, "facts": {
            **facts, "train": len(train_rows), "validation": len(val_rows), "test": len(test_rows),
            "test_from": test_rows[0].queued.isoformat(), "test_to": test_rows[-1].queued.isoformat()},
    }


def predict_minutes(bundle: dict, *, dept: int, priority: str, at: datetime, queue_ahead: float,
                    doctors: float, arrivals_prev_hour: float) -> float:
    if dept not in bundle["dept_ids"]:
        raise KeyError(dept)
    vec = make_vector(bundle["dept_ids"], bundle["hist"], dept=dept, priority=priority, at=at,
                      queue_ahead=queue_ahead, doctors=doctors, arrivals_prev_hour=arrivals_prev_hour)
    value = float(bundle["model"].predict(np.array([vec]))[0])
    return max(0.0, round(value, 1))
