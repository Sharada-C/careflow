from app.models.enums import Role

DOCTOR = {
    "name": "Dr. Meera Iyer",
    "email": "meera@example.com",
    "password": "Another-strong-pass1",
    "specialization": "Cardiology",
    "license_number": "LIC-777",
}


def test_department_create_list_get(client, login):
    h = login(Role.ADMIN)
    r = client.post("/api/departments", headers=h, json={"name": "Cardiology", "capacity": 25})
    assert r.status_code == 201
    dept_id = r.json()["id"]
    assert [d["name"] for d in client.get("/api/departments", headers=h).json()] == ["Cardiology"]
    assert client.get(f"/api/departments/{dept_id}", headers=h).json()["capacity"] == 25
    assert client.get("/api/departments/999", headers=h).status_code == 404


def test_duplicate_department_is_409(client, login):
    h = login(Role.ADMIN)
    client.post("/api/departments", headers=h, json={"name": "Neurology"})
    r = client.post("/api/departments", headers=h, json={"name": "Neurology"})
    assert r.status_code == 409


def test_negative_capacity_rejected(client, login):
    r = client.post(
        "/api/departments", headers=login(Role.ADMIN), json={"name": "X-Ray", "capacity": -1}
    )
    assert r.status_code == 422


def test_create_doctor_also_creates_working_login(client, login, department):
    h = login(Role.ADMIN)
    r = client.post("/api/doctors", headers=h, json={**DOCTOR, "department_id": department.id})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["availability_status"] == "AVAILABLE"
    assert "password" not in r.text

    token = client.post(
        "/api/auth/login", data={"username": DOCTOR["email"], "password": DOCTOR["password"]}
    )
    assert token.status_code == 200
    me = client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {token.json()['access_token']}"}
    )
    assert me.json()["role"] == "DOCTOR"


def test_doctor_duplicate_email_and_license_are_409(client, login, department):
    h = login(Role.ADMIN)
    payload = {**DOCTOR, "department_id": department.id}
    assert client.post("/api/doctors", headers=h, json=payload).status_code == 201
    same_email = {**payload, "license_number": "LIC-888"}
    assert client.post("/api/doctors", headers=h, json=same_email).status_code == 409
    same_license = {**payload, "email": "other@example.com"}
    assert client.post("/api/doctors", headers=h, json=same_license).status_code == 409


def test_doctor_with_unknown_department_is_400(client, login):
    r = client.post(
        "/api/doctors", headers=login(Role.ADMIN), json={**DOCTOR, "department_id": 999}
    )
    assert r.status_code == 400


def test_weak_doctor_password_rejected(client, login, department):
    r = client.post(
        "/api/doctors",
        headers=login(Role.ADMIN),
        json={**DOCTOR, "password": "short", "department_id": department.id},
    )
    assert r.status_code == 422


def test_update_availability_and_reject_invalid_state(client, login, department):
    h = login(Role.ADMIN)
    d = client.post("/api/doctors", headers=h, json={**DOCTOR, "department_id": department.id}).json()
    ok = client.put(f"/api/doctors/{d['id']}", headers=h, json={"availability_status": "ON_LEAVE"})
    assert ok.status_code == 200 and ok.json()["availability_status"] == "ON_LEAVE"
    bad = client.put(f"/api/doctors/{d['id']}", headers=h, json={"availability_status": "SLEEPING"})
    assert bad.status_code == 422
    assert client.put("/api/doctors/999", headers=h, json={"specialization": "Nope"}).status_code == 404


def test_list_doctors_filters_by_department(client, login, department):
    h = login(Role.ADMIN)
    other = client.post("/api/departments", headers=h, json={"name": "Neurology"}).json()
    client.post("/api/doctors", headers=h, json={**DOCTOR, "department_id": department.id})
    client.post(
        "/api/doctors",
        headers=h,
        json={**DOCTOR, "email": "b@example.com", "license_number": "LIC-999",
              "department_id": other["id"]},
    )
    everyone = client.get("/api/doctors", headers=h).json()
    assert everyone["total"] == 2
    only = client.get("/api/doctors", headers=h, params={"department_id": other["id"]}).json()
    assert only["total"] == 1 and only["items"][0]["department_id"] == other["id"]
