"""HTTP routes for authentication and account self-service."""

import secrets
import uuid
from datetime import timedelta

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import AuthSession, Enrollment, RefreshToken, User
from ...security import (
    current_role_set,
    decode_jwt,
    get_current_user,
    get_db,
    hash_password,
    hash_token,
    require_roles,
    require_trusted_browser_origin,
    user_roles,
    verify_password,
)
from ...shared.audit import audit
from ...shared.time import as_utc, now_utc
from ..courses.service import courses_for_user
from ..sessions.service import terminate_user_sessions
from .schemas import ChangePasswordRequest, LoginRequest
from .service import (
    bearer_user_id,
    bump_session_epoch,
    issue_access_session,
    issue_refresh_token,
    resolve_grace_rotation,
    revoke_all_auth_sessions,
    revoke_all_refresh_tokens,
    revoke_auth_sessions_for_refresh,
    rotate_refresh_token,
    set_refresh_cookie,
    user_public,
)

settings = get_settings()

router = APIRouter()


@router.post("/api/v1/auth/login")
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    require_trusted_browser_origin(request)
    user = db.query(User).filter(User.username == payload.username).first()
    now = now_utc()
    if user is not None and user.locked_until is not None and as_utc(user.locked_until) > now:
        remaining = (as_utc(user.locked_until) - now).total_seconds()
        retry_after = max(1, int(remaining + 0.999))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many failed attempts",
            headers={"Retry-After": str(retry_after)},
        )
    if user is not None and user.locked_until is not None and as_utc(user.locked_until) <= now:
        user.locked_until = None
        user.failed_login_count = 0
    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        if user is not None:
            user.failed_login_count = (user.failed_login_count or 0) + 1
            locked = user.failed_login_count >= settings.login_max_failures
            if locked:
                user.locked_until = now + timedelta(minutes=settings.login_lock_minutes)
            audit(
                db,
                user.id,
                "auth.login_failed",
                "user",
                str(user.id),
                after={"failedLoginCount": user.failed_login_count, "locked": locked},
                result="denied",
            )
            db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")
    if user.failed_login_count or user.locked_until is not None:
        user.failed_login_count = 0
        user.locked_until = None
    roles = user_roles(db, user.id)
    refresh, refresh_row = issue_refresh_token(db, user)
    access = issue_access_session(db, user, roles, refresh_row.id)
    db.commit()
    set_refresh_cookie(response, refresh)
    return {
        "accessToken": access,
        "tokenType": "bearer",
        "user": user_public(user, roles),
    }


@router.post("/api/v1/auth/refresh")
def refresh(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    require_trusted_browser_origin(request)
    raw = request.cookies.get(settings.refresh_cookie_name)
    if not raw:
        raise HTTPException(status_code=401, detail="refresh token missing")
    # Lock the refresh row so two concurrent rotations cannot both observe it
    # as unrevoked.
    token = (
        db.query(RefreshToken)
        .filter(RefreshToken.token_hash == hash_token(raw))
        .with_for_update()
        .first()
    )
    if token is None:
        raise HTTPException(status_code=401, detail="refresh token invalid")
    now = now_utc()
    if token.revoked_at is not None:
        user = db.get(User, token.user_id)
        resolved = (
            resolve_grace_rotation(db, token, raw, now)
            if user is not None and user.is_active
            else None
        )
        if resolved is not None and user is not None:
            # A parallel request already rotated this token.  Return the same
            # successor cookie and mint another access session for the child;
            # the strict reuse branch must not kill the fresh successor.
            successor, successor_raw = resolved
            roles = user_roles(db, user.id)
            access = issue_access_session(db, user, roles, successor.id)
            db.commit()
            set_refresh_cookie(response, successor_raw)
            return {
                "accessToken": access,
                "tokenType": "bearer",
                "user": user_public(user, roles),
            }
        revoke_all_refresh_tokens(db, token.user_id)
        revoke_all_auth_sessions(db, token.user_id)
        terminate_user_sessions(db, token.user_id)
        bump_session_epoch(db.get(User, token.user_id))
        db.commit()
        raise HTTPException(status_code=401, detail="refresh token reused")
    if as_utc(token.expires_at) <= now:
        token.revoked_at = now
        db.commit()
        raise HTTPException(status_code=401, detail="refresh token expired")
    user = db.get(User, token.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="user inactive")
    new_raw, new_row = rotate_refresh_token(db, user, token, raw)
    roles = user_roles(db, user.id)
    access = issue_access_session(db, user, roles, new_row.id)
    db.commit()
    set_refresh_cookie(response, new_raw)
    return {
        "accessToken": access,
        "tokenType": "bearer",
        "user": user_public(user, roles),
    }


def _bearer_payload(request: Request) -> dict:
    value = request.headers.get("authorization", "")
    if not value.lower().startswith("bearer "):
        return {}
    try:
        payload = decode_jwt(value.split(" ", 1)[1])
    except HTTPException:
        return {}
    return payload if payload.get("type") == "access" else {}


@router.post("/api/v1/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    """Log out the current browser session only.

    Other tabs/devices signed in with the same account stay active.  Use
    ``/auth/logout-all`` to revoke every session for the account.
    """
    require_trusted_browser_origin(request)
    raw = request.cookies.get(settings.refresh_cookie_name)
    changed = False
    if raw:
        token = (
            db.query(RefreshToken)
            .filter(RefreshToken.token_hash == hash_token(raw))
            .with_for_update()
            .first()
        )
        if token:
            if token.revoked_at is None:
                token.revoked_at = now_utc()
            revoke_auth_sessions_for_refresh(db, token.id)
            changed = True
    payload = _bearer_payload(request)
    jti = payload.get("jti")
    if jti:
        db.query(AuthSession).filter(
            AuthSession.jti == str(jti), AuthSession.revoked_at.is_(None)
        ).update({AuthSession.revoked_at: now_utc()}, synchronize_session=False)
        changed = True
    if changed:
        db.commit()
    response.delete_cookie(settings.refresh_cookie_name, path="/api/v1/auth")
    return {"ok": True}


@router.post("/api/v1/auth/logout-all")
def logout_all(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    """Revoke every refresh token and access session for the account."""
    require_trusted_browser_origin(request)
    raw = request.cookies.get(settings.refresh_cookie_name)
    user_id: uuid.UUID | None = None
    if raw:
        token = (
            db.query(RefreshToken)
            .filter(RefreshToken.token_hash == hash_token(raw))
            .with_for_update()
            .first()
        )
        if token is not None:
            owner = db.get(User, token.user_id)
            if (
                token.revoked_at is None
                and as_utc(token.expires_at) > now_utc()
                and owner is not None
                and owner.is_active
            ):
                user_id = token.user_id
    if user_id is None:
        id_text = bearer_user_id(request, db)
        if id_text:
            try:
                user_id = uuid.UUID(str(id_text))
            except ValueError:
                user_id = None
    if user_id is not None:
        revoke_all_refresh_tokens(db, user_id)
        revoke_all_auth_sessions(db, user_id)
        terminate_user_sessions(db, user_id)
        user = db.get(User, user_id)
        if user is not None:
            bump_session_epoch(user)
    db.commit()
    response.delete_cookie(settings.refresh_cookie_name, path="/api/v1/auth")
    return {"ok": True}


@router.get("/api/v1/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return {
        "user": user_public(user, user_roles(db, user.id)),
        "courses": courses_for_user(db, user),
    }


@router.post("/api/v1/auth/change-password")
def change_password(
    payload: ChangePasswordRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if not verify_password(payload.old_password, user.password_hash):
        raise HTTPException(status_code=400, detail="old password incorrect")
    user.password_hash = hash_password(payload.new_password)
    user.must_change_password = False
    user.updated_at = now_utc()
    revoke_all_refresh_tokens(db, user.id)
    revoke_all_auth_sessions(db, user.id)
    terminate_user_sessions(db, user.id)
    bump_session_epoch(user)
    db.commit()
    return {"ok": True, "reloginRequired": True}


@router.post("/api/v1/users/{user_id}/reset-password")
def reset_user_password(
    user_id: uuid.UUID,
    actor: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    target = db.query(User).filter(User.id == user_id).with_for_update().first()
    if target is None:
        raise HTTPException(status_code=404, detail="user not found")
    actor_roles = current_role_set(db, actor.id)
    if "admin" not in actor_roles:
        if "teacher" not in actor_roles:
            raise HTTPException(status_code=403, detail="forbidden")
        target_roles = set(user_roles(db, target.id))
        if target_roles - {"student"} or not target_roles:
            raise HTTPException(status_code=403, detail="teachers may reset students only")
        teacher_courses = {
            row[0]
            for row in db.query(Enrollment.course_id)
            .filter(Enrollment.user_id == actor.id, Enrollment.role == "teacher")
            .all()
        }
        shared = None
        if teacher_courses:
            shared = (
                db.query(Enrollment.id)
                .filter(
                    Enrollment.user_id == target.id,
                    Enrollment.role == "student",
                    Enrollment.course_id.in_(teacher_courses),
                )
                .first()
            )
        if shared is None:
            raise HTTPException(status_code=403, detail="student is not in the teacher's course")
    temporary_password = secrets.token_urlsafe(18)
    previous_must_change = bool(target.must_change_password)
    target.password_hash = hash_password(temporary_password)
    target.must_change_password = True
    target.failed_login_count = 0
    target.locked_until = None
    target.updated_at = now_utc()
    revoke_all_refresh_tokens(db, target.id)
    revoke_all_auth_sessions(db, target.id)
    terminate_user_sessions(db, target.id)
    bump_session_epoch(target)
    audit(
        db,
        actor.id,
        "user.password_reset",
        "user",
        str(target.id),
        before={"mustChangePassword": previous_must_change},
        after={"temporaryPasswordIssued": True, "sessionsRevoked": True},
    )
    db.commit()
    return {
        "ok": True,
        "userId": str(target.id),
        "username": target.username,
        "temporaryPassword": temporary_password,
        "mustChangePassword": True,
    }
