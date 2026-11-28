from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import FlowEventType, Priority


class FlowEventCreate(BaseModel):
    patient_id: int
    event_type: FlowEventType
    timestamp: datetime | None = Field(default=None, description="UTC; defaults to now")
    department_id: int | None = None
    doctor_id: int | None = None
    notes: str | None = Field(default=None, max_length=500)
    # Only meaningful for QUEUED:
    priority: Priority | None = None
    appointment_id: int | None = None


class FlowEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    patient_id: int
    event_type: FlowEventType
    timestamp: datetime
    department_id: int | None
    doctor_id: int | None
    notes: str | None


class TimelineItem(BaseModel):
    id: int
    timestamp: datetime
    event_type: FlowEventType
    department_id: int | None
    department_name: str | None
    doctor_id: int | None
    notes: str | None


class VisitMetrics(BaseModel):
    registration_wait_min: float | None
    triage_wait_min: float | None
    doctor_wait_min: float | None
    consultation_min: float | None
    treatment_min: float | None
    total_journey_min: float | None
    completed: bool


class VisitOut(BaseModel):
    arrived_at: datetime | None
    ended_at: datetime | None
    metrics: VisitMetrics


class FlowSummary(BaseModel):
    patient_id: int
    current_state: FlowEventType | None
    allowed_next: list[FlowEventType]
    visits: list[VisitOut]
