from datetime import UTC, datetime, timedelta

from app.models import Alert, AuditLog, Department, HospitalMetric
from app.models.enums import AlertStatus, Role
from app.models.enums import BottleneckCategory as C
from app.models.enums import Severity as S
from app.services import alert_service
from app.services import bottleneck_service as b

NOW = datetime(2026, 11, 11, 19, 30, tzinfo=UTC)      # a Wednesday evening


def state(**kw):
    base = {"department_id": 1, "name": "Emergency", "current_wait_min": 20.0, "queue_length": 3,
            "doctors_available": 5, "arrivals_last_hour": 3, "beds_in_service": 10,
            "beds_available": 6, "occupancy_pct": 40.0}
    return b.DeptState(**{**base, **kw})


BASE = b.Baseline(samples=60, wait_min=29.0, queue_length=4.0, doctors=5.0, arrivals=8.0)


def cats(result):
    return {f.category: f.severity for f in result.findings}


def test_spec_example_wait_51_vs_29_is_high():
    result = b.evaluate(state(current_wait_min=51.0), BASE)
    finding = result.primary
    assert finding.category == C.HIGH_WAIT_TIME
    assert finding.deviation_pct == 75.9
    assert finding.severity == S.HIGH


def test_normal_state_has_no_findings():
    result = b.evaluate(state(), BASE)
    assert not result.detected and result.severity is None and result.primary is None


def test_wait_grading_boundaries():
    for wait, expected in [(34.0, None), (37.0, S.LOW), (44.0, S.MEDIUM), (51.0, S.HIGH), (74.0, S.CRITICAL)]:
        got = cats(b.evaluate(state(current_wait_min=wait), BASE)).get(C.HIGH_WAIT_TIME)
        assert got == expected, wait


def test_small_absolute_wait_is_ignored():
    base = b.Baseline(samples=60, wait_min=2.0, queue_length=1, doctors=3, arrivals=2)
    assert not b.evaluate(state(current_wait_min=9.0), base).detected   # +350% but only 9 minutes


def test_queue_needs_minimum_length_and_ratio():
    assert C.HIGH_QUEUE not in cats(b.evaluate(state(queue_length=4), b.Baseline(60, 29, 1.0, 5, 8)))
    assert cats(b.evaluate(state(queue_length=12), BASE))[C.HIGH_QUEUE] == S.HIGH      # 3x


def test_doctor_shortage_direction():
    assert cats(b.evaluate(state(doctors_available=3), BASE))[C.DOCTOR_SHORTAGE] == S.MEDIUM  # 60%
    assert C.DOCTOR_SHORTAGE not in cats(b.evaluate(state(doctors_available=5), BASE))
    tiny = b.Baseline(60, 29, 4, 1.0, 8)
    assert C.DOCTOR_SHORTAGE not in cats(b.evaluate(state(doctors_available=0), tiny))


def test_occupancy_and_bed_shortage():
    full = b.evaluate(state(occupancy_pct=100.0, beds_available=0), None)
    assert cats(full) == {C.HIGH_OCCUPANCY: S.CRITICAL, C.BED_SHORTAGE: S.HIGH}
    assert not b.evaluate(state(occupancy_pct=89.0), None).detected
    few_beds = state(beds_in_service=2, beds_available=0, occupancy_pct=100.0)
    assert not b.evaluate(few_beds, None).detected


def test_without_enough_baseline_only_absolute_rules_fire():
    thin = b.Baseline(samples=3, wait_min=5, queue_length=1, doctors=5, arrivals=1)
    assert not b.evaluate(state(current_wait_min=90, queue_length=30), thin).detected
    assert not b.evaluate(state(current_wait_min=90, queue_length=30), None).detected


def test_overall_severity_primary_and_contributors():
    result = b.evaluate(state(current_wait_min=80.0, queue_length=14, doctors_available=2,
                              arrivals_last_hour=20), BASE)
    assert result.severity == S.CRITICAL
    assert result.primary.category in (C.HIGH_WAIT_TIME, C.HIGH_QUEUE)
    assert result.primary not in result.contributors
    assert len(result.recommended_actions) == len(result.findings)


# ------------------------------------------------------------------ baseline from snapshots


def add_metrics(db, dept_id, days, hours, **kw):
    for d in range(1, days + 1):
        for h in hours:
            ts = (NOW - timedelta(days=d)).replace(hour=h, minute=0)
            db.add(HospitalMetric(timestamp=ts, department_id=dept_id, **{
                "queue_length": 4, "doctors_on_duty": 5, "arrivals": 8, "consultations_started": 6,
                "avg_wait_min": 29.0, "occupied_beds": 5, "total_beds": 10, **kw}))
    db.commit()


def test_baseline_uses_same_hour_band_and_day_type(db, department):
    add_metrics(db, department.id, 14, [18, 19, 20])
    add_metrics(db, department.id, 14, [3], queue_length=99)          # wrong hour: ignored
    base = b.compute_baseline(db, department.id, NOW)
    assert base.queue_length == 4.0 and base.wait_min == 29.0 and base.doctors == 5.0
    assert base.samples == 3 * 10                                      # weekdays only (Wed target)


def test_baseline_excludes_today_and_empty_is_safe(db, department):
    db.add(HospitalMetric(timestamp=NOW.replace(minute=0), department_id=department.id,
                          queue_length=50, doctors_on_duty=1, arrivals=50,
                          consultations_started=50, avg_wait_min=200.0, occupied_beds=1, total_beds=1))
    db.commit()
    assert b.compute_baseline(db, department.id, NOW).samples == 0


def test_baseline_wait_none_when_few_consultations(db, department):
    add_metrics(db, department.id, 14, [19], consultations_started=1)
    assert b.compute_baseline(db, department.id, NOW).wait_min is None


# ------------------------------------------------------------------ integration + alerts API


def make_surge(db, department, make_patient, advance):
    """Baseline of calm evenings, then 8 patients who have been queued for ~70 minutes."""
    from app.models.enums import FlowEventType as E
    from app.services.patient_flow import record_event
    add_metrics(db, department.id, 14, [18, 19, 20], queue_length=2, arrivals=3, avg_wait_min=10.0)
    for _ in range(8):
        p = make_patient()
        record_event(db, p.id, E.ARRIVED, timestamp=NOW - timedelta(minutes=75))
        record_event(db, p.id, E.REGISTERED, timestamp=NOW - timedelta(minutes=73))
        record_event(db, p.id, E.TRIAGED, timestamp=NOW - timedelta(minutes=72))
        record_event(db, p.id, E.QUEUED, department_id=department.id, timestamp=NOW - timedelta(minutes=70))
    db.commit()


def test_detect_flags_surge(db, department, doctor, make_patient, advance):
    make_surge(db, department, make_patient, advance)
    result = b.detect(db, NOW)[0]
    assert result.state.queue_length == 8
    assert result.state.current_wait_min >= 60
    assert result.severity in (S.HIGH, S.CRITICAL)
    assert {f.category for f in result.findings} >= {C.HIGH_WAIT_TIME, C.HIGH_QUEUE}


def test_bottleneck_api_rbac_and_shape(client, login, db, department):
    assert client.get("/api/bottlenecks").status_code == 401
    for role in (Role.DOCTOR, Role.STAFF):
        assert client.get("/api/bottlenecks", headers=login(role)).status_code == 403
    r = client.get("/api/bottlenecks", headers=login(Role.ADMIN))
    assert r.status_code == 200
    assert r.json()["departments"][0]["department"] == "Emergency"
    assert client.get(f"/api/bottlenecks/{department.id}", headers=login(Role.ADMIN)).status_code == 200
    assert client.get("/api/bottlenecks/9999", headers=login(Role.ADMIN)).status_code == 404
    assert client.get("/api/bottlenecks?baseline_days=1", headers=login(Role.ADMIN)).status_code == 422


def results_for(db):
    return b.detect(db, NOW)


def test_alert_sync_lifecycle(db, department, doctor, make_patient, advance):
    make_surge(db, department, make_patient, advance)
    counts = alert_service.sync_alerts(db, results_for(db), NOW)
    db.commit()
    assert counts["created"] >= 3 and counts["resolved"] == 0
    types = {a.type for a in db.query(Alert).all()}
    assert {"HIGH_WAIT_TIME", "HIGH_QUEUE", "EMERGENCY_OVERLOAD"} <= types

    again = alert_service.sync_alerts(db, results_for(db), NOW)               # idempotent
    db.commit()
    assert again["created"] == 0 and again["updated"] == counts["created"]

    alert = db.query(Alert).filter_by(type="HIGH_QUEUE").one()
    alert.status = AlertStatus.ACKNOWLEDGED.value
    db.commit()
    alert_service.sync_alerts(db, results_for(db), NOW)
    db.commit()
    db.refresh(alert)
    assert alert.status == AlertStatus.ACKNOWLEDGED.value                      # stays acknowledged

    calm_results = [b.evaluate(state(department_id=department.id), BASE)]      # problem has cleared
    calm = alert_service.sync_alerts(db, calm_results, NOW)
    db.commit()
    assert calm["resolved"] >= 3
    assert db.query(Alert).filter(Alert.status != "RESOLVED").count() == 0


def test_alerts_api_flow_rbac_and_audit(client, login, db, department):
    alert = Alert(type="HIGH_QUEUE", severity="HIGH", department_id=department.id, message="x")
    db.add(alert)
    db.commit()
    admin, staff, doc = login(Role.ADMIN), login(Role.STAFF), login(Role.DOCTOR)

    assert client.get("/api/alerts", headers=doc).status_code == 403
    assert len(client.get("/api/alerts?status=ACTIVE", headers=staff).json()) == 1
    assert client.get("/api/alerts?severity=LOW", headers=staff).json() == []
    assert client.get("/api/alerts?status=BOGUS", headers=staff).status_code == 422

    assert client.post(f"/api/alerts/{alert.id}/resolve", headers=staff).status_code == 403
    assert client.post("/api/alerts/refresh", headers=staff).status_code == 403
    assert client.post("/api/alerts/999/acknowledge", headers=staff).status_code == 404

    assert client.post(f"/api/alerts/{alert.id}/acknowledge", headers=staff).json()["status"] == "ACKNOWLEDGED"
    assert client.post(f"/api/alerts/{alert.id}/acknowledge", headers=staff).status_code == 409
    resolved = client.post(f"/api/alerts/{alert.id}/resolve", headers=admin).json()
    assert resolved["status"] == "RESOLVED" and resolved["resolved_at"]
    assert client.post(f"/api/alerts/{alert.id}/resolve", headers=admin).status_code == 409

    r = client.post("/api/alerts/refresh", headers=admin)
    assert r.status_code == 200 and r.json()["open_alerts"] == 0
    actions = {a.action for a in db.query(AuditLog).all()}
    assert {"ACKNOWLEDGE_ALERT", "RESOLVE_ALERT", "REFRESH_ALERTS"} <= actions
    assert db.query(Department).count() == 1
