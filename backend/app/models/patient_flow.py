from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import FlowEventType, Priority, QueueStatus, in_check


class PatientFlowEvent(Base):
    """Append-only log of a patient's journey. Every transition carries a timestamp."""

    __tablename__ = "patient_flow_events"
    __table_args__ = (
        in_check("event_type", FlowEventType, "ck_flow_event_type"),
        Index("ix_flow_events_patient_id", "patient_id"),
        Index("ix_flow_events_timestamp", "timestamp"),
        Index("ix_flow_events_department_id", "department_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"))
    event_type: Mapped[str] = mapped_column(String(30))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"))
    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("doctors.id"))
    notes: Mapped[str | None] = mapped_column(Text)


class QueueEntry(Base):
    __tablename__ = "queue_entries"
    __table_args__ = (
        in_check("priority", Priority, "ck_queue_priority"),
        in_check("status", QueueStatus, "ck_queue_status"),
        Index("ix_queue_department_status", "department_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"))
    appointment_id: Mapped[int | None] = mapped_column(ForeignKey("appointments.id"))
    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("doctors.id"))
    priority: Mapped[str] = mapped_column(String(20), default=Priority.NORMAL.value)
    arrival_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    status: Mapped[str] = mapped_column(String(20), default=QueueStatus.WAITING.value)
    estimated_wait_minutes: Mapped[int | None] = mapped_column()
