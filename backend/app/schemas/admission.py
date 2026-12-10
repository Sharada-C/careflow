from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import AdmissionStatus, BedType


class AdmissionCreate(BaseModel):
    patient_id: int
    # Give a specific bed, or a department (optionally a bed_type) to auto-pick a free bed.
    bed_id: int | None = None
    department_id: int | None = None
    bed_type: BedType | None = None
    admission_reason: str | None = Field(default=None, max_length=500)
    expected_discharge: datetime | None = None


class BedAssign(BaseModel):
    patient_id: int
    admission_reason: str | None = Field(default=None, max_length=500)
    expected_discharge: datetime | None = None


class AdmissionOut(BaseModel):
    id: int
    patient_id: int
    patient_name: str
    medical_record_number: str
    department_id: int
    bed_id: int
    bed_number: str
    admission_time: datetime
    expected_discharge: datetime | None
    actual_discharge: datetime | None
    admission_reason: str | None
    status: AdmissionStatus
