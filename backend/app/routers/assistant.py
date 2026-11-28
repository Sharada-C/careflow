from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import require_roles
from app.models import User
from app.models.enums import Role
from app.schemas.assistant import ChatRequest, ChatResponse
from app.services import assistant_service
from app.services.audit import log_action

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


@router.post("/chat", response_model=ChatResponse)
def chat(body: ChatRequest, db: Session = Depends(get_db),
         user: User = Depends(require_roles(Role.ADMIN))):
    result = assistant_service.answer_question(db, body.question)
    # The question text is not logged: it may contain a patient id.
    log_action(db, user, "ASSISTANT_QUERY", "assistant", None,
               {"intents": result["intents"], "llm_used": result["llm_used"]})
    db.commit()
    return result
