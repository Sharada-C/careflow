from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

BLOOD_GROUPS = {"A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"}


class _PatientFields(BaseModel):
    gender: str | None = Field(default=None, max_length=20)
    phone: str | None = Field(default=None, max_length=30)
    email: EmailStr | None = None
    address: str | None = None
    emergency_contact: str | None = Field(default=None, max_length=200)
    blood_group: str | None = None

    @field_validator("date_of_birth", check_fields=False)
    @classmethod
    def _dob_not_future(cls, v: date | None) -> date | None:
        if v is not None and v > date.today():
            raise ValueError("date_of_birth cannot be in the future")
        return v

    @field_validator("blood_group")
    @classmethod
    def _valid_blood_group(cls, v: str | None) -> str | None:
        if v is not None and v not in BLOOD_GROUPS:
            raise ValueError(f"blood_group must be one of {sorted(BLOOD_GROUPS)}")
        return v


class PatientCreate(_PatientFields):
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    date_of_birth: date


class PatientUpdate(_PatientFields):
    first_name: str | None = Field(default=None, min_length=1, max_length=80)
    last_name: str | None = Field(default=None, min_length=1, max_length=80)
    date_of_birth: date | None = None


class PatientOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    medical_record_number: str
    first_name: str
    last_name: str
    date_of_birth: date
    gender: str | None
    phone: str | None
    email: str | None
    address: str | None
    emergency_contact: str | None
    blood_group: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
