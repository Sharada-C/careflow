from enum import StrEnum

from sqlalchemy import CheckConstraint


class Role(StrEnum):
    ADMIN = "ADMIN"
    DOCTOR = "DOCTOR"
    STAFF = "STAFF"


class AvailabilityStatus(StrEnum):
    AVAILABLE = "AVAILABLE"
    BUSY = "BUSY"
    ON_LEAVE = "ON_LEAVE"
    OFFLINE = "OFFLINE"


class AppointmentStatus(StrEnum):
    SCHEDULED = "SCHEDULED"
    CHECKED_IN = "CHECKED_IN"
    WAITING = "WAITING"
    IN_CONSULTATION = "IN_CONSULTATION"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    NO_SHOW = "NO_SHOW"


class Priority(StrEnum):
    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    EMERGENCY = "EMERGENCY"


class FlowEventType(StrEnum):
    ARRIVED = "ARRIVED"
    REGISTERED = "REGISTERED"
    TRIAGED = "TRIAGED"
    QUEUED = "QUEUED"
    DOCTOR_ASSIGNED = "DOCTOR_ASSIGNED"
    CONSULTATION_STARTED = "CONSULTATION_STARTED"
    CONSULTATION_ENDED = "CONSULTATION_ENDED"
    TEST_STARTED = "TEST_STARTED"
    TEST_COMPLETED = "TEST_COMPLETED"
    # Not in the original spec's list, but its patient timeline example uses it.
    TREATMENT_STARTED = "TREATMENT_STARTED"
    ADMITTED = "ADMITTED"
    DISCHARGED = "DISCHARGED"


class QueueStatus(StrEnum):
    WAITING = "WAITING"
    IN_CONSULTATION = "IN_CONSULTATION"
    DONE = "DONE"
    LEFT = "LEFT"


class BedType(StrEnum):
    GENERAL = "GENERAL"
    ICU = "ICU"
    EMERGENCY = "EMERGENCY"
    ISOLATION = "ISOLATION"
    PRIVATE = "PRIVATE"


class BedStatus(StrEnum):
    AVAILABLE = "AVAILABLE"
    OCCUPIED = "OCCUPIED"
    RESERVED = "RESERVED"
    MAINTENANCE = "MAINTENANCE"


class AdmissionStatus(StrEnum):
    ACTIVE = "ACTIVE"
    DISCHARGED = "DISCHARGED"
    TRANSFERRED = "TRANSFERRED"


class AlertType(StrEnum):
    HIGH_WAIT_TIME = "HIGH_WAIT_TIME"
    BED_SHORTAGE = "BED_SHORTAGE"
    HIGH_OCCUPANCY = "HIGH_OCCUPANCY"
    EMERGENCY_OVERLOAD = "EMERGENCY_OVERLOAD"
    DOCTOR_SHORTAGE = "DOCTOR_SHORTAGE"
    HIGH_QUEUE = "HIGH_QUEUE"


class BottleneckCategory(StrEnum):
    HIGH_WAIT_TIME = "HIGH_WAIT_TIME"
    HIGH_QUEUE = "HIGH_QUEUE"
    BED_SHORTAGE = "BED_SHORTAGE"
    HIGH_OCCUPANCY = "HIGH_OCCUPANCY"
    DOCTOR_SHORTAGE = "DOCTOR_SHORTAGE"
    HIGH_PATIENT_VOLUME = "HIGH_PATIENT_VOLUME"


class Severity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class AlertStatus(StrEnum):
    ACTIVE = "ACTIVE"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"


def in_check(column: str, enum_cls: type[StrEnum], name: str) -> CheckConstraint:
    """CHECK constraint restricting a string column to an enum's values."""
    values = ", ".join(f"'{e.value}'" for e in enum_cls)
    return CheckConstraint(f"{column} IN ({values})", name=name)
