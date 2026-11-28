from datetime import datetime

from pydantic import BaseModel


class BedSummary(BaseModel):
    total: int
    occupied: int
    available: int
    reserved: int
    maintenance: int
    occupancy_pct: float | None


class EmergencyLoad(BaseModel):
    department_id: int
    waiting_now: int
    doctors_available_now: int
    share_of_visits_pct: float | None
    avg_wait_min: float | None


class HospitalSummary(BaseModel):
    range: dict
    total_patients: int
    arrivals: int
    admissions: int
    discharges: int
    admission_rate_pct: float | None
    admissions_per_day: float
    discharges_per_day: float
    avg_waiting_time_min: float | None
    avg_treatment_time_min: float | None
    avg_length_of_stay_days: float | None
    left_without_being_seen: int
    queue_length_now: int
    bed_occupancy: BedSummary
    emergency: EmergencyLoad | None
    active_alerts: int
    as_of: datetime


class DepartmentSummary(BaseModel):
    department_id: int
    name: str
    patient_volume: int
    avg_waiting_time_min: float | None
    p90_waiting_time_min: float | None
    avg_consultation_min: float | None
    throughput_per_day: float
    doctor_utilization_pct: float | None
    queue_length_now: int
    doctors_available_now: int
    beds_total: int
    beds_occupied: int
    bed_occupancy_pct: float | None


class DepartmentsResponse(BaseModel):
    range: dict
    departments: list[DepartmentSummary]


class WaitPoint(BaseModel):
    bucket: str
    avg_wait_min: float | None
    p90_wait_min: float | None
    count: int


class WaitOverall(BaseModel):
    avg_min: float | None
    p90_min: float | None
    count: int


class WaitingTimes(BaseModel):
    granularity: str
    department_id: int | None
    overall: WaitOverall
    series: list[WaitPoint]


class VolumePoint(BaseModel):
    bucket: str
    arrivals: int
    admissions: int
    discharges: int


class PatientVolume(BaseModel):
    granularity: str
    department_id: int | None
    totals: dict[str, int]
    series: list[VolumePoint]


class OccupancyPoint(BaseModel):
    bucket: str
    avg_occupied_beds: float
    total_beds: int
    occupancy_pct: float | None


class DepartmentBeds(BedSummary):
    department_id: int
    name: str


class BedOccupancy(BaseModel):
    department_id: int | None
    series: list[OccupancyPoint]
    current: BedSummary
    current_by_department: list[DepartmentBeds]
    note: str


class SnapshotResult(BaseModel):
    departments_recorded: int
