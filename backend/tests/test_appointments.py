from datetime import timedelta

import pytest

from app.core.database import utcnow
from app.models.enums import Role

TODAY = lambda: utcnow().date().isoformat()  # noqa: E731


def body(patient, department, **extra):
    return {
        "patient_id": patient.id,
        "department_id": department.id,
        "appointment_date": TODAY(),
        "reason": "Chest pain",
        **extra,
    }


def test_create_defaults_to_scheduled_normal(client, login, make_patient, department):
    r = client.post("/api/appointments", headers=login(Role.STAFF), json=body(make_patient(), department))
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "SCHEDULED" and r.json()["priority"] == "NORMAL"


def test_client_cannot_set_initial_status(client, login, make_patient, department):
    r = client.post(
        "/api/appointments",
        headers=login(Role.STAFF),
        json=body(make_patient(), department, status="COMPLETED"),
    )
    assert r.status_code == 201 and r.json()["status"] == "SCHEDULED"


def test_validation(client, login, make_patient, department, doctor, db):
    h = login(Role.STAFF)
    p = make_patient()
    assert client.post("/api/appointments", headers=h, json=body(p, department, patient_id=999)).status_code == 400
    assert client.post("/api/appointments", headers=h, json=body(p, department, department_id=999)).status_code == 400
    assert client.post("/api/appointments", headers=h, json=body(p, department, doctor_id=999)).status_code == 400
    past = (utcnow() - timedelta(days=10)).date().isoformat()
    assert client.post("/api/appointments", headers=h, json=body(p, department, appointment_date=past)).status_code == 422
    assert client.post("/api/appointments", headers=h, json=body(p, department, priority="URGENTISH")).status_code == 422

    p.is_active = False
    db.commit()
    assert client.post("/api/appointments", headers=h, json=body(p, department)).status_code == 400


def test_doctor_must_belong_to_the_department(client, login, make_patient, department, doctor):
    h = login(Role.STAFF)
    other = client.post("/api/departments", headers=login(Role.ADMIN), json={"name": "Neurology"}).json()
    r = client.post(
        "/api/appointments",
        headers=h,
        json={"patient_id": make_patient().id, "department_id": other["id"], "doctor_id": doctor.id,
              "appointment_date": TODAY()},
    )
    assert r.status_code == 400


def test_doctor_daily_capacity_is_enforced_and_cancelled_frees_a_slot(
    client, login, make_patient, department, doctor, db
):
    h = login(Role.STAFF)
    doctor.max_daily_appointments = 2
    db.commit()
    made = [
        client.post("/api/appointments", headers=h, json=body(make_patient(), department, doctor_id=doctor.id))
        for _ in range(2)
    ]
    assert [m.status_code for m in made] == [201, 201]
    third = body(make_patient(), department, doctor_id=doctor.id)
    assert client.post("/api/appointments", headers=h, json=third).status_code == 409

    client.put(f"/api/appointments/{made[0].json()['id']}", headers=h, json={"status": "CANCELLED"})
    assert client.post("/api/appointments", headers=h, json=third).status_code == 201


@pytest.mark.parametrize(
    "start,new,ok",
    [
        ("SCHEDULED", "CHECKED_IN", True),
        ("SCHEDULED", "CANCELLED", True),
        ("SCHEDULED", "NO_SHOW", True),
        ("SCHEDULED", "COMPLETED", False),
        ("SCHEDULED", "IN_CONSULTATION", False),
    ],
)
def test_status_transitions_from_scheduled(client, login, make_patient, department, start, new, ok):
    h = login(Role.STAFF)
    a = client.post("/api/appointments", headers=h, json=body(make_patient(), department)).json()
    assert a["status"] == start
    r = client.put(f"/api/appointments/{a['id']}", headers=h, json={"status": new})
    assert r.status_code == (200 if ok else 409), r.text


def test_terminal_appointments_are_frozen(client, login, make_patient, department):
    h = login(Role.STAFF)
    a = client.post("/api/appointments", headers=h, json=body(make_patient(), department)).json()
    client.put(f"/api/appointments/{a['id']}", headers=h, json={"status": "CANCELLED"})
    r = client.put(f"/api/appointments/{a['id']}", headers=h, json={"reason": "changed my mind"})
    assert r.status_code == 409


def test_null_for_required_fields_is_rejected(client, login, make_patient, department):
    h = login(Role.STAFF)
    a = client.post("/api/appointments", headers=h, json=body(make_patient(), department)).json()
    for field in ("status", "priority", "appointment_date"):
        r = client.put(f"/api/appointments/{a['id']}", headers=h, json={field: None})
        assert r.status_code == 422, field


def test_doctor_role_may_only_advance_consultation_status(client, login, make_patient, department):
    staff, doc = login(Role.STAFF), login(Role.DOCTOR)
    a = client.post("/api/appointments", headers=staff, json=body(make_patient(), department)).json()
    url = f"/api/appointments/{a['id']}"
    client.put(url, headers=staff, json={"status": "CHECKED_IN"})

    assert client.put(url, headers=doc, json={"status": "CANCELLED"}).status_code == 403
    assert client.put(url, headers=doc, json={"reason": "edited"}).status_code == 403
    assert client.put(url, headers=doc, json={"status": "IN_CONSULTATION"}).status_code == 200
    assert client.put(url, headers=doc, json={"status": "COMPLETED"}).status_code == 200


def test_listing_filters_and_pagination(client, login, make_patient, department):
    h = login(Role.STAFF)
    p1, p2 = make_patient(), make_patient()
    tomorrow = (utcnow() + timedelta(days=1)).date().isoformat()
    client.post("/api/appointments", headers=h, json=body(p1, department))
    client.post("/api/appointments", headers=h, json=body(p1, department, appointment_date=tomorrow))
    client.post("/api/appointments", headers=h, json=body(p2, department))

    def total(**params):
        return client.get("/api/appointments", headers=h, params=params).json()["total"]

    assert total() == 3
    assert total(patient_id=p1.id) == 2
    assert total(date_from=tomorrow) == 1
    assert total(date_to=TODAY()) == 2
    assert total(status="SCHEDULED") == 3 and total(status="COMPLETED") == 0
    page = client.get("/api/appointments", headers=h, params={"size": 2, "page": 2}).json()
    assert len(page["items"]) == 1


def test_get_missing_is_404(client, login):
    assert client.get("/api/appointments/999", headers=login(Role.STAFF)).status_code == 404
    assert client.put("/api/appointments/999", headers=login(Role.STAFF), json={}).status_code == 404


def test_only_admin_and_staff_create_appointments(client, login, make_patient, department):
    r = client.post("/api/appointments", headers=login(Role.DOCTOR), json=body(make_patient(), department))
    assert r.status_code == 403
    assert client.post("/api/appointments", json={}).status_code == 401
