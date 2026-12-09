"""Invariants of the synthetic data generator, on a deliberately tiny configuration."""

from collections import Counter, defaultdict
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from app.core.database import as_utc
from app.models import (
    Admission,
    Bed,
    Department,
    Doctor,
    HospitalMetric,
    Patient,
    PatientFlowEvent,
    QueueEntry,
)
from app.seed import seed
from app.services.patient_flow import TRANSITIONS
from app.synthetic.generate import generate

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def populated(db):
    seed(db)
    stats = generate(db, patients=500, days=14, seed=7, now=NOW)
    return db, stats


def test_generates_requested_shape(populated):
    db, stats = populated
    assert 300 <= db.scalar(select(func.count()).select_from(Patient)) <= 1000
    assert db.scalar(select(func.count()).select_from(PatientFlowEvent)) > 1000
    assert db.scalar(select(func.count()).select_from(HospitalMetric)) > 0
    assert stats["counts"]["patients"] > 0


def test_only_synthetic_identifiers(populated):
    db, _ = populated
    mrns = db.scalars(select(Patient.medical_record_number).where(
        Patient.medical_record_number.like("MRN-S%"))).all()
    assert len(mrns) == db.scalar(select(func.count()).select_from(Patient))
    assert not db.scalars(select(Patient).where(~Patient.email.like("%@example.org"))).first()
    assert not db.scalars(select(Patient).where(~Patient.phone.like("+00-%"))).first()
    docs = db.scalars(select(Doctor)).all()
    assert docs


def test_every_patient_timeline_is_a_valid_path(populated):
    db, _ = populated
    events = defaultdict(list)
    for e in db.scalars(select(PatientFlowEvent).order_by(PatientFlowEvent.patient_id,
                                                         PatientFlowEvent.timestamp,
                                                         PatientFlowEvent.id)):
        events[e.patient_id].append(e.event_type)
    assert events
    for pid, seq in events.items():
        assert seq[0] == "ARRIVED", pid
        allowed = {k.value if k else None: {x.value for x in v} for k, v in TRANSITIONS.items()}
        for prev, nxt in zip(seq, seq[1:], strict=False):
            assert nxt in allowed[prev], (pid, prev, nxt)


def test_no_overlapping_or_double_booked_admissions(populated):
    db, _ = populated
    active = db.execute(select(Admission.bed_id, func.count()).where(Admission.status == "ACTIVE")
                        .group_by(Admission.bed_id)).all()
    assert all(c == 1 for _, c in active)
    per_patient = db.execute(select(Admission.patient_id, func.count()).where(
        Admission.status == "ACTIVE").group_by(Admission.patient_id)).all()
    assert all(c == 1 for _, c in per_patient)
    occupied = db.scalar(select(func.count()).select_from(Bed).where(Bed.status == "OCCUPIED"))
    assert occupied == db.scalar(select(func.count()).select_from(Admission).where(
        Admission.status == "ACTIVE"))
    rows = db.scalars(select(Admission).where(Admission.actual_discharge.is_not(None))).all()
    assert all(r.actual_discharge >= r.admission_time for r in rows)


def test_queue_entries_consistent(populated):
    db, _ = populated
    waiting = db.scalars(select(QueueEntry).where(QueueEntry.status == "WAITING")).all()
    for q in waiting:
        last = db.scalars(select(PatientFlowEvent).where(PatientFlowEvent.patient_id == q.patient_id)
                          .order_by(PatientFlowEvent.timestamp.desc(), PatientFlowEvent.id.desc())).first()
        assert last.event_type == "QUEUED"


def test_deterministic_for_same_seed(db):
    seed(db)
    a = generate(db, patients=200, days=7, seed=3, now=NOW, reset=True)
    first = Counter(db.scalars(select(PatientFlowEvent.event_type)).all())
    b = generate(db, patients=200, days=7, seed=3, now=NOW, reset=True)
    second = Counter(db.scalars(select(PatientFlowEvent.event_type)).all())
    assert a == b and first == second


def test_realistic_patterns(populated):
    db, _ = populated
    ed = db.scalar(select(Department.id).where(Department.name == "Emergency"))
    cardio = db.scalar(select(Department.id).where(Department.name == "Cardiology"))
    hours = Counter()
    for ts in db.scalars(select(PatientFlowEvent.timestamp).where(
            PatientFlowEvent.event_type == "QUEUED", PatientFlowEvent.department_id == ed)):
        hours[as_utc(ts).hour] += 1       # the generator's hourly curves are in UTC
    evening = sum(hours[h] for h in (17, 18, 19, 20))
    night = sum(hours[h] for h in (2, 3, 4, 5))
    assert evening > 2 * night
    assert cardio is not None
