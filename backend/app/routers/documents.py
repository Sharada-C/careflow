from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user, require_roles
from app.models import Document, User
from app.models.enums import Role
from app.schemas.documents import (
    AskRequest,
    AskResponse,
    DocumentOut,
    IngestResult,
    SearchHit,
    SearchRequest,
)
from app.services import rag_service as rag
from app.services.audit import log_action

router = APIRouter(prefix="/api/documents", tags=["documents"])
_admin = require_roles(Role.ADMIN)


@router.get("", response_model=list[DocumentOut])
def list_documents(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return db.scalars(select(Document).order_by(Document.id)).all()


@router.post("/upload", response_model=DocumentOut, status_code=201)
async def upload(file: UploadFile = File(...), db: Session = Depends(get_db),
                 user: User = Depends(_admin)):
    raw = await file.read(rag.MAX_UPLOAD_BYTES + 1)
    doc = rag.add_document(db, file.filename or "", raw, user)
    log_action(db, user, "UPLOAD_DOCUMENT", "document", doc.id, {"filename": doc.filename})
    db.commit()
    return doc


@router.post("/ingest", response_model=IngestResult)
def ingest(db: Session = Depends(get_db), user: User = Depends(_admin)):
    registered = rag.load_seed_documents(db)
    rag.mark_stale_documents(db)
    result = rag.ingest_pending(db)
    log_action(db, user, "INGEST_DOCUMENTS", "document", None, result)
    db.commit()
    return {"seed_documents_registered": registered, **result}


@router.post("/search", response_model=list[SearchHit])
def search(body: SearchRequest, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return rag.search(db, body.query, k=body.limit)


@router.post("/ask", response_model=AskResponse)
def ask(body: AskRequest, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return rag.ask(db, body.question)
