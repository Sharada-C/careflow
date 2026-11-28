from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user, get_token_payload
from app.core.security import create_access_token, verify_password
from app.models import RevokedToken, User
from app.schemas.auth import Token, UserOut
from app.services.audit import log_action

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=Token)
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    """OAuth2 password flow: send the email in the `username` field."""
    user = db.scalar(select(User).where(User.email == form.username.strip().lower()))
    # Same error for unknown email, wrong password and inactive account.
    if not verify_password(form.password, user.password_hash if user else None) or (
        user is not None and not user.is_active
    ):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token, _jti, expires_at = create_access_token(user.id, user.role)
    log_action(db, user, "LOGIN", "user", user.id)
    db.commit()
    return Token(access_token=token, expires_at=expires_at)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    payload: dict = Depends(get_token_payload),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Revokes the presented token so it cannot be reused before it expires."""
    db.add(
        RevokedToken(jti=payload["jti"], expires_at=datetime.fromtimestamp(payload["exp"], UTC))
    )
    log_action(db, user, "LOGOUT", "user", user.id)
    db.commit()


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user
