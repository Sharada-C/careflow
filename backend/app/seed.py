"""Idempotent seed: creates tables, default departments and one demo user per role.

Run with:  python -m app.seed
"""

import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.core.security import hash_password
from app.models import Department, Doctor, User
from app.models.enums import Role

DEPARTMENTS = [
    ("Emergency", "Emergency care and trauma", "Ground Floor", 40),
    ("Cardiology", "Heart and vascular care", "Floor 2", 25),
    ("Orthopedics", "Bones, joints and muscles", "Floor 2", 25),
    ("General Medicine", "Primary and internal medicine", "Floor 1", 60),
    ("Neurology", "Brain and nervous system", "Floor 3", 20),
    ("Pediatrics", "Child health", "Floor 1", 30),
    ("Radiology", "Imaging services", "Basement", 10),
    ("Laboratory", "Diagnostic laboratory", "Basement", 10),
]

DEMO_USERS = [
    ("Demo Admin", "admin@example.com", Role.ADMIN),
    ("Demo Doctor", "doctor@example.com", Role.DOCTOR),
    ("Demo Staff", "staff@example.com", Role.STAFF),
]


def seed(db: Session) -> dict[str, str]:
    """Returns {email: password} for users created in this run."""
    created: dict[str, str] = {}

    for name, description, location, capacity in DEPARTMENTS:
        if not db.scalar(select(Department).where(Department.name == name)):
            db.add(
                Department(name=name, description=description, location=location, capacity=capacity)
            )
    db.flush()

    for name, email, role in DEMO_USERS:
        if db.scalar(select(User).where(User.email == email)):
            continue
        password = settings.seed_demo_password or secrets.token_urlsafe(12)
        db.add(User(name=name, email=email, password_hash=hash_password(password), role=role.value))
        created[email] = password
    db.flush()

    doctor_user = db.scalar(select(User).where(User.email == "doctor@example.com"))
    emergency = db.scalar(select(Department).where(Department.name == "Emergency"))
    if doctor_user and emergency and not db.scalar(select(Doctor).where(Doctor.user_id == doctor_user.id)):
        db.add(
            Doctor(
                user_id=doctor_user.id,
                department_id=emergency.id,
                specialization="Emergency Medicine",
                license_number="DEMO-0001",
            )
        )

    db.commit()
    return created


def main() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        created = seed(db)
    if created:
        print("Created demo users (email: password):")
        for email, password in created.items():
            shown = password if not settings.seed_demo_password else "(from SEED_DEMO_PASSWORD)"
            print(f"  {email}: {shown}")
    else:
        print("Seed data already present.")
    _ingest_policy_documents()


def _ingest_policy_documents() -> None:
    """Best effort: a failure here must never stop the API from starting."""
    from app.services import rag_service

    try:
        with SessionLocal() as db:
            rag_service.load_seed_documents(db)
            rag_service.mark_stale_documents(db)
            result = rag_service.ingest_pending(db)
            db.commit()
        if result["documents_ingested"]:
            print(f"Ingested {result['documents_ingested']} policy documents "
                  f"({result['chunks_created']} chunks, embeddings: {result['embedding_model']}).")
    except Exception as exc:
        print(f"Policy document ingestion skipped: {type(exc).__name__}")


if __name__ == "__main__":
    main()
