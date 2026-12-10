"""Queue ordering and wait estimation. Pure functions: no database access, easy to unit test."""

from collections.abc import Iterable
from typing import Protocol

from app.core.database import as_utc
from app.models.enums import Priority

# A fixed rule of thumb, deliberately not learned from data. The queue screen shows it next to the
# trained model's prediction (/api/predictions/wait-time), so the two can be compared.
DEFAULT_AVG_CONSULT_MINUTES = 15

PRIORITY_RANK = {
    Priority.EMERGENCY.value: 0,
    Priority.HIGH.value: 1,
    Priority.NORMAL.value: 2,
    Priority.LOW.value: 3,
}


class _Queueable(Protocol):
    id: int
    priority: str
    arrival_time: object


def sort_key(entry: _Queueable) -> tuple[int, object, int]:
    """Higher priority first; within a priority, earlier arrival first; id breaks exact ties."""
    return (PRIORITY_RANK[entry.priority], as_utc(entry.arrival_time), entry.id)  # type: ignore[arg-type]


def order_queue(entries: Iterable[_Queueable]) -> list[_Queueable]:
    return sorted(entries, key=sort_key)


def estimate_wait_minutes(
    position: int, doctors_on_duty: int, avg_consult_minutes: int = DEFAULT_AVG_CONSULT_MINUTES
) -> int:
    """Rough wait for the patient at 0-based `position`.

    Doctors work in parallel, so the patient waits for (position // doctors) full
    consultations. With no doctors on duty we assume one, rather than reporting infinity.
    """
    if position < 0:
        raise ValueError("position must be >= 0")
    doctors = max(doctors_on_duty, 1)
    return (position // doctors) * avg_consult_minutes
