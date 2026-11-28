from datetime import date, datetime, time

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import AppointmentStatus, Priority


class AppointmentCreate(BaseModel):
    patient_id: int
    department_id: int
    doctor_id: int | None = None
    appointment_date: date
    scheduled_time: time | None = None
    priority: Priority = Priority.NORMAL
    reason: str | None = Field(default=None, max_length=500)


class AppointmentUpdate(BaseModel):
    doctor_id: int | None = None
    appointment_date: date | None = None
    scheduled_time: time | None = None
    status: AppointmentStatus | None = None
    priority: Priority | None = None
    reason: str | None = Field(default=None, max_length=500)


class AppointmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    patient_id: int
    doctor_id: int | None
    department_id: int
    appointment_date: date
    scheduled_time: time | None
    status: AppointmentStatus
    priority: Priority
    reason: str | None
    created_at: datetime
