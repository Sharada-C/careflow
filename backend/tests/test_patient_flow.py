from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.database import as_utc, utcnow
from app.models import QueueEntry
from app.models.enums import FlowEventType as E
from app.models.enums import Role
from app.services.patient_flow import TRANSITIONS, split_visits, visit_metrics


def t(hour, minute):
    return datetime(2026, 11, 15, hour, minute, tzinfo=UTC)


# ------------------------------------------------------------------ pure: state machine


def test_every_event_type_is_reachable():
    targets = set().union(*TRANSITIONS.values())
    assert targets == set(E)


def test_a_visit_can_only_restart_after_discharge():
    assert TRANSITIONS[E.DISCHARGED] == {E.ARRIVED}
    assert TRANSITIONS[None] == {E.ARRIVED}
    for state, nxt in TRANSITIONS.items():
        if state is not E.DISCHARGED and state is not None:
            assert E.ARRIVED not in nxt, state


# ------------------------------------------------------------------ pure: metrics


def test_metrics_match_the_spec_example():
    stamps = {
        E.ARRIVED: t(9, 12), E.REGISTERED: t(9, 18), E.TRIAGED: t(9, 25), E.QUEUED: t(9, 26),
        E.CONSULTATION_STARTED: t(10, 3), E.TREATMENT_STARTED: t(10, 20), E.DISCHARGED: t(11, 2),
    }
    m = visit_metrics(stamps)
    assert m["registration_wait_min"] == 6
    assert m["triage_wait_min"] == 7
    assert m["doctor_wait_min"] == 37
    assert m["treatment_min"] == 42
    assert m["total_journey_min"] == 110
    assert m["consultation_min"] is None  # no CONSULTATION_ENDED in this example
    assert m["completed"] is True


def test_ongoing_visit_has_no_total():
    m = visit_metrics({E.ARRIVED: t(9, 0), E.REGISTERED: t(9, 5)})
    assert m["registration_wait_min"] == 5
    assert m["total_journey_min"] is None and m["completed"] is False


def test_admitted_visit_ends_at_admission_not_later_discharge():
    stamps = {E.ARRIVED: t(9, 0), E.ADMITTED: t(10, 0), E.DISCHARGED: t(23, 0)}
    assert visit_metrics(stamps)["total_journey_min"] == 60


def test_split_visits_starts_a_new_visit_at_each_arrival():
    events = [
        (E.ARRIVED, t(9, 0)), (E.REGISTERED, t(9, 5)), (E.DISCHARGED, t(10, 0)),
        (E.ARRIVED, t(12, 0)), (E.REGISTERED, t(12, 3)),
    ]
    first, second = split_visits(events)
    assert first[E.DISCHARGED] == t(10, 0) and E.DISCHARGED not in second
    assert second[E.ARRIVED] == t(12, 0)


# ------------------------------------------------------------------ API


def post_event(client, headers, patient_id, event_type, **extra):
    return client.post(
        "/api/patient-flow/events",
        headers=headers,
        json={"patient_id": patient_id, "event_type": event_type, **extra},
    )


def test_full_journey_through_the_api_with_metrics(client, login, make_patient, department, doctor):
    h = login(Role.STAFF)
    p = make_patient()
    t0 = utcnow() - timedelta(hours=3)

    def at(minutes):
        return (t0 + timedelta(minutes=minutes)).isoformat()

    steps = [
        (0, "ARRIVED", {}),
        (6, "REGISTERED", {}),
        (13, "TRIAGED", {}),
        (14, "QUEUED", {"department_id": department.id, "priority": "HIGH"}),
        (20, "DOCTOR_ASSIGNED", {"doctor_id": doctor.id}),
        (51, "CONSULTATION_STARTED", {}),
        (60, "CONSULTATION_ENDED", {}),
        (68, "TREATMENT_STARTED", {}),
        (110, "DISCHARGED", {}),
    ]
    for minutes, event_type, extra in steps:
        r = post_event(client, h, p.id, event_type, timestamp=at(minutes), **extra)
        assert r.status_code == 201, (event_type, r.text)

    summary = client.get(f"/api/patient-flow/{p.id}", headers=h).json()
    assert summary["current_state"] == "DISCHARGED"
    assert summary["allowed_next"] == ["ARRIVED"]
    (visit,) = summary["visits"]
    assert visit["metrics"] == {
        "registration_wait_min": 6.0,
        "triage_wait_min": 7.0,
        "doctor_wait_min": 37.0,
        "consultation_min": 9.0,
        "treatment_min": 42.0,
        "total_journey_min": 110.0,
        "completed": True,
    }


def test_invalid_transition_is_409_and_changes_nothing(client, login, make_patient):
    h = login(Role.STAFF)
    p = make_patient()
    assert post_event(client, h, p.id, "ARRIVED").status_code == 201
    r = post_event(client, h, p.id, "TRIAGED")  # skipped REGISTERED
    assert r.status_code == 409
    assert "Invalid transition ARRIVED -> TRIAGED" in r.json()["detail"]
    assert len(client.get(f"/api/patient-flow/{p.id}/timeline", headers=h).json()) == 1


def test_cannot_arrive_twice_in_one_visit(client, login, make_patient):
    h = login(Role.STAFF)
    p = make_patient()
    post_event(client, h, p.id, "ARRIVED")
    assert post_event(client, h, p.id, "ARRIVED").status_code == 409


def test_new_visit_after_discharge(client, login, make_patient, advance):
    h = login(Role.STAFF)
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    assert post_event(client, h, p.id, "DISCHARGED").status_code == 201
    assert post_event(client, h, p.id, "ARRIVED").status_code == 201
    summary = client.get(f"/api/patient-flow/{p.id}", headers=h).json()
    assert len(summary["visits"]) == 2
    assert summary["visits"][0]["metrics"]["completed"] is True
    assert summary["visits"][1]["metrics"]["completed"] is False


def test_timestamp_must_not_go_backwards(client, login, make_patient):
    h = login(Role.STAFF)
    p = make_patient()
    now = utcnow()
    post_event(client, h, p.id, "ARRIVED", timestamp=now.isoformat())
    r = post_event(
        client, h, p.id, "REGISTERED", timestamp=(now - timedelta(minutes=5)).isoformat()
    )
    assert r.status_code == 409


def test_future_timestamp_rejected(client, login, make_patient):
    h = login(Role.STAFF)
    p = make_patient()
    future = (utcnow() + timedelta(hours=1)).isoformat()
    assert post_event(client, h, p.id, "ARRIVED", timestamp=future).status_code == 422


def test_unknown_patient_is_404(client, login):
    h = login(Role.STAFF)
    assert post_event(client, h, 9999, "ARRIVED").status_code == 404
    assert client.get("/api/patient-flow/9999", headers=h).status_code == 404
    assert client.get("/api/patient-flow/9999/timeline", headers=h).status_code == 404


def test_deactivated_patient_cannot_get_events(client, login, make_patient, db):
    p = make_patient()
    p.is_active = False
    db.commit()
    assert post_event(client, login(Role.STAFF), p.id, "ARRIVED").status_code == 409


def test_admitted_cannot_be_posted_directly(client, login, make_patient, advance):
    h = login(Role.STAFF)
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    r = post_event(client, h, p.id, "ADMITTED")
    assert r.status_code == 409 and "/api/admissions" in r.json()["detail"]


def test_priority_only_allowed_for_queued(client, login, make_patient):
    h = login(Role.STAFF)
    p = make_patient()
    assert post_event(client, h, p.id, "ARRIVED", priority="HIGH").status_code == 422


def test_queued_needs_a_department_and_assignment_needs_a_doctor(
    client, login, make_patient, advance
):
    h = login(Role.STAFF)
    p = make_patient()
    advance(p.id, E.TRIAGED)
    assert post_event(client, h, p.id, "QUEUED").status_code == 422
    advance(p.id, E.QUEUED)
    assert post_event(client, h, p.id, "DOCTOR_ASSIGNED").status_code == 422


def test_doctor_role_can_record_clinical_events_only(client, login, make_patient, advance):
    p = make_patient()
    advance(p.id, E.DOCTOR_ASSIGNED)
    doc = login(Role.DOCTOR)
    assert post_event(client, doc, p.id, "REGISTERED").status_code == 403
    assert post_event(client, doc, p.id, "DISCHARGED").status_code == 403
    assert post_event(client, doc, p.id, "CONSULTATION_STARTED").status_code == 201


def test_timeline_is_ordered_and_names_the_department(client, login, make_patient, advance, department):
    h = login(Role.ADMIN)
    p = make_patient()
    advance(p.id, E.CONSULTATION_ENDED)
    rows = client.get(f"/api/patient-flow/{p.id}/timeline", headers=h).json()
    assert [r["event_type"] for r in rows][:4] == ["ARRIVED", "REGISTERED", "TRIAGED", "QUEUED"]
    assert rows[3]["department_name"] == department.name
    assert rows[0]["department_name"] is None
    stamps = [r["timestamp"] for r in rows]
    assert stamps == sorted(stamps)


def test_queued_event_creates_a_queue_entry_with_the_visit_arrival_time(
    client, login, make_patient, advance, db
):
    p = make_patient()
    advance(p.id, E.QUEUED, priority=None)
    entry = db.scalar(select(QueueEntry).where(QueueEntry.patient_id == p.id))
    assert entry.status == "WAITING" and entry.priority == "NORMAL"
    arrived = client.get(f"/api/patient-flow/{p.id}", headers=login(Role.ADMIN)).json()["visits"][0]
    # PostgreSQL returns aware datetimes in the session timezone, so convert; .replace(tzinfo=UTC)
    # would relabel local wall-clock time as UTC.
    assert as_utc(entry.arrival_time).isoformat()[:19] == arrived["arrived_at"][:19]


@pytest.mark.parametrize("path", ["/api/patient-flow/1", "/api/patient-flow/1/timeline"])
def test_reads_require_authentication(client, path):
    assert client.get(path).status_code == 401
