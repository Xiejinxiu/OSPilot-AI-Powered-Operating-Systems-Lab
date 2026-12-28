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
    DUMMY_PASSWORD_HASH,
    current_role_set,
    decode_jwt,
    get_active_auth_session,
    get_current_user,
    get_db,
    hash_password,
    hash_token,
    lock_user,
    require_roles,
    require_trusted_browser_origin,
    user_roles,
    verify_password,
)
from ...shared.audit import audit
from ...shared.time import as_utc, now_utc
from ..courses.service import courses_for_user
from ..sessions.service import disconnect_auth_session_websockets, terminate_user_sessions
from .schemas import ChangePasswordRequest, LoginRequest
from .service import (
    bump_session_epoch,
    issue_access_session,
    issue_refresh_token,
    lock_refresh_token_by_id,
    reissue_access_for_active_session,
    resolve_grace_rotation,
    resolve_refresh_chain,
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
    # Serialize failure-counter updates for one account.  Without the row lock
    # concurrent failed logins can lose increments under READ COMMITTED.
    user = db.query(User).filter(User.username == payload.username).with_for_update().first()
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
    # Verify against a dummy Argon2id hash for unknown usernames so login does
    # not reveal account existence through a much faster failure path.
    password_hash = user.password_hash if user is not None else DUMMY_PASSWORD_HASH
    password_ok = verify_password(payload.password, password_hash)
    if user is None or not user.is_active or not password_ok:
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
    audit(
        db,
        user.id,
        "auth.login",
        "user",
        str(user.id),
        after={"roles": sorted(roles)},
    )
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
    # Serialize all auth-state transitions for the owning user before locking
    # the refresh row itself.  Without the user-level lock, logout /
    # logout-all / change-password racing a rotation can miss the successor
    # token that the rotation inserts (it is not visible to a statement whose
    # snapshot started before the rotation committed).  Lock order is
    # User -> RefreshToken -> AuthSession.
    hint = (
        db.query(RefreshToken)
        .filter(RefreshToken.token_hash == hash_token(raw))
        .first()
    )
    if hint is None:
        raise HTTPException(status_code=401, detail="refresh token invalid")
    user = lock_user(db, hint.user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="user inactive")
    # Re-read the refresh row only after we hold the user lock.  Any rotation
    # committed by the previous lock holder is now visible.
    token = lock_refresh_token_by_id(db, hint.id)
    if token is None or token.user_id != user.id:
        raise HTTPException(status_code=401, detail="refresh token invalid")
    now = now_utc()
    if token.revoked_at is not None:
        resolved = (
            resolve_grace_rotation(db, token, raw, now)
            if user.is_active
            else None
        )
        if resolved is not None:
            # A parallel request already rotated this token.  Return the same
            # successor cookie and reuse the access session created by the
            # winning request instead of growing AuthSession rows on every
            # grace-window retry.
            successor, successor_raw = resolved
            roles = user_roles(db, user.id)
            access = reissue_access_for_active_session(db, user, successor.id, roles, now)
            if access is not None:
                audit(
                    db,
                    user.id,
                    "auth.refresh_concurrent",
                    "user",
                    str(user.id),
                    after={
                        "graceSeconds": settings.refresh_reuse_grace_seconds,
                        "successorTokenId": str(successor.id),
                    },
                )
                db.commit()
                set_refresh_cookie(response, successor_raw)
                return {
                    "accessToken": access,
                    "tokenType": "bearer",
                    "user": user_public(user, roles),
                }
        revoke_all_refresh_tokens(db, token.user_id)
        revoke_all_auth_sessions(db, token.user_id)
        audit(
            db,
            token.user_id,
            "auth.refresh_reused",
            "user",
            str(token.user_id),
            after={"scope": "all"},
            result="denied",
        )
        terminate_user_sessions(db, token.user_id)
        bump_session_epoch(user)
        db.commit()
        raise HTTPException(status_code=401, detail="refresh token reused")
    if as_utc(token.expires_at) <= now:
        token.revoked_at = now
        db.commit()
        raise HTTPException(status_code=401, detail="refresh token expired")
    if not user.is_active:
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


def _payload_user_id(payload: dict) -> uuid.UUID | None:
    subject = payload.get("sub")
    if not subject:
        return None
    try:
        return uuid.UUID(str(subject))
    except (TypeError, ValueError):
        return None


def _auth_jtis_for_refresh(db: Session, refresh_token_id: uuid.UUID) -> list[str]:
    try:
        rows = (
            db.query(AuthSession.jti)
            .filter(AuthSession.refresh_token_id == refresh_token_id)
            .all()
        )
    except Exception:
        return []
    return [str(row[0]) for row in rows]


def _reject_mismatched_credentials(
    cookie_user_id: uuid.UUID | None, bearer_user_id: uuid.UUID | None
) -> None:
    if (
        cookie_user_id is not None
        and bearer_user_id is not None
        and cookie_user_id != bearer_user_id
    ):
        raise HTTPException(status_code=401, detail="credential mismatch")


@router.post("/api/v1/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    """Log out the current browser session only.

    Other tabs/devices signed in with the same account stay active.  Use
    ``/auth/logout-all`` to revoke every session for the account.
    """
    require_trusted_browser_origin(request)
    raw = request.cookies.get(settings.refresh_cookie_name)
    token_hint = None
    if raw:
        token_hint = (
            db.query(RefreshToken)
            .filter(RefreshToken.token_hash == hash_token(raw))
            .first()
        )
    bearer_payload = _bearer_payload(request)
    bearer_user_id = _payload_user_id(bearer_payload) if bearer_payload else None
    cookie_user_id = token_hint.user_id if token_hint is not None else None
    _reject_mismatched_credentials(cookie_user_id, bearer_user_id)

    lock_user_id = cookie_user_id or bearer_user_id
    if lock_user_id is None:
        response.delete_cookie(settings.refresh_cookie_name, path="/api/v1/auth")
        return {"ok": True}
    user = lock_user(db, lock_user_id)
    if user is None:
        response.delete_cookie(settings.refresh_cookie_name, path="/api/v1/auth")
        return {"ok": True}

    now = now_utc()
    token = None
    if token_hint is not None and token_hint.user_id == user.id:
        token = lock_refresh_token_by_id(db, token_hint.id)
    bearer_session = None
    if bearer_user_id == user.id and user.is_active and bearer_payload:
        bearer_jti = bearer_payload.get("jti")
        if bearer_jti:
            bearer_session = get_active_auth_session(
                db, user.id, str(bearer_jti), now=now
            )

    audit_user_id = None
    auth_jtis: set[str] = set()
    if token is not None and token.user_id == user.id:
        # The browser may present the refresh token it had when logout was
        # clicked while a concurrent refresh has already moved the chain to a
        # successor.  Revoke the whole chain, not only the stale predecessor.
        _, chain = resolve_refresh_chain(db, token)
        for row in chain:
            if row.revoked_at is None:
                row.revoked_at = now
            auth_jtis.update(_auth_jtis_for_refresh(db, row.id))
            revoke_auth_sessions_for_refresh(db, row.id)
        audit_user_id = token.user_id
    if bearer_session is not None:
        auth_jtis.add(str(bearer_session.jti))
        if token is None and bearer_session.refresh_token_id is not None:
            # Bearer-only logout must not leave a usable refresh token behind.
            refresh = (
                db.query(RefreshToken)
                .filter(
                    RefreshToken.id == bearer_session.refresh_token_id,
                    RefreshToken.user_id == bearer_session.user_id,
                )
                .with_for_update()
                .populate_existing()
                .first()
            )
            if refresh is not None:
                _, chain = resolve_refresh_chain(db, refresh)
                for row in chain:
                    if row.revoked_at is None:
                        row.revoked_at = now
                    auth_jtis.update(_auth_jtis_for_refresh(db, row.id))
                    revoke_auth_sessions_for_refresh(db, row.id)
            else:
                db.query(AuthSession).filter(
                    AuthSession.id == bearer_session.id,
                    AuthSession.revoked_at.is_(None),
                ).update({AuthSession.revoked_at: now}, synchronize_session=False)
        else:
            db.query(AuthSession).filter(
                AuthSession.id == bearer_session.id,
                AuthSession.revoked_at.is_(None),
            ).update({AuthSession.revoked_at: now}, synchronize_session=False)
        audit_user_id = audit_user_id or bearer_session.user_id

    if audit_user_id is not None:
        audit(
            db,
            audit_user_id,
            "auth.logout",
            "user",
            str(audit_user_id),
            after={"scope": "current"},
        )
    # Always commit/close the transaction so the user-level lock is released
    # promptly, even when the stale credential carried no revocable session.
    db.commit()
    if audit_user_id is not None and auth_jtis:
        # Only sockets opened by the revoked AuthSession(s) are closed.  The
        # shared lab container itself remains available to other devices.
        disconnect_auth_session_websockets(db, audit_user_id, sorted(auth_jtis))
    response.delete_cookie(settings.refresh_cookie_name, path="/api/v1/auth")
    return {"ok": True}


@router.post("/api/v1/auth/logout-all")
def logout_all(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    """Revoke every refresh token and access session for the account."""
    require_trusted_browser_origin(request)
    raw = request.cookies.get(settings.refresh_cookie_name)
    token_hint = None
    if raw:
        token_hint = (
            db.query(RefreshToken)
            .filter(RefreshToken.token_hash == hash_token(raw))
            .first()
        )
    bearer_payload = _bearer_payload(request)
    bearer_user_id = _payload_user_id(bearer_payload) if bearer_payload else None
    cookie_user_id = token_hint.user_id if token_hint is not None else None
    _reject_mismatched_credentials(cookie_user_id, bearer_user_id)

    lock_user_id = cookie_user_id or bearer_user_id
    user = lock_user(db, lock_user_id) if lock_user_id is not None else None
    action_user = None
    if user is not None:
        now = now_utc()
        cookie_valid = False
        if token_hint is not None and token_hint.user_id == user.id and user.is_active:
            token = lock_refresh_token_by_id(db, token_hint.id)
            if token is not None and as_utc(token.expires_at) > now:
                # Accept the token currently at the end of the rotation chain.
                # This is what lets logout-all win against a refresh that
                # committed while this request was waiting for the user lock,
                # without treating arbitrary revoked/expired tokens as valid.
                tip, _ = resolve_refresh_chain(db, token)
                if tip.revoked_at is None and as_utc(tip.expires_at) > now:
                    cookie_valid = True
        bearer_valid = False
        if bearer_user_id == user.id and user.is_active and bearer_payload:
            bearer_jti = bearer_payload.get("jti")
            if bearer_jti:
                bearer_valid = (
                    get_active_auth_session(db, user.id, str(bearer_jti), now=now)
                    is not None
                )
        if cookie_valid or bearer_valid:
            action_user = user

    if action_user is not None:
        revoke_all_refresh_tokens(db, action_user.id)
        revoke_all_auth_sessions(db, action_user.id)
        stopped = terminate_user_sessions(db, action_user.id)
        bump_session_epoch(action_user)
        audit(
            db,
            action_user.id,
            "auth.logout_all",
            "user",
            str(action_user.id),
            after={"scope": "all", "stoppedSessions": stopped},
        )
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
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    # Serialize with refresh/logout/logout-all/admin updates.  The access
    # session validated by get_current_user may have been revoked while this
    # request waited for the lock (for example by a concurrent refresh
    # rotating the token), so re-check it under the lock before changing the
    # password.
    locked = lock_user(db, user.id)
    if locked is None or not locked.is_active:
        raise HTTPException(status_code=401, detail="user inactive")
    jti = getattr(request.state, "access_jti", None)
    if not jti or get_active_auth_session(db, locked.id, str(jti)) is None:
        raise HTTPException(status_code=401, detail="access session revoked")
    if not verify_password(payload.old_password, locked.password_hash):
        raise HTTPException(status_code=400, detail="old password incorrect")
    if not payload.new_password.strip():
        raise HTTPException(status_code=400, detail="new password must not be blank")
    if payload.new_password == payload.old_password:
        raise HTTPException(status_code=400, detail="new password must differ from the old password")
    locked.password_hash = hash_password(payload.new_password)
    locked.must_change_password = False
    locked.updated_at = now_utc()
    revoke_all_refresh_tokens(db, locked.id)
    revoke_all_auth_sessions(db, locked.id)
    terminate_user_sessions(db, locked.id)
    bump_session_epoch(locked)
    audit(db, locked.id, "user.password_changed", "user", str(locked.id))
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
