from sqlalchemy import CheckConstraint, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import AvailabilityStatus, in_check
from app.models.user import User


class Doctor(Base):
    __tablename__ = "doctors"
    __table_args__ = (
        in_check("availability_status", AvailabilityStatus, "ck_doctors_availability"),
        CheckConstraint("max_daily_appointments > 0", name="ck_doctors_max_appts"),
        Index("ix_doctors_department_id", "department_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    specialization: Mapped[str] = mapped_column(String(120))
    license_number: Mapped[str] = mapped_column(String(60), unique=True)
    availability_status: Mapped[str] = mapped_column(
        String(20), default=AvailabilityStatus.AVAILABLE.value
    )
    max_daily_appointments: Mapped[int] = mapped_column(default=20)

    user: Mapped[User] = relationship(lazy="joined")
