from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import BedStatus, BedType


class BedCreate(BaseModel):
    bed_number: str = Field(min_length=1, max_length=30)
    department_id: int
    bed_type: BedType = BedType.GENERAL


class BedUpdate(BaseModel):
    bed_type: BedType | None = None
    # OCCUPIED can only be set by admitting a patient, never by hand.
    status: Literal["AVAILABLE", "RESERVED", "MAINTENANCE"] | None = None


class BedOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    bed_number: str
    department_id: int
    bed_type: BedType
    status: BedStatus
