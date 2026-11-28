from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class HospitalMetric(Base):
    """One row per department per hour: the historical record that bottleneck detection,
    doctor-utilization and (Day 4) the ML features are built from.

    `timestamp` is the start of the hour. Point-in-time fields (queue_length, doctors_on_duty,
    occupied_beds) describe the state at that moment; arrivals / consultations / avg_wait
    describe the hour that follows. Written by the synthetic generator for history and by
    POST /api/analytics/snapshot for live data.
    """

    __tablename__ = "hospital_metrics"
    __table_args__ = (
        UniqueConstraint("timestamp", "department_id", name="uq_metrics_hour_department"),
        Index("ix_metrics_department_timestamp", "department_id", "timestamp"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    queue_length: Mapped[int] = mapped_column(default=0)
    doctors_on_duty: Mapped[int] = mapped_column(default=0)
    arrivals: Mapped[int] = mapped_column(default=0)
    consultations_started: Mapped[int] = mapped_column(default=0)
    avg_wait_min: Mapped[float | None] = mapped_column(Float)
    occupied_beds: Mapped[int] = mapped_column(default=0)
    total_beds: Mapped[int] = mapped_column(default=0)
