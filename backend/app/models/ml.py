from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ModelVersion(Base):
    """One row per trained model: what was trained, on what, and how well it did."""

    __tablename__ = "model_versions"
    __table_args__ = (Index("ix_model_versions_name", "model_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    model_name: Mapped[str] = mapped_column(String(60))          # wait_time | bed_forecast
    version: Mapped[str] = mapped_column(String(40))
    algorithm: Mapped[str] = mapped_column(String(60))           # the winner, e.g. random_forest
    training_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    dataset_version: Mapped[str] = mapped_column(String(200))
    mae: Mapped[float | None] = mapped_column(Float)             # held-out TEST metrics
    rmse: Mapped[float | None] = mapped_column(Float)
    r2: Mapped[float | None] = mapped_column(Float)
    training_features: Mapped[list] = mapped_column(JSON)
    metrics: Mapped[dict] = mapped_column(JSON)                  # every candidate, val + test
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
