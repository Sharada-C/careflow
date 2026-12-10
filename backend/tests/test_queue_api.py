from datetime import timedelta

from app.core.database import utcnow
from app.models.enums import FlowEventType as E
from app.models.enums import Role


def _queue(client, headers, department, **params):
    r = client.get(f"/api/queue/{department.id}", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_queue_orders_by_priority_then_arrival(client, login, make_patient, advance, department):
    h = login(Role.STAFF)
    low, normal_early, normal_late, emergency = (make_patient() for _ in range(4))
    advance(low.id, E.QUEUED, priority="LOW")
    advance(normal_early.id, E.QUEUED, priority="NORMAL")
    advance(normal_late.id, E.QUEUED, priority="NORMAL")
    advance(emergency.id, E.QUEUED, priority="EMERGENCY")

    q = _queue(client, h, department)
    order = [e["patient_id"] for e in q["entries"]]
    assert order[0] == emergency.id and order[-1] == low.id
    assert order.index(normal_early.id) < order.index(normal_late.id)
    assert [e["position"] for e in q["entries"]] == [1, 2, 3, 4]
    assert q["length"] == 4


def test_estimated_wait_uses_position_and_doctors_on_duty(
    client, login, make_patient, advance, department, doctor
):
    h = login(Role.STAFF)
    for _ in range(3):
        advance(make_patient().id, E.QUEUED)
    q = _queue(client, h, department)
    assert q["doctors_on_duty"] == 1
    assert [e["estimated_wait_minutes"] for e in q["entries"]] == [0, 15, 30]


def test_emergency_patient_jumps_the_queue(client, login, make_patient, advance, department):
    h = login(Role.STAFF)
    first, second = make_patient(), make_patient()
    advance(first.id, E.QUEUED)
    advance(second.id, E.QUEUED)
    r = client.put(
        f"/api/queue/{department.id}/patients/{second.id}", headers=h, json={"priority": "EMERGENCY"}
    )
    assert r.status_code == 200 and r.json()["position"] == 1
    assert _queue(client, h, department)["entries"][0]["patient_id"] == second.id


def test_priority_changes_are_audited(client, login, make_patient, advance, department, db):
    from sqlalchemy import select

    from app.models import AuditLog

    h = login(Role.STAFF)
    p = make_patient()
    advance(p.id, E.QUEUED, priority="NORMAL")
    url = f"/api/queue/{department.id}/patients/{p.id}"
    assert client.put(url, headers=h, json={"priority": "EMERGENCY"}).status_code == 200
    assert client.put(url, headers=h, json={"priority": "EMERGENCY"}).status_code == 200  # no change
    rows = db.scalars(select(AuditLog).where(AuditLog.action == "CHANGE_QUEUE_PRIORITY")).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.user_id is not None and row.entity == "queue_entry"
    assert row.details == {
        "patient_id": p.id, "department_id": department.id, "from": "NORMAL", "to": "EMERGENCY",
    }


def test_refused_priority_change_is_not_audited(client, login, make_patient, advance, department, db):
    from sqlalchemy import select

    from app.models import AuditLog

    p = make_patient()
    advance(p.id, E.CONSULTATION_STARTED)
    r = client.put(f"/api/queue/{department.id}/patients/{p.id}", headers=login(Role.STAFF),
                   json={"priority": "EMERGENCY"})
    assert r.status_code == 409
    assert db.scalars(select(AuditLog).where(AuditLog.action == "CHANGE_QUEUE_PRIORITY")).all() == []


def test_add_to_queue_via_endpoint(client, login, make_patient, advance, department):
    h = login(Role.STAFF)
    p = make_patient()
    advance(p.id, E.TRIAGED)
    r = client.post(
        f"/api/queue/{department.id}/patients", headers=h, json={"patient_id": p.id, "priority": "HIGH"}
    )
    assert r.status_code == 201
    assert r.json()["priority"] == "HIGH" and r.json()["position"] == 1
    assert client.get(f"/api/patient-flow/{p.id}", headers=h).json()["current_state"] == "QUEUED"


def test_cannot_queue_untriaged_patient_or_queue_twice(client, login, make_patient, advance, department):
    h = login(Role.STAFF)
    fresh = make_patient()
    url = f"/api/queue/{department.id}/patients"
    assert client.post(url, headers=h, json={"patient_id": fresh.id}).status_code == 409
    queued = make_patient()
    advance(queued.id, E.QUEUED)
    assert client.post(url, headers=h, json={"patient_id": queued.id}).status_code == 409


def test_consultation_lifecycle_through_queue_updates(
    client, login, make_patient, advance, department, doctor
):
    staff = login(Role.STAFF)
    p = make_patient()
    advance(p.id, E.QUEUED)
    url = f"/api/queue/{department.id}/patients/{p.id}"

    assigned = client.put(url, headers=staff, json={"doctor_id": doctor.id})
    assert assigned.status_code == 200 and assigned.json()["doctor_id"] == doctor.id

    started = client.put(url, headers=login(Role.DOCTOR), json={"status": "IN_CONSULTATION"})
    assert started.status_code == 200 and started.json()["status"] == "IN_CONSULTATION"
    assert _queue(client, staff, department)["length"] == 0  # no longer WAITING
    assert _queue(client, staff, department, status="IN_CONSULTATION")["length"] == 1

    done = client.put(url, headers=login(Role.DOCTOR), json={"status": "DONE"})
    assert done.status_code == 200 and done.json()["status"] == "DONE"
    assert client.get(f"/api/patient-flow/{p.id}", headers=staff).json()["current_state"] == (
        "CONSULTATION_ENDED"
    )


def test_cannot_change_priority_after_consultation_started(
    client, login, make_patient, advance, department
):
    p = make_patient()
    advance(p.id, E.CONSULTATION_STARTED)
    r = client.put(
        f"/api/queue/{department.id}/patients/{p.id}",
        headers=login(Role.STAFF),
        json={"priority": "EMERGENCY"},
    )
    assert r.status_code == 409


def test_left_without_being_seen(client, login, make_patient, advance, department, db):
    h = login(Role.STAFF)
    p = make_patient()
    advance(p.id, E.QUEUED)
    r = client.put(f"/api/queue/{department.id}/patients/{p.id}", headers=h, json={"status": "LEFT"})
    assert r.status_code == 200 and r.json()["status"] == "LEFT"
    assert client.get(f"/api/patient-flow/{p.id}", headers=h).json()["current_state"] == "DISCHARGED"
    assert _queue(client, h, department)["length"] == 0


def test_doctor_from_another_department_cannot_be_assigned(
    client, login, make_patient, advance, department, db
):
    from app.core.security import hash_password
    from app.models import Department, Doctor, User

    other = Department(name="Neurology")
    db.add(other)
    db.flush()
    user = User(name="Dr Other", email="o@example.com", password_hash=hash_password("x" * 10),
                role="DOCTOR")
    db.add(user)
    db.flush()
    foreign = Doctor(user_id=user.id, department_id=other.id, specialization="N", license_number="O-1")
    db.add(foreign)
    db.commit()

    p = make_patient()
    advance(p.id, E.QUEUED)
    r = client.put(
        f"/api/queue/{department.id}/patients/{p.id}",
        headers=login(Role.STAFF),
        json={"doctor_id": foreign.id},
    )
    assert r.status_code == 400


def test_doctor_role_restrictions(client, login, make_patient, advance, department, doctor):
    p = make_patient()
    advance(p.id, E.QUEUED)
    url = f"/api/queue/{department.id}/patients/{p.id}"
    d = login(Role.DOCTOR)
    assert client.put(url, headers=d, json={"priority": "EMERGENCY"}).status_code == 403
    assert client.put(url, headers=d, json={"doctor_id": doctor.id}).status_code == 403
    assert client.put(url, headers=d, json={"status": "LEFT"}).status_code == 403
    assert client.post(
        f"/api/queue/{department.id}/patients", headers=d, json={"patient_id": p.id}
    ).status_code == 403


def test_queue_unknown_department_and_patient(client, login):
    h = login(Role.STAFF)
    assert client.get("/api/queue/999", headers=h).status_code == 404
    assert client.put("/api/queue/999/patients/1", headers=h, json={}).status_code == 404


def test_queue_entry_missing_is_404(client, login, make_patient, department):
    p = make_patient()
    r = client.put(f"/api/queue/{department.id}/patients/{p.id}", headers=login(Role.STAFF), json={})
    assert r.status_code == 404


def test_appointment_is_linked_to_the_queue_and_completes(
    client, login, make_patient, advance, department, doctor
):
    staff = login(Role.STAFF)
    p = make_patient()
    appt = client.post(
        "/api/appointments",
        headers=staff,
        json={"patient_id": p.id, "department_id": department.id,
              "appointment_date": utcnow().date().isoformat()},
    ).json()
    advance(p.id, E.TRIAGED)
    r = client.post(
        f"/api/queue/{department.id}/patients",
        headers=staff,
        json={"patient_id": p.id, "appointment_id": appt["id"]},
    )
    assert r.status_code == 201
    assert client.get(f"/api/appointments/{appt['id']}", headers=staff).json()["status"] == "WAITING"

    # QUEUED was recorded "now" via the API, so continue with zero spacing (no future timestamps).
    advance(p.id, E.CONSULTATION_ENDED, step=0)
    assert client.get(f"/api/appointments/{appt['id']}", headers=staff).json()["status"] == "COMPLETED"


def test_queue_rejects_an_appointment_for_a_different_patient(
    client, login, make_patient, advance, department
):
    staff = login(Role.STAFF)
    owner, other = make_patient(), make_patient()
    appt = client.post(
        "/api/appointments",
        headers=staff,
        json={"patient_id": owner.id, "department_id": department.id,
              "appointment_date": (utcnow() + timedelta(days=1)).date().isoformat()},
    ).json()
    advance(other.id, E.TRIAGED)
    r = client.post(
        f"/api/queue/{department.id}/patients",
        headers=staff,
        json={"patient_id": other.id, "appointment_id": appt["id"]},
    )
    assert r.status_code == 400
