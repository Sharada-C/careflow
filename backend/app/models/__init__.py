"""Importing this package registers every table on Base.metadata."""

from app.models.admission import Admission
from app.models.alert import Alert
from app.models.appointment import Appointment
from app.models.audit_log import AuditLog
from app.models.bed import Bed
from app.models.department import Department
from app.models.doctor import Doctor
from app.models.document import Document, DocumentChunk
from app.models.metrics import HospitalMetric
from app.models.ml import ModelVersion
from app.models.patient import Patient
from app.models.patient_flow import PatientFlowEvent, QueueEntry
from app.models.user import RevokedToken, User

__all__ = [
    "Admission",
    "Alert",
    "Appointment",
    "AuditLog",
    "Bed",
    "Department",
    "Doctor",
    "Document",
    "DocumentChunk",
    "HospitalMetric",
    "ModelVersion",
    "Patient",
    "PatientFlowEvent",
    "QueueEntry",
    "RevokedToken",
    "User",
]
