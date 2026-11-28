from sqlalchemy import select

from app.models import AuditLog
from app.models.enums import Role
from tests.conftest import PATIENT


def _create(client, headers, **overrides):
    r = client.post("/api/patients", headers=headers, json={**PATIENT, **overrides})
    assert r.status_code == 201, r.text
    return r.json()


def test_create_patient_generates_unique_mrn(client, login):
    h = login(Role.STAFF)
    a = _create(client, h)
    b = _create(client, h, first_name="Ravi")
    assert a["medical_record_number"].startswith("MRN-")
    assert a["medical_record_number"] != b["medical_record_number"]
    assert a["is_active"] is True


def test_client_cannot_choose_mrn_or_active_flag(client, login):
    h = login(Role.STAFF)
    p = _create(client, h, medical_record_number="MRN-HACKED", is_active=False)
    assert p["medical_record_number"] != "MRN-HACKED"
    assert p["is_active"] is True


def test_validation_errors_are_422(client, login):
    h = login(Role.STAFF)
    for bad in (
        {"date_of_birth": "2999-01-01"},
        {"blood_group": "Z+"},
        {"email": "not-an-email"},
        {"first_name": ""},
    ):
        r = client.post("/api/patients", headers=h, json={**PATIENT, **bad})
        assert r.status_code == 422, bad


def test_get_missing_patient_is_404(client, login):
    assert client.get("/api/patients/999", headers=login(Role.ADMIN)).status_code == 404


def test_partial_update_only_changes_given_fields(client, login):
    h = login(Role.STAFF)
    p = _create(client, h)
    r = client.put(f"/api/patients/{p['id']}", headers=h, json={"phone": "9111111111"})
    assert r.status_code == 200
    assert r.json()["phone"] == "9111111111"
    assert r.json()["first_name"] == "Asha"


def test_search_by_name_mrn_and_phone(client, login):
    h = login(Role.STAFF)
    a = _create(client, h, first_name="Asha", last_name="Rao", phone="9000000001")
    _create(client, h, first_name="Vikram", last_name="Nair", phone="9222222222")

    def ids(q):
        r = client.get("/api/patients", headers=h, params={"q": q})
        return [p["id"] for p in r.json()["items"]]

    assert ids("asha") == [a["id"]]
    assert ids(a["medical_record_number"][-6:]) == [a["id"]]
    assert ids("9222") != [a["id"]] and len(ids("9222")) == 1
    assert ids("zzz") == []


def test_search_treats_percent_literally(client, login):
    h = login(Role.STAFF)
    _create(client, h)
    r = client.get("/api/patients", headers=h, params={"q": "%"})
    assert r.json()["total"] == 0


def test_pagination(client, login):
    h = login(Role.STAFF)
    for i in range(5):
        _create(client, h, first_name=f"P{i}")
    r = client.get("/api/patients", headers=h, params={"page": 2, "size": 2}).json()
    assert r["total"] == 5 and r["page"] == 2 and r["size"] == 2 and len(r["items"]) == 2
    assert client.get("/api/patients", headers=h, params={"size": 1000}).status_code == 422


def test_soft_delete_hides_but_keeps_record(client, login):
    h = login(Role.STAFF)
    p = _create(client, h)
    assert client.delete(f"/api/patients/{p['id']}", headers=h).status_code == 204

    assert client.get("/api/patients", headers=h).json()["total"] == 0
    shown = client.get("/api/patients", headers=h, params={"include_inactive": True}).json()
    assert shown["total"] == 1
    assert client.get(f"/api/patients/{p['id']}", headers=h).json()["is_active"] is False


def test_audit_log_has_ids_not_patient_data(client, login, db):
    h = login(Role.STAFF)
    p = _create(client, h)
    client.put(f"/api/patients/{p['id']}", headers=h, json={"phone": "9333333333"})
    client.delete(f"/api/patients/{p['id']}", headers=h)

    rows = db.scalars(select(AuditLog).where(AuditLog.entity == "patient")).all()
    assert [r.action for r in rows] == ["CREATE_PATIENT", "UPDATE_PATIENT", "DEACTIVATE_PATIENT"]
    assert all(r.entity_id == str(p["id"]) for r in rows)
    blob = str([r.details for r in rows])
    assert "Asha" not in blob and "9333333333" not in blob
