"""Bed-demand forecasting: expected peak occupied beds per department for the next 1-7 days.

"Demand" here is the daily PEAK of occupied beds taken from the hourly hospital_metrics snapshots
(a day is a UTC day). It does not count patients who needed a bed but were boarding elsewhere.

Candidates (all forecast recursively, so every horizon is comparable):
  moving_average_7  mean of the last 7 days (baseline)
  seasonal_naive    same weekday last week (baseline)
  linear_regression pooled across departments, on occupancy FRACTION so small and large wards share
                    one model; features: lag1, lag2, lag7, 7-day mean, weekday one-hot
  random_forest     same features
Selection: lowest mean MAE over horizons 1-7 on VALIDATION days (rolling origin). Test is reported.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import numpy as np
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import as_utc
from app.models import HospitalMetric

HORIZON = 7
MIN_HISTORY_DAYS = 14
FEATURES = ["lag1", "lag2", "lag7", "mean7", *[f"dow_{i}" for i in range(7)]]


def daily_series(db: Session, until: date) -> dict[int, dict]:
    """{department_id: {"dates": [...], "peak": [...], "total": int}} for days before `until`."""
    start = datetime.combine(until, datetime.min.time(), tzinfo=UTC)
    rows = db.execute(
        select(HospitalMetric.department_id, HospitalMetric.timestamp, HospitalMetric.occupied_beds,
               HospitalMetric.total_beds).where(HospitalMetric.timestamp < start)
    ).all()
    peak: dict[tuple[int, date], int] = {}
    totals: dict[int, int] = {}
    for dept, ts, occ, total in rows:
        day = as_utc(ts).date()
        peak[(dept, day)] = max(peak.get((dept, day), 0), occ)
        totals[dept] = max(totals.get(dept, 0), total)
    out: dict[int, dict] = {}
    for dept in {d for d, _ in peak}:
        if totals.get(dept, 0) <= 0:
            continue
        days = sorted(day for d, day in peak if d == dept)
        # Fill gaps with the previous value so lags stay aligned to real calendar days.
        dates, values = [], []
        cur = days[0]
        while cur <= days[-1]:
            dates.append(cur)
            values.append(peak.get((dept, cur), values[-1] if values else 0))
            cur += timedelta(days=1)
        out[dept] = {"dates": dates, "peak": values, "total": totals[dept]}
    return out


def _features(frac: list[float], next_day: date) -> list[float]:
    last = frac[-1]
    return [last, frac[-2] if len(frac) > 1 else last, frac[-7] if len(frac) >= 7 else last,
            float(np.mean(frac[-7:])), *[1.0 if next_day.weekday() == i else 0.0 for i in range(7)]]


def forecast_fracs(kind: str, model, frac: list[float], last_day: date, horizon: int) -> list[float]:
    """Recursive forecast of occupancy fractions for `horizon` days after `last_day`."""
    hist = list(frac)
    out = []
    for step in range(1, horizon + 1):
        if kind == "moving_average_7":
            value = float(np.mean(hist[-7:]))
        elif kind == "seasonal_naive":
            value = hist[-7] if len(hist) >= 7 else hist[-1]
        else:
            value = float(model.predict(np.array([_features(hist, last_day + timedelta(days=step))]))[0])
        value = min(max(value, 0.0), 1.5)
        out.append(value)
        hist.append(value)
    return out


def _training_matrix(series: dict[int, dict], first_target: int, last_target: int):
    X, y = [], []
    for s in series.values():
        frac = [v / s["total"] for v in s["peak"]]
        for i in range(max(7, first_target), min(last_target, len(frac))):
            X.append(_features(frac[:i], s["dates"][i]))
            y.append(frac[i])
    return np.array(X), np.array(y)


def _rolling_mae(series, kind, model, lo: int, hi: int) -> dict:
    """MAE (in beds) by horizon, forecasting every origin in [lo, hi) with full 1-7 day horizon."""
    errors: dict[int, list[float]] = {h: [] for h in range(1, HORIZON + 1)}
    for s in series.values():
        frac = [v / s["total"] for v in s["peak"]]
        for origin in range(max(lo, 14), min(hi, len(frac) - HORIZON)):
            pred = forecast_fracs(kind, model, frac[:origin], s["dates"][origin - 1], HORIZON)
            for h in range(1, HORIZON + 1):
                errors[h].append(abs(pred[h - 1] - frac[origin + h - 1]) * s["total"])
    by_h = {h: round(float(np.mean(v)), 3) for h, v in errors.items() if v}
    mean_all = round(float(np.mean([e for v in errors.values() for e in v])), 3) if by_h else None
    rmse = round(float(np.sqrt(np.mean([e * e for v in errors.values() for e in v]))), 3) if by_h else None
    return {"mae_by_horizon": by_h, "mae": mean_all, "rmse": rmse}


def train(db: Session, until: date | None = None, seed: int = 42) -> dict:
    until = until or datetime.now(UTC).date()
    return train_from_series(daily_series(db, until), seed)


def train_from_series(series: dict[int, dict], seed: int = 42) -> dict:
    n_days = min((len(s["peak"]) for s in series.values()), default=0)
    if n_days < 35:
        raise ValueError(f"Need at least 35 days of hourly snapshots to train (have {n_days}).")
    train_end, val_end = int(n_days * 0.65), int(n_days * 0.82)
    X, y = _training_matrix(series, 7, train_end)
    models = {
        "moving_average_7": None, "seasonal_naive": None,
        "linear_regression": LinearRegression().fit(X, y),
        "random_forest": RandomForestRegressor(n_estimators=150, max_depth=8, min_samples_leaf=5,
                                               n_jobs=1, random_state=seed).fit(X, y),
    }
    report = {}
    for name, model in models.items():
        report[name] = {"validation": _rolling_mae(series, name, model, train_end, val_end),
                        "test": _rolling_mae(series, name, model, val_end, n_days)}
    winner = min(report, key=lambda k: report[k]["validation"]["mae"])
    return {
        "bundle": {"algorithm": winner, "model": models[winner]},
        "report": report, "winner": winner,
        "facts": {"days": n_days, "departments": len(series), "train_days": train_end,
                  "validation_days": val_end - train_end, "test_days": n_days - val_end,
                  "last_day": max(s["dates"][-1] for s in series.values()).isoformat()},
    }


MAX_STALE_DAYS = 3


def forecast(db: Session, bundle: dict, today: date, horizon: int, department_ids: list[int] | None,
             bed_totals: dict[int, int]) -> list[dict]:
    """Expected peak bed demand for `horizon` days starting TOMORROW (UTC), per department.
    `bed_totals` = beds in service now. A department with too little or stale history is skipped
    rather than given an invented number."""
    series = daily_series(db, today)
    tomorrow = today + timedelta(days=1)
    results = []
    for dept, s in sorted(series.items()):
        if department_ids is not None and dept not in department_ids:
            continue
        last = s["dates"][-1]
        gap = (tomorrow - last).days                       # steps from last known day to tomorrow
        if len(s["peak"]) < MIN_HISTORY_DAYS or gap > MAX_STALE_DAYS:
            continue
        frac = [v / s["total"] for v in s["peak"]]
        preds = forecast_fracs(bundle["algorithm"], bundle["model"], frac, last, gap + horizon - 1)
        capacity = bed_totals.get(dept, s["total"])
        for h in range(horizon):
            demand = round(preds[gap - 1 + h] * s["total"])
            results.append({"department_id": dept, "date": tomorrow + timedelta(days=h),
                            "expected_bed_demand": demand, "beds_in_service": capacity,
                            "potential_shortage": max(0, demand - capacity)})
    return results
