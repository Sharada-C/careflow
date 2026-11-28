"""Pure unit tests for queue ordering and wait estimation (no database)."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.services.queue_service import estimate_wait_minutes, order_queue


def entry(id_, priority, minute):
    return SimpleNamespace(
        id=id_, priority=priority, arrival_time=datetime(2026, 1, 1, 9, minute, tzinfo=UTC)
    )


def ids(entries):
    return [e.id for e in order_queue(entries)]


def test_priority_beats_arrival_time():
    entries = [
        entry(1, "LOW", 0),
        entry(2, "NORMAL", 1),
        entry(3, "HIGH", 2),
        entry(4, "EMERGENCY", 3),
    ]
    assert ids(entries) == [4, 3, 2, 1]


def test_same_priority_is_first_come_first_served():
    entries = [entry(1, "NORMAL", 30), entry(2, "NORMAL", 10), entry(3, "NORMAL", 20)]
    assert ids(entries) == [2, 3, 1]


def test_exact_ties_are_broken_by_id():
    assert ids([entry(7, "HIGH", 5), entry(3, "HIGH", 5)]) == [3, 7]


def test_naive_and_aware_datetimes_sort_together():
    naive = SimpleNamespace(id=1, priority="NORMAL", arrival_time=datetime(2026, 1, 1, 9, 5))
    aware = SimpleNamespace(id=2, priority="NORMAL", arrival_time=datetime(2026, 1, 1, 9, 1, tzinfo=UTC))
    assert ids([naive, aware]) == [2, 1]


def test_empty_queue():
    assert order_queue([]) == []


def test_does_not_mutate_input():
    entries = [entry(1, "LOW", 0), entry(2, "EMERGENCY", 1)]
    order_queue(entries)
    assert [e.id for e in entries] == [1, 2]


@pytest.mark.parametrize(
    "doctors,expected",
    [(1, [0, 15, 30, 45, 60, 75]), (2, [0, 0, 15, 15, 30, 30]), (3, [0, 0, 0, 15, 15, 15])],
)
def test_wait_estimate_scales_with_doctors(doctors, expected):
    assert [estimate_wait_minutes(i, doctors) for i in range(6)] == expected


def test_no_doctors_is_treated_as_one():
    assert estimate_wait_minutes(2, 0) == estimate_wait_minutes(2, 1) == 30


def test_custom_consult_length():
    assert estimate_wait_minutes(3, 1, avg_consult_minutes=20) == 60


def test_negative_position_rejected():
    with pytest.raises(ValueError):
        estimate_wait_minutes(-1, 1)
