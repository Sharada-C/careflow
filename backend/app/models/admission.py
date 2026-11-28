from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import AdmissionStatus, in_check

_ACTIVE = text("status = 'ACTIVE'")


class Admission(Base):
    __tablename__ = "admissions"
    __table_args__ = (
        in_check("status", AdmissionStatus, "ck_admissions_status"),
        Index("ix_admissions_patient_id", "patient_id"),
        Index("ix_admissions_bed_id", "bed_id"),
        # Database-level guarantee behind the transactional bed assignment:
        # a bed can have at most one ACTIVE admission, and so can a patient.
        Index(
            "uq_active_admission_per_bed",
            "bed_id",
            unique=True,
            postgresql_where=_ACTIVE,
            sqlite_where=_ACTIVE,
        ),
        Index(
            "uq_active_admission_per_patient",
            "patient_id",
            unique=True,
            postgresql_where=_ACTIVE,
            sqlite_where=_ACTIVE,
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"))
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    bed_id: Mapped[int] = mapped_column(ForeignKey("beds.id"))
    admission_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expected_discharge: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    actual_discharge: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    admission_reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default=AdmissionStatus.ACTIVE.value)
