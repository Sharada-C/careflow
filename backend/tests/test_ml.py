from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from app.core.config import settings
from app.ml import bed_forecast, registry, wait_model
from app.models import HospitalMetric, ModelVersion
from app.models.enums import Role
from app.seed import seed
from app.synthetic.generate import generate

T0 = datetime(2026, 9, 1, tzinfo=UTC)


def fake_rows(n=900, seed_=1):
    """Waits driven by queue length and doctors, plus noise, spread over time."""
    rng = np.random.default_rng(seed_)
    rows = []
    for i in range(n):
        queue, doctors = int(rng.integers(0, 30)), int(rng.integers(1, 6))
        priority = int(rng.integers(0, 4))
        wait = max(0.0, 4 + 2.2 * queue / doctors - 3 * priority + rng.normal(0, 2))
        rows.append(wait_model.Row(T0 + timedelta(minutes=17 * i), 1 + i % 2, priority, queue, doctors,
                                   int(rng.integers(0, 15)), wait))
    return rows


@pytest.fixture
def model_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "model_dir", str(tmp_path))
    registry._cache.clear()
    return tmp_path


# ------------------------------------------------------------------ feature generation


def test_feature_vector_shape_and_values():
    hist = {"overall": 20.0, "by_dept": {"1": 12.0}, "by_dept_hour": {"1:9": 30.0}}
    vec = wait_model.make_vector([1, 2], hist, dept=1, priority="HIGH",
                                 at=datetime(2026, 11, 14, 9, 30, tzinfo=UTC),   # Saturday
                                 queue_ahead=7, doctors=3, arrivals_prev_hour=5)
    names = wait_model.feature_names([1, 2])
    assert len(vec) == len(names)
    got = dict(zip(names, vec, strict=True))
    assert got["priority"] == 2 and got["is_weekend"] == 1.0
    assert got["queue_ahead"] == 7 and got["hist_avg_wait"] == 30.0
    assert got["dept_1"] == 1.0 and got["dept_2"] == 0.0


def test_history_falls_back_when_cell_is_unknown():
    hist = {"overall": 20.0, "by_dept": {"1": 12.0}, "by_dept_hour": {}}
    vec = wait_model.make_vector([1], hist, dept=1, priority="LOW", at=T0, queue_ahead=0,
                                 doctors=1, arrivals_prev_hour=0)
    assert vec[wait_model.BASE_FEATURES.index("hist_avg_wait")] == 12.0


# ------------------------------------------------------------------ wait-time training


def test_time_based_split_and_model_selection():
    result = wait_model.train_from_rows(fake_rows())
    f = result["facts"]
    assert f["train"] + f["validation"] + f["test"] == 900
    assert f["test_from"] > T0.isoformat()
    assert set(result["report"]) == {"baseline_train_median", "baseline_dept_hour_mean",
                                     "linear_regression", "random_forest"}
    winner = result["winner"]
    assert result["report"][winner]["validation"]["mae"] == min(
        m["validation"]["mae"] for m in result["report"].values())
    assert {"mae", "rmse", "r2"} <= set(result["report"][winner]["test"])
    assert result["report"]["random_forest"]["test"]["mae"] < \
        result["report"]["baseline_dept_hour_mean"]["test"]["mae"]
    assert result["report"]["random_forest"]["test"]["mae"] < \
        result["report"]["baseline_train_median"]["test"]["mae"]


def test_median_baseline_is_the_training_median_and_scored_on_test():
    rows = sorted(fake_rows(), key=lambda r: r.queued)
    result = wait_model.train_from_rows(rows)
    a, b = int(900 * wait_model.SPLIT[0]), int(900 * sum(wait_model.SPLIT))
    train_median = float(np.median([r.wait for r in rows[:a]]))
    test_waits = np.array([r.wait for r in rows[b:]])
    expected_mae = round(float(np.mean(np.abs(test_waits - train_median))), 3)
    assert result["report"]["baseline_train_median"]["test"]["mae"] == expected_mae
    # A constant predictor can never explain more than the test mean does.
    assert result["report"]["baseline_train_median"]["test"]["r2"] <= 0
    model = wait_model.MedianBaseline(train_median)
    assert set(model.predict(np.zeros((5, 3)))) == {train_median}


def test_history_table_uses_training_rows_only():
    rows = fake_rows()
    table = wait_model.history_table(rows[:100])
    assert table["overall"] == pytest.approx(np.mean([r.wait for r in rows[:100]]), abs=0.01)


def test_too_little_data_is_rejected():
    with pytest.raises(ValueError, match="Not enough"):
        wait_model.train_from_rows(fake_rows(50))


def test_predict_minutes_is_non_negative_and_reacts_to_load():
    bundle = wait_model.train_from_rows(fake_rows())["bundle"]
    calm = wait_model.predict_minutes(bundle, dept=1, priority="NORMAL", at=T0, queue_ahead=0,
                                      doctors=5, arrivals_prev_hour=1)
    busy = wait_model.predict_minutes(bundle, dept=1, priority="NORMAL", at=T0, queue_ahead=28,
                                      doctors=1, arrivals_prev_hour=10)
    assert 0 <= calm < busy
    with pytest.raises(KeyError):
        wait_model.predict_minutes(bundle, dept=99, priority="NORMAL", at=T0, queue_ahead=0,
                                   doctors=1, arrivals_prev_hour=0)


# ------------------------------------------------------------------ bed forecast


def fake_series(days=70, depts=(1, 2)):
    out = {}
    for d in depts:
        dates = [date(2026, 8, 1) + timedelta(days=i) for i in range(days)]
        peak = [int(30 + 8 * (dt.weekday() < 5) + (i % 3)) for i, dt in enumerate(dates)]
        out[d] = {"dates": dates, "peak": peak, "total": 50}
    return out


def test_bed_forecast_trains_and_picks_best_on_validation():
    result = bed_forecast.train_from_series(fake_series())
    assert set(result["report"]) == {"moving_average_7", "seasonal_naive", "linear_regression",
                                     "random_forest"}
    best = min(result["report"], key=lambda k: result["report"][k]["validation"]["mae"])
    assert result["winner"] == best
    assert result["report"][best]["test"]["mae_by_horizon"].keys() == set(range(1, 8))


def test_bed_forecast_needs_enough_history():
    with pytest.raises(ValueError, match="35 days"):
        bed_forecast.train_from_series(fake_series(days=20))


def test_forecast_fractions_stay_in_bounds():
    frac = [0.5] * 20
    for kind in ("moving_average_7", "seasonal_naive"):
        out = bed_forecast.forecast_fracs(kind, None, frac, date(2026, 9, 1), 7)
        assert len(out) == 7 and all(0 <= v <= 1.5 for v in out)


# ------------------------------------------------------------------ registry and API


def test_registry_round_trip_and_missing(model_dir):
    with pytest.raises(registry.ModelUnavailable):
        registry.load_bundle("wait_time")
    registry.save_bundle("wait_time", {"algorithm": "x"})
    assert registry.load_bundle("wait_time")["algorithm"] == "x"
    (model_dir / registry.FILES["wait_time"]).write_bytes(b"not a model")
    registry._cache.clear()
    with pytest.raises(registry.ModelUnavailable):
        registry.load_bundle("wait_time")


def test_prediction_api_without_model_is_503(client, login, department, model_dir):
    r = client.post("/api/predictions/wait-time", json={"department_id": department.id},
                    headers=login(Role.STAFF))
    assert r.status_code == 503 and "train" in r.json()["detail"].lower()
    assert client.get("/api/predictions/bed-demand", headers=login(Role.STAFF)).status_code == 503


def test_wait_time_api_validation_and_rbac(client, login, db, department, model_dir):
    rows = [wait_model.Row(r.queued, department.id, r.priority, r.queue_ahead, r.doctors,
                           r.arrivals_prev_hour, r.wait) for r in fake_rows()]
    registry.save_bundle("wait_time", wait_model.train_from_rows(rows)["bundle"])
    h = login(Role.STAFF)
    assert client.post("/api/predictions/wait-time", json={"department_id": department.id}).status_code == 401
    ok = client.post("/api/predictions/wait-time", headers=h, json={
        "department_id": department.id, "priority": "HIGH", "queue_length": 12, "doctors_available": 2})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["predicted_wait_minutes"] >= 0
    assert body["input_sources"] == {"queue_length": "provided", "doctors_available": "provided",
                                     "arrivals_last_hour": "live"}
    for bad in ({}, {"department_id": 0}, {"department_id": department.id, "priority": "URGENT"},
                {"department_id": department.id, "queue_length": -1},
                {"department_id": department.id, "queue_length": "many"}):
        assert client.post("/api/predictions/wait-time", headers=h, json=bad).status_code == 422, bad
    assert client.post("/api/predictions/wait-time", headers=h,
                       json={"department_id": 9999}).status_code == 404
    assert client.post("/api/predictions/wait-time", headers=h,
                       json={"patient_id": 424242}).status_code == 404


def test_wait_time_for_a_queued_patient(client, login, db, department, doctor, make_patient, advance,
                                        model_dir):
    from app.models.enums import FlowEventType as E
    registry.save_bundle("wait_time", wait_model.train_from_rows(
        [wait_model.Row(r.queued, department.id, r.priority, r.queue_ahead, r.doctors,
                        r.arrivals_prev_hour, r.wait) for r in fake_rows()])["bundle"])
    p = make_patient()
    advance(p.id, E.QUEUED, priority="HIGH")
    r = client.post("/api/predictions/wait-time", json={"patient_id": p.id}, headers=login(Role.DOCTOR))
    assert r.status_code == 200 and r.json()["priority"] == "HIGH"
    assert r.json()["inputs"]["queue_length"] == 0.0           # nobody is ahead of a lone patient


def test_wait_time_counts_only_patients_ahead(client, login, db, department, doctor, make_patient,
                                              advance, model_dir):
    """Regression: queue_length used to be the whole queue, so the first patient in a queue of
    three was predicted as if three people were ahead."""
    from app.models.enums import FlowEventType as E
    registry.save_bundle("wait_time", wait_model.train_from_rows(
        [wait_model.Row(r.queued, department.id, r.priority, r.queue_ahead, r.doctors,
                        r.arrivals_prev_hour, r.wait) for r in fake_rows()])["bundle"])
    patients = [make_patient() for _ in range(3)]
    for p in patients:
        advance(p.id, E.QUEUED)
    h = login(Role.STAFF)
    ahead = []
    for p in patients:
        r = client.post("/api/predictions/wait-time", json={"patient_id": p.id}, headers=h)
        assert r.status_code == 200, r.text
        ahead.append(r.json()["inputs"]["queue_length"])
        assert r.json()["input_sources"]["queue_length"] == "live"
    assert ahead == [0.0, 1.0, 2.0]
    # A hypothetical new arrival joins behind all three.
    r = client.post("/api/predictions/wait-time", json={"department_id": department.id}, headers=h)
    assert r.json()["inputs"]["queue_length"] == 3.0


def test_bed_demand_api(client, login, db, department, model_dir):
    today = datetime.now(UTC).date()
    for i in range(1, 61):
        day = today - timedelta(days=i)
        for hour in (6, 14):
            db.add(HospitalMetric(timestamp=datetime.combine(day, datetime.min.time(), tzinfo=UTC)
                                  .replace(hour=hour), department_id=department.id,
                                  occupied_beds=20 + (day.weekday() < 5) * 5 + hour // 7,
                                  total_beds=40))
    from app.models import Bed
    for n in range(40):
        db.add(Bed(department_id=department.id, bed_number=f"B{n}", bed_type="GENERAL"))
    db.commit()
    series = bed_forecast.daily_series(db, today)
    registry.save_bundle("bed_forecast", bed_forecast.train_from_series(series)["bundle"])
    h = login(Role.ADMIN)
    r = client.get("/api/predictions/bed-demand?days=3", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["hospital_total"]) == 3
    assert body["hospital_total"][0]["date"] == str(today + timedelta(days=1))
    day = body["departments"][0]["days"][0]
    assert day["beds_in_service"] == 40
    assert day["potential_shortage"] == max(0, day["expected_bed_demand"] - 40)
    assert 20 <= day["expected_bed_demand"] <= 35
    assert client.get("/api/predictions/bed-demand?days=8", headers=h).status_code == 422
    assert client.get("/api/predictions/bed-demand?department_id=999", headers=h).status_code == 404
    assert client.get("/api/predictions/bed-demand", headers=login(Role.DOCTOR)).status_code == 403
    assert client.get("/api/predictions/models", headers=login(Role.STAFF)).status_code == 403
    assert client.get("/api/predictions/models", headers=h).status_code == 200


def test_bed_demand_without_history_is_409(client, login, db, department, model_dir):
    registry.save_bundle("bed_forecast", bed_forecast.train_from_series(fake_series())["bundle"])
    r = client.get("/api/predictions/bed-demand", headers=login(Role.ADMIN))
    assert r.status_code == 409


# ------------------------------------------------------------------ end to end on generated data


def test_train_on_generated_data(db, model_dir):
    seed(db)
    generate(db, patients=700, days=14, seed=11, now=datetime(2026, 11, 10, 12, tzinfo=UTC))
    rows, facts = wait_model.build_rows(db)
    assert facts["priority_match_pct"] == 100.0                  # every visit found its priority
    result = wait_model.train(db)
    assert result["report"][result["winner"]]["test"]["mae"] < 30
    assert db.query(ModelVersion).count() == 0                   # recording is the CLI's job
    from app.ml.train import _record
    row = _record(db, "wait_time", result, "test", result["bundle"]["features"])
    assert row.is_active and row.mae is not None
    with pytest.raises(ValueError, match="35 days"):
        bed_forecast.train(db, until=date(2026, 11, 10))
