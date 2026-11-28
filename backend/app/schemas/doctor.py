from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models.enums import AvailabilityStatus


class DoctorCreate(BaseModel):
    # Login account for the doctor (role is forced to DOCTOR).
    name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    # Doctor profile.
    department_id: int
    specialization: str = Field(min_length=2, max_length=120)
    license_number: str = Field(min_length=3, max_length=60)
    max_daily_appointments: int = Field(default=20, gt=0, le=200)


class DoctorUpdate(BaseModel):
    department_id: int | None = None
    specialization: str | None = Field(default=None, min_length=2, max_length=120)
    availability_status: AvailabilityStatus | None = None
    max_daily_appointments: int | None = Field(default=None, gt=0, le=200)


class DoctorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    name: str
    email: EmailStr
    department_id: int
    specialization: str
    license_number: str
    availability_status: AvailabilityStatus
    max_daily_appointments: int
