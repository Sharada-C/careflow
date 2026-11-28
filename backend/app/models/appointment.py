from datetime import date, datetime, time

from sqlalchemy import Date, DateTime, ForeignKey, Index, String, Text, Time, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import AppointmentStatus, Priority, in_check


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        in_check("status", AppointmentStatus, "ck_appointments_status"),
        in_check("priority", Priority, "ck_appointments_priority"),
        Index("ix_appointments_appointment_date", "appointment_date"),
        Index("ix_appointments_doctor_id", "doctor_id"),
        Index("ix_appointments_department_id", "department_id"),
        Index("ix_appointments_patient_id", "patient_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"))
    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("doctors.id"))
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    appointment_date: Mapped[date] = mapped_column(Date)
    scheduled_time: Mapped[time | None] = mapped_column(Time)
    status: Mapped[str] = mapped_column(String(20), default=AppointmentStatus.SCHEDULED.value)
    priority: Mapped[str] = mapped_column(String(20), default=Priority.NORMAL.value)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
