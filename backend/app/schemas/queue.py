from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.models.enums import Priority, QueueStatus


class QueueAdd(BaseModel):
    patient_id: int
    priority: Priority = Priority.NORMAL
    appointment_id: int | None = None


class QueueUpdate(BaseModel):
    priority: Priority | None = None
    doctor_id: int | None = None
    # Each maps to a flow event: IN_CONSULTATION -> CONSULTATION_STARTED,
    # DONE -> CONSULTATION_ENDED, LEFT -> DISCHARGED ("left without being seen").
    status: Literal["IN_CONSULTATION", "DONE", "LEFT"] | None = None


class QueueItem(BaseModel):
    position: int
    queue_entry_id: int
    patient_id: int
    medical_record_number: str
    patient_name: str
    priority: Priority
    arrival_time: datetime
    doctor_id: int | None
    status: QueueStatus
    estimated_wait_minutes: int | None


class QueueView(BaseModel):
    department_id: int
    department_name: str
    status: QueueStatus
    doctors_on_duty: int
    avg_consult_minutes: int
    length: int
    entries: list[QueueItem]
