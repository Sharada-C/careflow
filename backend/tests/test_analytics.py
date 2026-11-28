from datetime import UTC, date, datetime, timedelta

from app.models.enums import FlowEventType as E
from app.models.enums import Role
from app.services.patient_flow import record_event

DAY = datetime(2026, 11, 2, tzinfo=UTC)          # a fixed past Monday
D = "2026-11-02"


def visit(db, patient, department, doctor, queued_at, wait_min, consult_min=10):
    t = queued_at
    record_event(db, patient.id, E.ARRIVED, timestamp=t - timedelta(minutes=10))
    record_event(db, patient.id, E.REGISTERED, timestamp=t - timedelta(minutes=6))
    record_event(db, patient.id, E.TRIAGED, timestamp=t - timedelta(minutes=3))
    record_event(db, patient.id, E.QUEUED, department_id=department.id, timestamp=t)
    start = t + timedelta(minutes=wait_min)
    record_event(db, patient.id, E.DOCTOR_ASSIGNED, doctor_id=doctor.id, timestamp=start)
    record_event(db, patient.id, E.CONSULTATION_STARTED, timestamp=start)
    record_event(db, patient.id, E.CONSULTATION_ENDED, timestamp=start + timedelta(minutes=consult_min))
    record_event(db, patient.id, E.DISCHARGED, timestamp=start + timedelta(minutes=consult_min + 1))


def seed_three(db, department, doctor, make_patient):
    for hour, wait in [(10, 10), (10, 20), (14, 30)]:
        visit(db, make_patient(), department, doctor, DAY.replace(hour=hour, minute=5), wait)
    db.commit()


def test_waiting_times_hand_computed(client, login, db, department, doctor, make_patient):
    seed_three(db, department, doctor, make_patient)
    r = client.get(f"/api/analytics/waiting-times?date_from={D}&date_to={D}&granularity=hour",
                   headers=login(Role.ADMIN))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["overall"] == {"avg_min": 20.0, "p90_min": 28.0, "count": 3}
    by_hour = {p["bucket"][11:13]: p for p in body["series"]}
    assert by_hour["10"]["avg_wait_min"] == 15.0 and by_hour["10"]["count"] == 2
    assert by_hour["14"]["avg_wait_min"] == 30.0
    assert by_hour["11"]["avg_wait_min"] is None and by_hour["11"]["count"] == 0


def test_patient_volume_and_hospital_summary(client, login, db, department, doctor, make_patient):
    seed_three(db, department, doctor, make_patient)
    h = login(Role.ADMIN)
    vol = client.get(f"/api/analytics/patient-volume?date_from={D}&date_to={D}", headers=h).json()
    assert vol["totals"]["arrivals"] == 3 and vol["totals"]["discharges"] == 3
    s = client.get(f"/api/analytics/hospital?date_from={D}&date_to={D}", headers=h).json()
    assert s["arrivals"] == 3 and s["discharges"] == 3 and s["avg_waiting_time_min"] == 20.0
    assert s["total_patients"] >= 3 and s["admissions"] == 0


def test_departments_summary(client, login, db, department, doctor, make_patient):
    seed_three(db, department, doctor, make_patient)
    r = client.get(f"/api/analytics/departments?date_from={D}&date_to={D}", headers=login(Role.ADMIN))
    row = r.json()["departments"][0]
    assert row["name"] == "Emergency" and row["patient_volume"] == 3
    assert row["avg_waiting_time_min"] == 20.0 and row["avg_consultation_min"] == 10.0


def test_empty_range_returns_nulls_not_errors(client, login, department):
    r = client.get("/api/analytics/waiting-times?date_from=2026-01-01&date_to=2026-01-01",
                   headers=login(Role.ADMIN))
    assert r.status_code == 200 and r.json()["overall"]["avg_min"] is None


def test_validation_and_rbac(client, login, department):
    admin = login(Role.ADMIN)
    assert client.get("/api/analytics/hospital?date_from=2026-02-01&date_to=2026-01-01",
                      headers=admin).status_code == 422
    assert client.get("/api/analytics/hospital?date_from=2024-01-01&date_to=2026-01-01",
                      headers=admin).status_code == 422
    assert client.get("/api/analytics/waiting-times?date_from=2026-01-01&date_to=2026-03-01"
                      "&granularity=hour", headers=admin).status_code == 422
    assert client.get("/api/analytics/waiting-times?department_id=999", headers=admin).status_code == 404
    assert client.get("/api/analytics/waiting-times?granularity=week", headers=admin).status_code == 422
    for path in ("hospital", "departments", "waiting-times", "bed-occupancy", "patient-volume"):
        assert client.get(f"/api/analytics/{path}").status_code == 401
        for role in (Role.DOCTOR, Role.STAFF):
            assert client.get(f"/api/analytics/{path}", headers=login(role)).status_code == 403
    assert client.post("/api/analytics/snapshot", headers=login(Role.STAFF)).status_code == 403


def test_snapshot_records_and_is_idempotent(client, login, db, department):
    from app.models import HospitalMetric
    h = login(Role.ADMIN)
    assert client.post("/api/analytics/snapshot", headers=h).json()["departments_recorded"] == 1
    assert client.post("/api/analytics/snapshot", headers=h).status_code == 200
    assert db.query(HospitalMetric).count() == 1
    assert date.today().year >= 2026
