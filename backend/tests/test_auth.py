from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy import select

from app.core.config import settings
from app.models import AuditLog
from app.models.enums import Role
from tests.conftest import PASSWORD


def _login(client, email, password):
    return client.post("/api/auth/login", data={"username": email, "password": password})


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_login_success_returns_bearer_token(client, users):
    r = _login(client, "admin@example.com", PASSWORD)
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer" and body["access_token"]


def test_password_is_hashed_not_plaintext(users):
    assert users[Role.ADMIN].password_hash != PASSWORD
    assert users[Role.ADMIN].password_hash.startswith("$argon2")


def test_wrong_password_and_unknown_email_give_same_error(client, users):
    wrong = _login(client, "admin@example.com", "nope-nope-nope")
    unknown = _login(client, "ghost@example.com", PASSWORD)
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_inactive_user_cannot_login(client, users, db):
    users[Role.STAFF].is_active = False
    db.add(users[Role.STAFF])
    db.commit()
    assert _login(client, "staff@example.com", PASSWORD).status_code == 401


def test_login_email_is_case_insensitive_on_input(client, users):
    assert _login(client, "  ADMIN@Example.com ", PASSWORD).status_code == 200


def test_me_requires_token(client):
    assert client.get("/api/auth/me").status_code == 401


def test_me_returns_current_user_without_password_hash(client, login):
    r = client.get("/api/auth/me", headers=login(Role.DOCTOR))
    assert r.status_code == 200
    assert r.json()["role"] == "DOCTOR"
    assert "password" not in r.text


def test_garbage_token_rejected(client):
    r = client.get("/api/auth/me", headers={"Authorization": "Bearer not.a.jwt"})
    assert r.status_code == 401


def test_expired_token_rejected(client, users):
    token = jwt.encode(
        {
            "sub": str(users[Role.ADMIN].id),
            "role": "ADMIN",
            "jti": "expired-1",
            "exp": datetime.now(UTC) - timedelta(minutes=1),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_token_signed_with_wrong_secret_rejected(client, users):
    token = jwt.encode(
        {
            "sub": str(users[Role.ADMIN].id),
            "jti": "forged-1",
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        },
        "some-other-secret-some-other-secret",
        algorithm="HS256",
    )
    r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_logout_revokes_token(client, login):
    headers = login(Role.ADMIN)
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    assert client.post("/api/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_deactivated_user_loses_access_with_existing_token(client, login, users, db):
    headers = login(Role.STAFF)
    users[Role.STAFF].is_active = False
    db.add(users[Role.STAFF])
    db.commit()
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_login_and_logout_are_audited(client, login, db):
    headers = login(Role.ADMIN)
    client.post("/api/auth/logout", headers=headers)
    actions = [a.action for a in db.scalars(select(AuditLog).order_by(AuditLog.id))]
    assert actions == ["LOGIN", "LOGOUT"]
