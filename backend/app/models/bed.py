from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import BedStatus, BedType, in_check


class Bed(Base):
    __tablename__ = "beds"
    __table_args__ = (
        in_check("bed_type", BedType, "ck_beds_type"),
        in_check("status", BedStatus, "ck_beds_status"),
        Index("ix_beds_department_id", "department_id"),
        Index("ix_beds_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    bed_number: Mapped[str] = mapped_column(String(30), unique=True)
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    bed_type: Mapped[str] = mapped_column(String(20), default=BedType.GENERAL.value)
    status: Mapped[str] = mapped_column(String(20), default=BedStatus.AVAILABLE.value)
