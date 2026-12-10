from datetime import timedelta

from sqlalchemy import func, select

from app.core.database import utcnow
from app.models import Admission, AuditLog, Bed
from app.models.enums import FlowEventType as E
from app.models.enums import Role


def mkbed(db, department, number="E-1", **kw):
    bed = Bed(bed_number=number, department_id=department.id, **kw)
    db.add(bed)
    db.commit()
    return bed


def state(client, headers, patient):
    return client.get(f"/api/patient-flow/{patient.id}", headers=headers).json()["current_state"]


# ------------------------------------------------------------------ beds


def test_admin_creates_beds_staff_cannot(client, login, department):
    body = {"bed_number": "ICU-1", "department_id": department.id, "bed_type": "ICU"}
    assert client.post("/api/beds", headers=login(Role.STAFF), json=body).status_code == 403
    r = client.post("/api/beds", headers=login(Role.ADMIN), json=body)
    assert r.status_code == 201 and r.json()["status"] == "AVAILABLE"
    assert client.post("/api/beds", headers=login(Role.ADMIN), json=body).status_code == 409
    bad = {**body, "bed_number": "X", "bed_type": "HAMMOCK"}
    assert client.post("/api/beds", headers=login(Role.ADMIN), json=bad).status_code == 422


def test_listing_and_available_filters(client, login, db, department):
    h = login(Role.STAFF)
    mkbed(db, department, "A")
    mkbed(db, department, "B", bed_type="ICU")
    mkbed(db, department, "C", status="MAINTENANCE")
    assert client.get("/api/beds", headers=h).json()["total"] == 3
    assert [b["bed_number"] for b in client.get("/api/beds/available", headers=h).json()] == ["A", "B"]
    icu = client.get("/api/beds/available", headers=h, params={"bed_type": "ICU"}).json()
    assert [b["bed_number"] for b in icu] == ["B"]
    assert client.get("/api/beds", headers=h, params={"status": "MAINTENANCE"}).json()["total"] == 1


def test_admin_can_set_maintenance_but_never_occupied_by_hand(client, login, db, department):
    bed = mkbed(db, department)
    h = login(Role.ADMIN)
    assert client.put(f"/api/beds/{bed.id}", headers=h, json={"status": "MAINTENANCE"}).status_code == 200
    assert client.put(f"/api/beds/{bed.id}", headers=h, json={"status": "OCCUPIED"}).status_code == 422
    assert client.put(f"/api/beds/{bed.id}", headers=h, json={"status": None}).status_code == 422
    assert client.put("/api/beds/999", headers=h, json={"status": "AVAILABLE"}).status_code == 404


# ------------------------------------------------------------------ admission


def test_admission_updates_bed_flow_and_audit_together(
    client, login, db, department, make_patient, advance
):
    staff = login(Role.STAFF)
    bed = mkbed(db, department)
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)

    r = client.post(
        "/api/admissions", headers=staff,
        json={"patient_id": p.id, "bed_id": bed.id, "admission_reason": "Observation"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "ACTIVE" and r.json()["bed_number"] == "E-1"

    db.expire_all()
    assert db.get(Bed, bed.id).status == "OCCUPIED"
    assert state(client, staff, p) == "ADMITTED"
    actions = set(db.scalars(select(AuditLog.action)))
    assert {"ASSIGN_BED", "ADMIT_PATIENT"} <= actions


def test_auto_assignment_picks_a_free_bed_of_the_right_type(
    client, login, db, department, make_patient, advance
):
    staff = login(Role.STAFF)
    mkbed(db, department, "G-1")
    icu = mkbed(db, department, "ICU-1", bed_type="ICU")
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    r = client.post(
        "/api/admissions", headers=staff,
        json={"patient_id": p.id, "department_id": department.id, "bed_type": "ICU"},
    )
    assert r.status_code == 201 and r.json()["bed_id"] == icu.id


def test_occupied_bed_gives_409_and_leaves_the_second_patient_untouched(
    client, login, db, department, make_patient, advance
):
    staff = login(Role.STAFF)
    bed = mkbed(db, department)
    first, second = make_patient(), make_patient()
    for p in (first, second):
        advance(p.id, E.CONSULTATION_ENDED)
    assert client.post("/api/admissions", headers=staff,
                       json={"patient_id": first.id, "bed_id": bed.id}).status_code == 201

    r = client.post("/api/admissions", headers=staff, json={"patient_id": second.id, "bed_id": bed.id})
    assert r.status_code == 409 and "not available" in r.json()["detail"]
    assert state(client, staff, second) == "CONSULTATION_ENDED"  # no ADMITTED event leaked


def test_no_free_bed_in_department_is_409(client, login, db, department, make_patient, advance):
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    r = client.post("/api/admissions", headers=login(Role.STAFF),
                    json={"patient_id": p.id, "department_id": department.id})
    assert r.status_code == 409 and "No available bed" in r.json()["detail"]


def test_failed_admission_rolls_back_everything(client, login, db, department, make_patient, advance):
    """Patient is mid-journey (not admit-able): the bed must stay free and no admission is created."""
    bed = mkbed(db, department)
    p = make_patient()
    advance(p.id, E.QUEUED)  # still waiting: cannot be admitted yet
    r = client.post("/api/admissions", headers=login(Role.STAFF),
                    json={"patient_id": p.id, "bed_id": bed.id})
    assert r.status_code == 409
    db.expire_all()
    assert db.get(Bed, bed.id).status == "AVAILABLE"
    assert db.scalar(select(func.count()).select_from(Admission)) == 0
    assert state(client, login(Role.STAFF), p) == "QUEUED"


def test_patient_with_active_admission_cannot_be_admitted_again(
    client, login, db, department, make_patient, advance
):
    staff = login(Role.STAFF)
    b1, b2 = mkbed(db, department, "B1"), mkbed(db, department, "B2")
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    assert client.post("/api/admissions", headers=staff,
                       json={"patient_id": p.id, "bed_id": b1.id}).status_code == 201
    r = client.post("/api/admissions", headers=staff, json={"patient_id": p.id, "bed_id": b2.id})
    assert r.status_code == 409
    db.expire_all()
    assert db.get(Bed, b2.id).status == "AVAILABLE"


def test_admission_validation(client, login, db, department, make_patient, advance):
    staff = login(Role.STAFF)
    bed = mkbed(db, department, status="MAINTENANCE")
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    url = "/api/admissions"
    assert client.post(url, headers=staff, json={"patient_id": p.id}).status_code == 422
    assert client.post(url, headers=staff, json={"patient_id": 999, "bed_id": bed.id}).status_code == 404
    assert client.post(url, headers=staff, json={"patient_id": p.id, "bed_id": 999}).status_code == 404
    assert client.post(url, headers=staff, json={"patient_id": p.id, "bed_id": bed.id}).status_code == 409
    assert client.post(url, headers=staff,
                       json={"patient_id": p.id, "department_id": 999}).status_code == 400
    past = (utcnow() - timedelta(hours=1)).isoformat()
    ok_bed = mkbed(db, department, "OK-1")
    assert client.post(url, headers=staff, json={"patient_id": p.id, "bed_id": ok_bed.id,
                                                 "expected_discharge": past}).status_code == 422
    other_dept = client.post("/api/departments", headers=login(Role.ADMIN), json={"name": "Neuro"}).json()
    assert client.post(url, headers=staff, json={"patient_id": p.id, "bed_id": ok_bed.id,
                                                 "department_id": other_dept["id"]}).status_code == 400


# ------------------------------------------------------------------ discharge / release


def test_discharge_frees_bed_and_records_flow_event(
    client, login, db, department, make_patient, advance
):
    staff = login(Role.STAFF)
    bed = mkbed(db, department)
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    adm = client.post("/api/admissions", headers=staff,
                      json={"patient_id": p.id, "bed_id": bed.id}).json()

    r = client.post(f"/api/admissions/{adm['id']}/discharge", headers=staff)
    assert r.status_code == 200
    assert r.json()["status"] == "DISCHARGED" and r.json()["actual_discharge"]
    db.expire_all()
    assert db.get(Bed, bed.id).status == "AVAILABLE"
    assert state(client, staff, p) == "DISCHARGED"
    assert client.post(f"/api/admissions/{adm['id']}/discharge", headers=staff).status_code == 409
    assert client.post("/api/admissions/999/discharge", headers=staff).status_code == 404


def test_bed_can_be_reused_after_discharge(client, login, db, department, make_patient, advance):
    staff = login(Role.STAFF)
    bed = mkbed(db, department)
    a, b = make_patient(), make_patient()
    for p in (a, b):
        advance(p.id, E.CONSULTATION_ENDED)
    first = client.post("/api/admissions", headers=staff, json={"patient_id": a.id, "bed_id": bed.id}).json()
    client.post(f"/api/admissions/{first['id']}/discharge", headers=staff)
    assert client.post("/api/admissions", headers=staff,
                       json={"patient_id": b.id, "bed_id": bed.id}).status_code == 201


def test_release_endpoint_and_assign_endpoint(client, login, db, department, make_patient, advance):
    staff = login(Role.STAFF)
    bed = mkbed(db, department)
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    assert client.post(f"/api/beds/{bed.id}/release", headers=staff).status_code == 409  # empty
    assert client.post("/api/beds/999/release", headers=staff).status_code == 404
    assert client.post(f"/api/beds/{bed.id}/assign", headers=staff,
                       json={"patient_id": p.id}).status_code == 201
    r = client.post(f"/api/beds/{bed.id}/release", headers=staff)
    assert r.status_code == 200 and r.json()["status"] == "DISCHARGED"


def test_flow_endpoint_refuses_to_discharge_an_admitted_patient(
    client, login, db, department, make_patient, advance
):
    staff = login(Role.STAFF)
    bed = mkbed(db, department)
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    client.post("/api/admissions", headers=staff, json={"patient_id": p.id, "bed_id": bed.id})
    r = client.post("/api/patient-flow/events", headers=staff,
                    json={"patient_id": p.id, "event_type": "DISCHARGED"})
    assert r.status_code == 409 and "admissions" in r.json()["detail"]
    db.expire_all()
    assert db.get(Bed, bed.id).status == "OCCUPIED"  # bed was not silently orphaned


def test_admission_listing_and_get(client, login, db, department, make_patient, advance):
    staff = login(Role.STAFF)
    bed = mkbed(db, department)
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    adm = client.post("/api/admissions", headers=staff, json={"patient_id": p.id, "bed_id": bed.id}).json()
    assert client.get(f"/api/admissions/{adm['id']}", headers=staff).json()["bed_number"] == "E-1"
    assert client.get("/api/admissions/999", headers=staff).status_code == 404
    page = client.get("/api/admissions", headers=staff, params={"status": "ACTIVE"}).json()
    assert page["total"] == 1
    assert client.get("/api/admissions", headers=staff, params={"status": "DISCHARGED"}).json()["total"] == 0
    by_bed = client.get("/api/admissions", headers=staff, params={"bed_id": bed.id, "status": "ACTIVE"}).json()
    assert [a["id"] for a in by_bed["items"]] == [adm["id"]]
    assert client.get("/api/admissions", headers=staff, params={"bed_id": bed.id + 999}).json()["total"] == 0


def test_admissions_carry_the_patient_name_and_record_number_everywhere(
    client, login, db, department, make_patient, advance
):
    staff = login(Role.STAFF)
    bed = mkbed(db, department)
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    expected = {"patient_name": f"{p.first_name} {p.last_name}", "medical_record_number": p.medical_record_number}

    created = client.post(f"/api/beds/{bed.id}/assign", headers=staff, json={"patient_id": p.id})
    assert created.status_code == 201
    adm = created.json()
    listed = client.get("/api/admissions", headers=staff, params={"status": "ACTIVE", "department_id": department.id})
    responses = {
        "assign": adm,
        "get": client.get(f"/api/admissions/{adm['id']}", headers=staff).json(),
        "list": listed.json()["items"][0],
        "discharge": client.post(f"/api/admissions/{adm['id']}/discharge", headers=staff).json(),
    }
    for name, body in responses.items():
        assert {k: body[k] for k in expected} == expected, name

    other = make_patient()
    advance(other.id, E.CONSULTATION_ENDED)
    client.post(f"/api/beds/{bed.id}/assign", headers=staff, json={"patient_id": other.id})
    freed = client.post(f"/api/beds/{bed.id}/release", headers=staff).json()
    assert freed["patient_name"] == f"{other.first_name} {other.last_name}"
    assert freed["medical_record_number"] == other.medical_record_number


def test_doctor_cannot_admit_or_discharge_but_can_read(client, login, db, department, make_patient, advance):
    bed = mkbed(db, department)
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    doc = login(Role.DOCTOR)
    assert client.post("/api/admissions", headers=doc,
                       json={"patient_id": p.id, "bed_id": bed.id}).status_code == 403
    assert client.post(f"/api/beds/{bed.id}/release", headers=doc).status_code == 403
    assert client.get("/api/admissions", headers=doc).status_code == 200
    assert client.get("/api/beds", headers=doc).status_code == 200
