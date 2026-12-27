"""Token issuing and revocation for authentication."""

import secrets
import uuid
from datetime import timedelta
from typing import Optional

from fastapi import HTTPException, Request, Response
from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import AuthSession, RefreshToken, User
from ...security import (
    create_access_token,
    decode_jwt,
    hash_token,
    new_refresh_token,
)
from ...shared.time import now_utc

settings = get_settings()


def bump_session_epoch(user: User | None) -> None:
    """Invalidate existing terminal cookies without killing container state."""
    if user is not None:
        user.session_epoch = int(user.session_epoch or 0) + 1
        user.updated_at = now_utc()


def bearer_user_id(request: Request) -> str | None:
    value = request.headers.get("authorization", "")
    if not value.lower().startswith("bearer "):
        return None
    try:
        payload = decode_jwt(value.split(" ", 1)[1])
    except HTTPException:
        return None
    if payload.get("type") != "access":
        return None
    return payload.get("sub")


def user_public(user: User, roles: list[str] | None = None) -> dict:
    return {
        "id": str(user.id),
        "username": user.username,
        "displayName": user.display_name,
        "mustChangePassword": user.must_change_password,
        "roles": roles or [],
    }


def set_refresh_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/api/v1/auth",
        max_age=settings.refresh_token_days * 24 * 3600,
    )


def issue_refresh_token(
    db: Session, user: User, parent_id: Optional[uuid.UUID] = None
) -> tuple[str, RefreshToken]:
    raw = new_refresh_token()
    token = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(raw),
        parent_id=parent_id,
        expires_at=now_utc() + timedelta(days=settings.refresh_token_days),
    )
    db.add(token)
    db.flush()
    return raw, token


def issue_access_session(
    db: Session, user: User, roles: list[str], refresh_token_id: Optional[uuid.UUID] = None
) -> str:
    jti = secrets.token_urlsafe(16)
    db.add(
        AuthSession(
            user_id=user.id,
            jti=jti,
            refresh_token_id=refresh_token_id,
            expires_at=now_utc() + timedelta(minutes=settings.access_token_minutes),
        )
    )
    return create_access_token(str(user.id), roles, jti=jti)


def revoke_auth_sessions_for_refresh(db: Session, refresh_token_id: uuid.UUID) -> None:
    db.query(AuthSession).filter(
        AuthSession.refresh_token_id == refresh_token_id, AuthSession.revoked_at.is_(None)
    ).update({AuthSession.revoked_at: now_utc()}, synchronize_session=False)


def revoke_all_refresh_tokens(db: Session, user_id: uuid.UUID) -> None:
    db.query(RefreshToken).filter(
        RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)
    ).update({RefreshToken.revoked_at: now_utc()}, synchronize_session=False)


def revoke_all_auth_sessions(db: Session, user_id: uuid.UUID) -> None:
    db.query(AuthSession).filter(
        AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None)
    ).update({AuthSession.revoked_at: now_utc()}, synchronize_session=False)
