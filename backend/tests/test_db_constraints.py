"""The database itself must reject invalid states, not just the API layer."""

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.database import utcnow
from app.models import Admission, Appointment, Bed, Department, Patient


@pytest.fixture
def base(db):
    dept = Department(name="Cardiology")
    p1 = Patient(medical_record_number="MRN-A", first_name="A", last_name="One",
                 date_of_birth=utcnow().date())
    p2 = Patient(medical_record_number="MRN-B", first_name="B", last_name="Two",
                 date_of_birth=utcnow().date())
    db.add_all([dept, p1, p2])
    db.flush()
    bed = Bed(bed_number="C-101", department_id=dept.id)
    db.add(bed)
    db.commit()
    return dept, p1, p2, bed


def _admission(dept, patient, bed, status="ACTIVE"):
    return Admission(
        patient_id=patient.id, department_id=dept.id, bed_id=bed.id,
        admission_time=utcnow(), status=status,
    )


def test_bed_cannot_have_two_active_admissions(db, base):
    dept, p1, p2, bed = base
    db.add(_admission(dept, p1, bed))
    db.commit()
    db.add(_admission(dept, p2, bed))
    with pytest.raises(IntegrityError):
        db.commit()


def test_patient_cannot_have_two_active_admissions(db, base):
    dept, p1, _, bed = base
    other_bed = Bed(bed_number="C-102", department_id=dept.id)
    db.add_all([other_bed, _admission(dept, p1, bed)])
    db.commit()
    db.add(_admission(dept, p1, other_bed))
    with pytest.raises(IntegrityError):
        db.commit()


def test_bed_can_be_reused_after_discharge(db, base):
    dept, p1, p2, bed = base
    db.add(_admission(dept, p1, bed, status="DISCHARGED"))
    db.add(_admission(dept, p2, bed, status="ACTIVE"))
    db.commit()  # must not raise


@pytest.mark.parametrize(
    "make",
    [
        lambda d: Bed(bed_number="X-1", department_id=d.id, status="BROKEN"),
        lambda d: Bed(bed_number="X-2", department_id=d.id, bed_type="HAMMOCK"),
    ],
    ids=["invalid bed status", "invalid bed type"],
)
def test_invalid_bed_values_rejected(db, base, make):
    db.add(make(base[0]))
    with pytest.raises(IntegrityError):
        db.commit()


def test_invalid_appointment_status_and_priority_rejected(db, base):
    dept, p1, _, _ = base
    for bad in ({"status": "TELEPORTED"}, {"priority": "URGENT-ISH"}):
        db.add(Appointment(patient_id=p1.id, department_id=dept.id,
                           appointment_date=utcnow().date(), **bad))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_duplicate_mrn_rejected(db, base):
    db.add(Patient(medical_record_number="MRN-A", first_name="Dup", last_name="Licate",
                   date_of_birth=utcnow().date()))
    with pytest.raises(IntegrityError):
        db.commit()
