"""Role-based access matrix: every protected endpoint x every role (and no token)."""

import pytest

from app.models.enums import Role
from tests.conftest import PATIENT

DOCTOR_BODY = {
    "name": "Dr New",
    "email": "newdoc@example.com",
    "password": "Another-strong-pass1",
    "department_id": 1,
    "specialization": "Cardiology",
    "license_number": "LIC-12345",
}

# (method, path, json body, {role: expected status})
MATRIX = [
    ("POST", "/api/departments", {"name": "Cardiology"},
     {Role.ADMIN: 201, Role.DOCTOR: 403, Role.STAFF: 403}),
    ("GET", "/api/departments", None,
     {Role.ADMIN: 200, Role.DOCTOR: 200, Role.STAFF: 200}),
    ("POST", "/api/doctors", DOCTOR_BODY,
     {Role.ADMIN: 201, Role.DOCTOR: 403, Role.STAFF: 403}),
    ("GET", "/api/doctors", None,
     {Role.ADMIN: 200, Role.DOCTOR: 200, Role.STAFF: 200}),
    ("PUT", "/api/doctors/1", {"specialization": "Updated"},
     {Role.ADMIN: 200, Role.DOCTOR: 403, Role.STAFF: 403}),
    ("POST", "/api/patients", PATIENT,
     {Role.ADMIN: 201, Role.DOCTOR: 403, Role.STAFF: 201}),
    ("GET", "/api/patients", None,
     {Role.ADMIN: 200, Role.DOCTOR: 200, Role.STAFF: 200}),
    ("PUT", "/api/patients/1", {"last_name": "Changed"},
     {Role.ADMIN: 200, Role.DOCTOR: 403, Role.STAFF: 200}),
    ("DELETE", "/api/patients/1", None,
     {Role.ADMIN: 204, Role.DOCTOR: 403, Role.STAFF: 204}),
]


@pytest.fixture
def seeded(client, login, department):
    """A department (id 1), a doctor profile (id 1) and a patient (id 1) already exist."""
    admin = login(Role.ADMIN)
    assert client.post(
        "/api/doctors", headers=admin, json={**DOCTOR_BODY, "email": "first@example.com",
                                               "license_number": "LIC-00001"}
    ).status_code == 201
    assert client.post("/api/patients", headers=admin, json=PATIENT).status_code == 201


def _ids(matrix):
    return [f"{m} {p} as {r.value}" for m, p, _, exp in matrix for r in exp]


CASES = [(m, p, b, r, s) for m, p, b, exp in MATRIX for r, s in exp.items()]


@pytest.mark.parametrize("method,path,body,role,expected", CASES, ids=_ids(MATRIX))
def test_role_matrix(client, login, seeded, method, path, body, role, expected):
    r = client.request(method, path, json=body, headers=login(role))
    assert r.status_code == expected, r.text


@pytest.mark.parametrize("method,path,body", [(m, p, b) for m, p, b, _ in MATRIX])
def test_no_token_is_401(client, seeded, method, path, body):
    assert client.request(method, path, json=body).status_code == 401
