"""HTTP routes for course invitation links."""

import secrets
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import Course, CourseInvite, CourseInviteUse, Enrollment, User
from ...security import (
    current_role_set,
    get_current_user,
    get_db,
    hash_token,
    lock_user,
    require_roles,
    user_roles,
)
from ...shared.audit import audit
from ...shared.time import as_utc, now_utc
from ..courses.service import (
    COURSE_ROLE_STUDENT,
    COURSE_STATUS_ACTIVE,
    is_course_teacher,
)
from .schemas import CreateInviteRequest, InviteTokenRequest
from .service import (
    INVITE_ACTIVE,
    invite_public_view,
    invite_status,
    invite_view,
)

settings = get_settings()
router = APIRouter()


def _get_course(db: Session, course_id: uuid.UUID) -> Course:
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    return course


def _require_invite_manager(db: Session, actor: User, course: Course) -> None:
    roles = current_role_set(db, actor.id)
    if "admin" not in roles and not is_course_teacher(db, actor.id, course.id):
        raise HTTPException(status_code=403, detail="course invite access denied")


def _creator_name(db: Session, user_id: uuid.UUID | None) -> str | None:
    if user_id is None:
        return None
    user = db.get(User, user_id)
    if user is None:
        return None
    return user.display_name or user.username


@router.post("/api/v1/courses/{course_id}/invites", status_code=201)
def create_invite(
    course_id: uuid.UUID,
    payload: CreateInviteRequest,
    actor: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    course = _get_course(db, course_id)
    _require_invite_manager(db, actor, course)
    if course.status != COURSE_STATUS_ACTIVE:
        raise HTTPException(status_code=409, detail="course_not_active")
    now = now_utc()
    raw_token = secrets.token_urlsafe(32)
    invite = CourseInvite(
        course_id=course.id,
        token_hash=hash_token(raw_token),
        created_by=actor.id,
        expires_at=now + timedelta(days=payload.expires_in_days),
        max_uses=payload.max_uses,
        used_count=0,
    )
    db.add(invite)
    db.flush()
    audit(
        db,
        actor.id,
        "course.invite.create",
        "course_invite",
        str(invite.id),
        course.id,
        after={
            "expiresAt": invite.expires_at.isoformat(),
            "maxUses": invite.max_uses,
        },
    )
    db.commit()
    result = invite_view(invite, now, created_by_name=actor.display_name or actor.username)
    result["inviteUrl"] = f"{settings.public_origin.rstrip('/')}/join#{raw_token}"
    return result


@router.get("/api/v1/courses/{course_id}/invites")
def list_invites(
    course_id: uuid.UUID,
    actor: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    course = _get_course(db, course_id)
    _require_invite_manager(db, actor, course)
    now = now_utc()
    rows = (
        db.query(CourseInvite, User)
        .outerjoin(User, User.id == CourseInvite.created_by)
        .filter(CourseInvite.course_id == course.id)
        .order_by(CourseInvite.created_at.desc(), CourseInvite.id.desc())
        .all()
    )
    return [
        invite_view(
            invite,
            now,
            created_by_name=(user.display_name or user.username) if user is not None else None,
        )
        for invite, user in rows
    ]


@router.post("/api/v1/courses/{course_id}/invites/{invite_id}/revoke")
def revoke_invite(
    course_id: uuid.UUID,
    invite_id: uuid.UUID,
    actor: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    course = _get_course(db, course_id)
    _require_invite_manager(db, actor, course)
    invite = (
        db.query(CourseInvite)
        .filter(CourseInvite.id == invite_id, CourseInvite.course_id == course.id)
        .with_for_update()
        .first()
    )
    if invite is None:
        raise HTTPException(status_code=404, detail="invite not found")
    if invite.revoked_at is None:
        invite.revoked_at = now_utc()
        invite.revoked_by = actor.id
        audit(
            db,
            actor.id,
            "course.invite.revoke",
            "course_invite",
            str(invite.id),
            course.id,
        )
        db.commit()
    return invite_view(invite, now_utc(), created_by_name=actor.display_name or actor.username)


def _find_invite_by_token(db: Session, token: str, *, lock: bool = False) -> CourseInvite | None:
    query = db.query(CourseInvite).filter(CourseInvite.token_hash == hash_token(token))
    if lock:
        query = query.with_for_update()
    return query.first()


def _reject_invite(invite: CourseInvite | None, course: Course | None, now) -> str | None:
    if invite is None or course is None:
        return "invalid"
    status_value = invite_status(invite, now)
    if status_value != INVITE_ACTIVE:
        return status_value
    if course.status != COURSE_STATUS_ACTIVE:
        return "course_not_active"
    return None


@router.post("/api/v1/invites/preview")
def preview_invite(payload: InviteTokenRequest, db: Session = Depends(get_db)) -> dict:
    now = now_utc()
    invite = _find_invite_by_token(db, payload.token)
    course = db.get(Course, invite.course_id) if invite is not None else None
    reason = _reject_invite(invite, course, now)
    if reason is not None:
        return {"valid": False, "reason": reason}
    return invite_public_view(
        invite,
        course,
        now,
        _creator_name(db, invite.created_by),
    )


@router.post("/api/v1/invites/accept")
def accept_invite(
    payload: InviteTokenRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    now = now_utc()
    invite = _find_invite_by_token(db, payload.token, lock=True)
    if invite is None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="invite_invalid")
    if invite.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="invite_revoked")
    if as_utc(invite.expires_at) <= now:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="invite_expired")
    if (invite.used_count or 0) >= (invite.max_uses or 0):
        raise HTTPException(status_code=409, detail="invite_exhausted")

    course = (
        db.query(Course)
        .filter(Course.id == invite.course_id)
        .with_for_update()
        .first()
    )
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    if course.status != COURSE_STATUS_ACTIVE:
        raise HTTPException(status_code=409, detail="course_not_active")

    locked = lock_user(db, user.id)
    if locked is None or not locked.is_active:
        raise HTTPException(status_code=401, detail="user inactive")
    if set(user_roles(db, locked.id)) != {"student"}:
        raise HTTPException(status_code=403, detail="account_not_student")

    enrollment = (
        db.query(Enrollment)
        .filter(Enrollment.course_id == course.id, Enrollment.user_id == locked.id)
        .with_for_update()
        .first()
    )
    if enrollment is not None:
        if enrollment.role == COURSE_ROLE_STUDENT:
            db.commit()
            return {
                "ok": True,
                "alreadyEnrolled": True,
                "course": {
                    "id": str(course.id),
                    "code": course.code,
                    "title": course.title,
                },
            }
        raise HTTPException(status_code=409, detail="enrollment_conflict")

    db.add(Enrollment(course_id=course.id, user_id=locked.id, role=COURSE_ROLE_STUDENT))
    invite.used_count = (invite.used_count or 0) + 1
    invite.last_used_at = now
    db.add(CourseInviteUse(invite_id=invite.id, user_id=locked.id))
    db.flush()
    audit(
        db,
        locked.id,
        "course.invite.accept",
        "course_invite",
        str(invite.id),
        course.id,
        after={"userId": str(locked.id), "courseRole": COURSE_ROLE_STUDENT},
    )
    db.commit()
    return {
        "ok": True,
        "alreadyEnrolled": False,
        "course": {
            "id": str(course.id),
            "code": course.code,
            "title": course.title,
        },
    }
