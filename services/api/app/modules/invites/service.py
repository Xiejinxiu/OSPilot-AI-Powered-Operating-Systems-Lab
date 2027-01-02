"""Course invitation status and response helpers."""

from datetime import datetime

from ...models import CourseInvite
from ...shared.time import as_utc

INVITE_ACTIVE = "active"
INVITE_REVOKED = "revoked"
INVITE_EXPIRED = "expired"
INVITE_EXHAUSTED = "exhausted"


def invite_status(invite: CourseInvite, now: datetime) -> str:
    if invite.revoked_at is not None:
        return INVITE_REVOKED
    if as_utc(invite.expires_at) <= now:
        return INVITE_EXPIRED
    if (invite.used_count or 0) >= (invite.max_uses or 0):
        return INVITE_EXHAUSTED
    return INVITE_ACTIVE


def invite_view(
    invite: CourseInvite,
    now: datetime,
    *,
    created_by_name: str | None = None,
) -> dict:
    return {
        "id": str(invite.id),
        "courseId": str(invite.course_id),
        "createdByName": created_by_name,
        "createdAt": invite.created_at,
        "expiresAt": invite.expires_at,
        "maxUses": invite.max_uses,
        "usedCount": invite.used_count,
        "lastUsedAt": invite.last_used_at,
        "revokedAt": invite.revoked_at,
        "status": invite_status(invite, now),
    }


def invite_public_view(invite: CourseInvite, course, now: datetime, created_by_name: str | None) -> dict:
    return {
        "valid": True,
        "course": {
            "id": str(course.id),
            "code": course.code,
            "title": course.title,
            "term": course.term,
        },
        "createdByName": created_by_name,
        "expiresAt": invite.expires_at,
        "maxUses": invite.max_uses,
        "usedCount": invite.used_count,
        "remainingUses": max(0, (invite.max_uses or 0) - (invite.used_count or 0)),
    }
