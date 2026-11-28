"""Race-condition tests for bed assignment. These need real PostgreSQL row locks, so they are
skipped on the SQLite fallback and run in CI / whenever TEST_DATABASE_URL points at Postgres."""

import threading
from collections import Counter

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.database import SessionLocal, engine
from app.main import app
from app.models import Admission, Bed, PatientFlowEvent
from app.models.enums import FlowEventType as E
from app.models.enums import Role

pytestmark = pytest.mark.skipif(
    engine.dialect.name != "postgresql", reason="row-level locking requires PostgreSQL"
)

N = 20


def _fire(n, make_request):
    """Run `n` requests at the same instant (barrier-released threads); return status codes."""
    barrier = threading.Barrier(n)
    results: list[int | str] = [None] * n

    def worker(i):
        try:
            with TestClient(app) as c:
                barrier.wait(timeout=30)
                results[i] = make_request(c, i).status_code
        except Exception as exc:  # pragma: no cover - surfaced by the assertion below
            results[i] = f"error: {exc!r}"

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=60)
    return results


@pytest.fixture
def ready_patients(make_patient, advance):
    patients = [make_patient() for _ in range(N)]
    for p in patients:
        advance(p.id, E.CONSULTATION_ENDED)
    return patients


def test_20_concurrent_requests_for_one_bed_exactly_one_wins(
    login, db, department, ready_patients
):
    bed = Bed(bed_number="RACE-1", department_id=department.id)
    db.add(bed)
    db.commit()
    headers = login(Role.STAFF)

    codes = _fire(
        N,
        lambda c, i: c.post(
            "/api/admissions", headers=headers,
            json={"patient_id": ready_patients[i].id, "bed_id": bed.id},
        ),
    )

    counts = Counter(codes)
    assert counts[201] == 1, counts
    assert counts[409] == N - 1, counts

    with SessionLocal() as s:
        assert s.scalar(select(func.count()).select_from(Admission)
                        .where(Admission.bed_id == bed.id, Admission.status == "ACTIVE")) == 1
        assert s.get(Bed, bed.id).status == "OCCUPIED"
        # Losers must not have leaked an ADMITTED flow event (their transactions rolled back).
        assert s.scalar(select(func.count()).select_from(PatientFlowEvent)
                        .where(PatientFlowEvent.event_type == E.ADMITTED.value)) == 1


def test_auto_assignment_gives_every_request_a_different_bed(
    login, db, department, ready_patients
):
    """5 free beds, 20 department-level requests: exactly 5 succeed, each on its own bed."""
    beds = [Bed(bed_number=f"POOL-{i}", department_id=department.id) for i in range(5)]
    db.add_all(beds)
    db.commit()
    headers = login(Role.STAFF)

    codes = _fire(
        N,
        lambda c, i: c.post(
            "/api/admissions", headers=headers,
            json={"patient_id": ready_patients[i].id, "department_id": department.id},
        ),
    )
    counts = Counter(codes)
    assert counts[201] == 5 and counts[409] == N - 5, counts

    with SessionLocal() as s:
        used = list(s.scalars(select(Admission.bed_id).where(Admission.status == "ACTIVE")))
        assert len(used) == len(set(used)) == 5
        assert s.scalar(select(func.count()).select_from(Bed).where(Bed.status == "OCCUPIED")) == 5


def test_same_patient_admitted_concurrently_only_once(login, db, department, make_patient, advance):
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    beds = [Bed(bed_number=f"DUP-{i}", department_id=department.id) for i in range(10)]
    db.add_all(beds)
    db.commit()
    headers = login(Role.STAFF)

    codes = _fire(
        10,
        lambda c, i: c.post("/api/admissions", headers=headers,
                            json={"patient_id": p.id, "bed_id": beds[i].id}),
    )
    counts = Counter(codes)
    assert counts[201] == 1 and counts[409] == 9, counts
    with SessionLocal() as s:
        assert s.scalar(select(func.count()).select_from(Bed).where(Bed.status == "OCCUPIED")) == 1


def test_double_discharge_race_releases_once(login, db, department, make_patient, advance):
    bed = Bed(bed_number="DD-1", department_id=department.id)
    db.add(bed)
    db.commit()
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    headers = login(Role.STAFF)
    with TestClient(app) as c:
        adm = c.post("/api/admissions", headers=headers,
                     json={"patient_id": p.id, "bed_id": bed.id}).json()

    codes = _fire(10, lambda c, i: c.post(f"/api/admissions/{adm['id']}/discharge", headers=headers))
    counts = Counter(codes)
    assert counts[200] == 1 and counts[409] == 9, counts
    with SessionLocal() as s:
        assert s.get(Bed, bed.id).status == "AVAILABLE"
        assert s.scalar(select(func.count()).select_from(PatientFlowEvent)
                        .where(PatientFlowEvent.event_type == E.DISCHARGED.value)) == 1
