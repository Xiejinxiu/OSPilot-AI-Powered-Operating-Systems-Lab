"""Authentication tokens, revocation and account provisioning."""

import base64
import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Optional

from fastapi import HTTPException, Request, Response
from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import AuthSession, RefreshToken, Role, User, UserRole
from ...security import (
    create_access_token,
    decode_jwt,
    hash_password,
    hash_token,
    new_refresh_token,
)
from ...shared.time import as_utc, now_utc

settings = get_settings()


def provision_roster_student_account(
    db: Session, *, username: str, display_name: str
) -> tuple[User, str]:
    """Create a roster student account and its system student role.

    Returns the account and its one-time initial password. The caller owns the
    surrounding transaction: this function only adds/flushes and never commits.
    """

    student_role = db.query(Role).filter(Role.code == "student").first()
    if student_role is None:
        raise HTTPException(status_code=500, detail="student role missing")
    initial_password = secrets.token_urlsafe(8)
    account = User(
        username=username,
        display_name=display_name,
        password_hash=hash_password(initial_password),
        must_change_password=True,
    )
    db.add(account)
    db.flush()
    db.add(UserRole(user_id=account.id, role_id=student_role.id))
    db.flush()
    return account, initial_password


def update_account_display_name(
    db: Session, user: User, *, display_name: str
) -> bool:
    """Update an account display name for an authorized roster profile import.

    Returns whether the value changed. The caller owns transaction, flush and
    audit; this function never commits or rolls back.
    """

    if user.display_name == display_name:
        return False
    user.display_name = display_name
    return True


def bump_session_epoch(user: User | None) -> None:
    """Invalidate existing terminal cookies without killing container state."""
    if user is not None:
        user.session_epoch = int(user.session_epoch or 0) + 1
        user.updated_at = now_utc()


def bearer_user_id(request: Request, db: Session) -> str | None:
    """Return the user of a *still valid* access session.

    Logout accepts a Bearer token as an alternative to the refresh cookie, but
    an expired/revoked access token (or a disabled user) must not be able to
    trigger an account-wide revocation.
    """
    value = request.headers.get("authorization", "")
    if not value.lower().startswith("bearer "):
        return None
    try:
        payload = decode_jwt(value.split(" ", 1)[1])
    except HTTPException:
        return None
    if payload.get("type") != "access":
        return None
    subject = payload.get("sub")
    jti = payload.get("jti")
    if not subject or not jti:
        return None
    try:
        user_id = uuid.UUID(str(subject))
    except ValueError:
        return None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return None
    session = (
        db.query(AuthSession)
        .filter(
            AuthSession.jti == jti,
            AuthSession.user_id == user.id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now_utc(),
        )
        .first()
    )
    if session is None:
        return None
    return str(user.id)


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


def derive_rotated_refresh_token(parent_raw: str, parent_id: uuid.UUID) -> str:
    """Derive the next refresh token from its parent in a deterministic way.

    The deterministic derivation is what makes short-window concurrent refresh
    idempotent without storing raw refresh tokens: a replay of the parent can
    recompute the exact successor value and return the same cookie again.
    """
    key = hmac.new(
        settings.jwt_secret.encode("utf-8"),
        b"ospilot:refresh-rotation:v1",
        hashlib.sha256,
    ).digest()
    digest = hmac.new(
        key,
        f"{parent_id}:{parent_raw}".encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def rotate_refresh_token(
    db: Session, user: User, parent: RefreshToken, parent_raw: str
) -> tuple[str, RefreshToken]:
    """Rotate a refresh token and remember its successor."""
    now = now_utc()
    raw = derive_rotated_refresh_token(parent_raw, parent.id)
    child = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(raw),
        parent_id=parent.id,
        expires_at=now + timedelta(days=settings.refresh_token_days),
    )
    db.add(child)
    db.flush()
    parent.revoked_at = now
    parent.replaced_by_id = child.id
    revoke_auth_sessions_for_refresh(db, parent.id)
    return raw, child


def lock_refresh_token_by_id(db: Session, refresh_token_id: uuid.UUID) -> RefreshToken | None:
    """Re-read one refresh row with its row lock and fresh state.

    Callers must already hold the owning user's lock (``security.lock_user``)
    so the chain cannot move while it is inspected.
    """

    return (
        db.query(RefreshToken)
        .filter(RefreshToken.id == refresh_token_id)
        .with_for_update()
        .populate_existing()
        .first()
    )


def resolve_refresh_chain(
    db: Session, token: RefreshToken
) -> tuple[RefreshToken, list[RefreshToken]]:
    """Return the chain tip and every token from ``token`` to the tip.

    Rotation links one parent to exactly one successor.  A logout carrying the
    already-rotated predecessor must revoke the current successor too, so the
    helper follows ``replaced_by_id`` while holding the user-level lock.  All
    rows are locked with ``FOR UPDATE``; the linear chain is what lets a
    concurrent browser logout revoke the session a concurrent refresh minted.
    """

    chain = [token]
    seen = {token.id}
    current = token
    while current.replaced_by_id is not None:
        next_id = current.replaced_by_id
        if next_id in seen:
            break
        successor = lock_refresh_token_by_id(db, next_id)
        if successor is None or successor.user_id != token.user_id:
            break
        chain.append(successor)
        seen.add(successor.id)
        current = successor
    return current, chain


def resolve_grace_rotation(
    db: Session, token: RefreshToken, incoming_raw: str, now: datetime
) -> tuple[RefreshToken, str] | None:
    """Resolve a recently rotated token to its direct successor.

    Only a token revoked by rotation within ``refresh_reuse_grace_seconds`` can
    be resolved.  The successor must still be the current (unrevoked) token:
    if it has already been rotated again, this request is a replay and the
    strict reuse path applies.  Any logout, expiry, missing successor or
    derivation mismatch also returns None.
    """
    grace = max(0, int(settings.refresh_reuse_grace_seconds))
    if grace == 0 or token.revoked_at is None or token.replaced_by_id is None:
        return None
    if (now - as_utc(token.revoked_at)).total_seconds() > grace:
        return None
    child = (
        db.query(RefreshToken)
        .filter(RefreshToken.id == token.replaced_by_id)
        .with_for_update()
        .first()
    )
    if (
        child is None
        or child.parent_id != token.id
        or child.user_id != token.user_id
        or child.revoked_at is not None
        or as_utc(child.expires_at) <= now
    ):
        return None
    child_raw = derive_rotated_refresh_token(incoming_raw, token.id)
    if hash_token(child_raw) != child.token_hash:
        return None
    return child, child_raw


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


def reissue_access_for_active_session(
    db: Session,
    user: User,
    refresh_token_id: uuid.UUID,
    roles: list[str],
    now: datetime,
) -> str | None:
    """Return an access token for an existing active browser session.

    Concurrent refresh requests must not create a new AuthSession each time.
    Reusing the session created by the winning request keeps the number of
    active access sessions bounded and preserves the original expiry.
    """
    session = (
        db.query(AuthSession)
        .filter(
            AuthSession.refresh_token_id == refresh_token_id,
            AuthSession.user_id == user.id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
        )
        .order_by(AuthSession.created_at.desc())
        .first()
    )
    if session is None:
        return None
    return create_access_token(
        str(user.id),
        roles,
        jti=session.jti,
        issued_at=as_utc(session.created_at),
        expires_at=as_utc(session.expires_at),
    )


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
