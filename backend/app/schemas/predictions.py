from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PriorityName = Literal["LOW", "NORMAL", "HIGH", "EMERGENCY"]


class WaitTimeRequest(BaseModel):
    """Give a patient_id (their open queue entry is used) OR a department_id + priority.
    Optional numbers override the live values read from the system."""

    patient_id: int | None = Field(None, ge=1)
    department_id: int | None = Field(None, ge=1)
    priority: PriorityName | None = None
    queue_length: int | None = Field(None, ge=0, le=1000)
    doctors_available: int | None = Field(None, ge=0, le=200)
    arrivals_last_hour: int | None = Field(None, ge=0, le=1000)
    at: datetime | None = Field(None, description="defaults to now")

    @model_validator(mode="after")
    def _need_target(self):
        if self.patient_id is None and self.department_id is None:
            raise ValueError("Provide patient_id or department_id")
        return self


class ModelInfo(BaseModel):
    name: str
    algorithm: str
    version: str | None


class WaitTimePrediction(BaseModel):
    department_id: int
    department: str
    priority: PriorityName
    predicted_wait_minutes: float
    model: ModelInfo
    inputs: dict[str, float]
    input_sources: dict[str, Literal["provided", "live"]]


class BedDemandDay(BaseModel):
    date: date
    expected_bed_demand: int
    beds_in_service: int
    potential_shortage: int


class BedDemandDepartment(BaseModel):
    department_id: int
    department: str
    days: list[BedDemandDay]


class BedDemandResponse(BaseModel):
    model: ModelInfo
    horizon_days: int
    note: str
    departments: list[BedDemandDepartment]
    hospital_total: list[BedDemandDay]


class ModelVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    model_name: str
    version: str
    algorithm: str
    training_date: datetime
    dataset_version: str
    mae: float | None
    rmse: float | None
    r2: float | None
    training_features: list[str]
    is_active: bool
    metrics: dict
