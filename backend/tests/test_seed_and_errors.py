from datetime import UTC, datetime, timedelta

import jwt
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.main import app
from app.models import Department, Doctor, User
from app.models.enums import Role
from app.seed import DEPARTMENTS, seed

DOCTOR = {
    "name": "Dr. Lookup",
    "email": "lookup@example.com",
    "password": "Another-strong-pass1",
    "specialization": "Neurology",
    "license_number": "LIC-424",
}


def test_seed_creates_data_and_is_idempotent(db, client):
    created = seed(db)
    assert set(created) == {"admin@example.com", "doctor@example.com", "staff@example.com"}
    assert db.scalar(select(func.count()).select_from(Department)) == len(DEPARTMENTS)
    assert db.scalar(select(func.count()).select_from(Doctor)) == 1

    assert seed(db) == {}  # second run creates nothing
    assert db.scalar(select(func.count()).select_from(User)) == 3

    r = client.post(
        "/api/auth/login",
        data={"username": "admin@example.com", "password": created["admin@example.com"]},
    )
    assert r.status_code == 200


def test_get_doctor_and_move_to_another_department(client, login, department):
    h = login(Role.ADMIN)
    other = client.post("/api/departments", headers=h, json={"name": "Radiology"}).json()
    d = client.post("/api/doctors", headers=h, json={**DOCTOR, "department_id": department.id}).json()

    assert client.get(f"/api/doctors/{d['id']}", headers=h).json()["email"] == DOCTOR["email"]
    assert client.get("/api/doctors/999", headers=h).status_code == 404

    moved = client.put(f"/api/doctors/{d['id']}", headers=h, json={"department_id": other["id"]})
    assert moved.json()["department_id"] == other["id"]
    assert client.put(f"/api/doctors/{d['id']}", headers=h, json={"department_id": 999}).status_code == 400
    null = client.put(f"/api/doctors/{d['id']}", headers=h, json={"department_id": None})
    assert null.status_code == 422


def test_token_with_non_numeric_subject_rejected(client):
    token = jwt.encode(
        {"sub": "abc", "jti": "x1", "exp": datetime.now(UTC) + timedelta(minutes=5)},
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


# Throwaway routes used only to exercise the global error handlers.
@app.get("/__test/boom")
def _boom():
    raise RuntimeError("secret internal detail")


@app.get("/__test/integrity")
def _integrity():
    raise IntegrityError("INSERT ...", {}, Exception("secret constraint name"))


def test_unhandled_error_returns_generic_500():
    r = TestClient(app, raise_server_exceptions=False).get("/__test/boom")
    assert r.status_code == 500
    assert r.json() == {"detail": "Internal server error"}
    assert "secret" not in r.text


def test_integrity_error_returns_409_without_internals():
    r = TestClient(app, raise_server_exceptions=False).get("/__test/integrity")
    assert r.status_code == 409
    assert "secret" not in r.text
