from datetime import datetime

from pydantic import BaseModel, ConfigDict


class FindingOut(BaseModel):
    category: str
    metric: str
    current: float
    baseline: float | None
    deviation_pct: float | None
    threshold: float | None
    severity: str
    message: str


class BaselineOut(BaseModel):
    samples: int
    wait_min: float | None
    queue_length: float | None
    doctors: float | None
    arrivals: float | None


class CurrentOut(BaseModel):
    waiting_time_min: float | None
    wait_observations: int
    queue_length: int
    doctors_available: int
    arrivals_last_hour: int
    beds_in_service: int
    beds_available: int
    bed_occupancy_pct: float | None


class DepartmentBottleneck(BaseModel):
    department_id: int
    department: str
    detected: bool
    severity: str | None
    primary: FindingOut | None
    contributors: list[FindingOut]
    findings: list[FindingOut]
    recommended_actions: list[str]
    current: CurrentOut
    baseline: BaselineOut | None


class BottleneckResponse(BaseModel):
    generated_at: datetime
    baseline_days: int
    departments: list[DepartmentBottleneck]


class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: str
    severity: str
    department_id: int | None
    message: str
    metric: str | None
    current_value: float | None
    threshold_value: float | None
    created_at: datetime
    resolved_at: datetime | None
    status: str


class RefreshResult(BaseModel):
    created: int
    updated: int
    resolved: int
    open_alerts: int
