import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urlsplit
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal
from .models import AuthSession, Role, User, UserRole

settings = get_settings()
ph = PasswordHasher()
bearer = HTTPBearer(auto_error=False)
# Verified for unknown usernames so the login endpoint performs the same
# expensive password check whether the account exists or not.
DUMMY_PASSWORD_HASH = ph.hash(secrets.token_urlsafe(24))


def hash_password(password: str) -> str:
    return ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return ph.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def trusted_browser_origins() -> set[str]:
    """Explicit browser origins allowed to use cookie-authenticated endpoints."""
    return {
        settings.public_origin.rstrip("/"),
        "http://127.0.0.1:8080",
        "http://localhost:8080",
        "http://127.0.0.1:18080",
        "http://localhost:18080",
    }


def _origin_from_request(request: Request) -> str | None:
    origin = request.headers.get("origin")
    if origin is not None:
        return origin.rstrip("/")
    referer = request.headers.get("referer")
    if referer:
        parts = urlsplit(referer)
        if parts.scheme in {"http", "https"} and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
    return None


def require_trusted_browser_origin(request: Request) -> None:
    """Protect cookie-writing browser endpoints against cross-site requests.

    An explicit allow-list is used, plus the request's own Host so the
    SSH-tunneled acceptance entry (localhost:<tunnel port>) and a reverse-proxy
    hostname work without embedding every entry point in source.
    """
    origin = _origin_from_request(request)
    if not origin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="trusted origin required")
    if origin in trusted_browser_origins():
        return
    parts = urlsplit(origin)
    host = request.headers.get("host") or request.url.netloc
    if parts.scheme in {"http", "https"} and host and parts.netloc.lower() == host.lower():
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="untrusted origin")


def create_access_token(
    user_id: str,
    roles: list[str],
    jti: str | None = None,
    issued_at: datetime | None = None,
    expires_at: datetime | None = None,
) -> str:
    now = issued_at or datetime.now(timezone.utc)
    expires = expires_at or (now + timedelta(minutes=settings.access_token_minutes))
    payload = {
        "sub": user_id,
        "roles": roles,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
        "jti": jti or secrets.token_urlsafe(16),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def create_terminal_cookie(
    session_id: str,
    user_id: str,
    generation: int,
    session_epoch: int = 0,
    *,
    auth_jti: str,
) -> str:
    if not auth_jti:
        raise ValueError("auth_jti is required")
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "sid": session_id,
        "gen": generation,
        "epoch": int(session_epoch),
        "ajti": auth_jti,
        "type": "terminal",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=8)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_jwt(token: str) -> dict:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token") from exc


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def user_roles(db: Session, user_id) -> list[str]:
    rows = (
        db.query(Role.code)
        .join(UserRole, UserRole.role_id == Role.id)
        .filter(UserRole.user_id == user_id)
        .all()
    )
    return [r[0] for r in rows]


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
    payload = decode_jwt(credentials.credentials)
    if payload.get("type") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token type")
    try:
        subject = UUID(str(payload.get("sub")))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token subject"
        ) from exc
    user = db.get(User, subject)
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="user inactive")
    jti = payload.get("jti")
    if not jti:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid access session")
    session = (
        db.query(AuthSession)
        .filter(
            AuthSession.jti == jti,
            AuthSession.user_id == user.id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > datetime.now(timezone.utc),
        )
        .first()
    )
    if session is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="access session revoked")
    # Session routes bind terminal tickets/cookies to the browser AuthSession.
    request.state.access_jti = str(jti)
    request.state.auth_session_id = getattr(session, "id", None)
    if user.must_change_password and request.url.path not in {
        "/api/v1/me",
        "/api/v1/auth/change-password",
        "/api/v1/auth/logout",
    }:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="password_change_required")
    return user


def lock_user(db: Session, user_id) -> User | None:
    """Lock one user's auth-state row first and return fresh committed state.

    Login, reset-password and admin user updates already take the same
    ``users`` row lock.  Refresh, logout, logout-all, change-password and
    terminal launch use this helper so every mutation that can change a
    user's authentication state is serialized per account before it touches
    refresh tokens / AuthSessions.  The lock is what makes the 15-second
    grace period, full revocation and epoch bump atomic.
    """

    return db.get(User, user_id, with_for_update=True, populate_existing=True)


def get_active_auth_session(
    db: Session,
    user_id,
    jti: str,
    *,
    now: datetime | None = None,
) -> AuthSession | None:
    """Return an unrevoked, unexpired AuthSession for this user and jti."""

    current = now or datetime.now(timezone.utc)
    return (
        db.query(AuthSession)
        .filter(
            AuthSession.jti == str(jti),
            AuthSession.user_id == user_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > current,
        )
        .first()
    )


def require_roles(*allowed: str):
    def dependency(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
        roles = set(user_roles(db, user.id))
        if not roles.intersection(allowed):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden")
        return user

    return dependency


def current_role_set(db: Session, user_id) -> set[str]:
    return set(user_roles(db, user_id))
