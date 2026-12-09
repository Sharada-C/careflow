import os
import tempfile

# Must run before any `app` import. DATABASE_URL is *always* overridden here so the
# test suite (which drops and recreates all tables) can never touch a real database.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or (
    f"sqlite:///{tempfile.mkdtemp()}/test.db"
)
# Run PostgreSQL sessions in a non-UTC timezone. PostgreSQL returns aware datetimes in the session
# timezone, so code or tests that treat them as UTC (e.g. `.replace(tzinfo=UTC)` or `.hour`
# without `as_utc`) pass on a UTC database and fail on any other. CI's database is UTC, so without
# this the bug would only show up on a developer's machine. SQLite ignores it.
os.environ["PGTZ"] = "Asia/Kolkata"
os.environ["JWT_SECRET"] = "test-only-secret-" + "x" * 32
os.environ["SEED_DEMO_PASSWORD"] = ""

import itertools  # noqa: E402
from datetime import date, timedelta  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.models  # noqa: E402,F401  (registers all tables)
from app.core.database import Base, SessionLocal, as_utc, engine, utcnow  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Department, Doctor, Patient, User  # noqa: E402
from app.models.enums import FlowEventType as E  # noqa: E402
from app.models.enums import Priority, Role  # noqa: E402
from app.services.patient_flow import latest_event, record_event  # noqa: E402

PASSWORD = "Str0ng-test-pass"


@pytest.fixture(autouse=True)
def _fresh_schema():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture(autouse=True)
def _no_ollama(monkeypatch):
    """Tests never touch the network: the language model is 'down' unless a test fakes it."""
    import httpx

    from app.services import llm

    def down(path, payload, timeout):
        raise httpx.ConnectError("test: Ollama is down")

    monkeypatch.setattr(llm, "_post", down)


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def users(db) -> dict[Role, User]:
    made = {}
    for role in Role:
        u = User(
            name=f"Test {role.value.title()}",
            email=f"{role.value.lower()}@example.com",
            password_hash=hash_password(PASSWORD),
            role=role.value,
        )
        db.add(u)
        made[role] = u
    db.commit()
    return made


@pytest.fixture
def login(client, users):
    """login(Role.ADMIN) -> Authorization headers for that role's test user."""

    def _login(role: Role) -> dict[str, str]:
        r = client.post(
            "/api/auth/login", data={"username": users[role].email, "password": PASSWORD}
        )
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    return _login


@pytest.fixture
def department(db) -> Department:
    d = Department(name="Emergency", capacity=40)
    db.add(d)
    db.commit()
    return d


@pytest.fixture
def make_patient(db):
    counter = itertools.count(1)

    def _make(**overrides) -> Patient:
        n = next(counter)
        patient = Patient(
            medical_record_number=f"MRN-T{n:04d}",
            first_name=f"Pat{n}",
            last_name="Test",
            date_of_birth=date(1990, 1, 1),
            **overrides,
        )
        db.add(patient)
        db.commit()
        return patient

    return _make


@pytest.fixture
def doctor(db, department) -> Doctor:
    """A doctor profile (AVAILABLE) in the `department` fixture."""
    user = User(
        name="Dr Fixture",
        email="fixturedoc@example.com",
        password_hash=hash_password(PASSWORD),
        role=Role.DOCTOR.value,
    )
    db.add(user)
    db.flush()
    doc = Doctor(
        user_id=user.id, department_id=department.id, specialization="EM", license_number="FIX-1"
    )
    db.add(doc)
    db.commit()
    return doc


JOURNEY = [
    E.ARRIVED, E.REGISTERED, E.TRIAGED, E.QUEUED, E.DOCTOR_ASSIGNED,
    E.CONSULTATION_STARTED, E.CONSULTATION_ENDED,
]


@pytest.fixture
def advance(db, department, doctor):
    """advance(patient_id, to=E.X): walk a patient through the standard journey up to `to`,
    5 minutes per step, continuing from wherever the patient currently is."""

    def _advance(patient_id: int, to: E, priority: Priority | None = None, step: int = 5) -> None:
        last = latest_event(db, patient_id)
        if last is None or last.event_type == E.DISCHARGED.value:
            first = 0
            ts = as_utc(last.timestamp) + timedelta(minutes=step) if last else utcnow() - timedelta(hours=2)
        else:
            first = JOURNEY.index(E(last.event_type)) + 1
            ts = as_utc(last.timestamp) + timedelta(minutes=step)
        for event_type in JOURNEY[first : JOURNEY.index(to) + 1]:
            extra = {}
            if event_type == E.QUEUED:
                extra = {"department_id": department.id, "priority": priority}
            elif event_type == E.DOCTOR_ASSIGNED:
                extra = {"doctor_id": doctor.id}
            record_event(db, patient_id, event_type, timestamp=ts, **extra)
            ts += timedelta(minutes=step)
        db.commit()

    return _advance


PATIENT = {
    "first_name": "Asha",
    "last_name": "Rao",
    "date_of_birth": "1990-05-17",
    "gender": "female",
    "phone": "9000000001",
    "blood_group": "O+",
}
