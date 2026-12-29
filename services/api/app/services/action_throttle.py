"""Server-side throttling for student workbench actions.

The workbench exposes two expensive interactions: running the public sample
(``/sessions/{id}/run``) and submitting for grading (``/submissions``).  The
frontend shows countdowns, but enforcement must live here so parallel tabs or
direct API calls cannot bypass it.

Cooldowns are derived from existing rows (``SessionProcess`` for run/compile
and ``Submission`` for submit) so no extra history table is needed.  In-flight
mutual exclusion uses ``action_locks`` for synchronous run/compile requests
and the active ``GradeRun`` states for submissions.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ActionLock, GradeRun, LabSession, SessionProcess, Submission
from ..shared.time import as_utc, iso, now_utc

settings = get_settings()

ACTIVE_RUN_STATES = ("queued", "preparing", "running")


def _retry_seconds(remaining: timedelta) -> int:
    seconds = remaining.total_seconds()
    if seconds <= 0:
        return 0
    return max(1, int(seconds + 0.999))


def _next_allowed(last_action_at: Optional[datetime], cooldown_seconds: int) -> Optional[datetime]:
    if last_action_at is None or cooldown_seconds <= 0:
        return None
    return as_utc(last_action_at) + timedelta(seconds=cooldown_seconds)


def check_cooldown(last_action_at: Optional[datetime], cooldown_seconds: int, action: str) -> None:
    """Raise HTTP 429 while ``last_action_at`` is inside the cooldown window."""
    next_allowed = _next_allowed(last_action_at, cooldown_seconds)
    if next_allowed is None:
        return
    now = now_utc()
    if next_allowed > now:
        remaining = next_allowed - now
        seconds = _retry_seconds(remaining)
        raise HTTPException(
            status_code=429,
            detail={
                "code": "RATE_LIMITED",
                "action": action,
                "retryAfterSeconds": seconds,
            },
            headers={"Retry-After": str(seconds)},
        )


def action_scope(session: LabSession) -> str:
    return f"session-run:{session.user_id}:{session.assignment_question_id}"


def acquire_action_lock(db: Session, scope_key: str, ttl_seconds: Optional[int] = None) -> Optional[str]:
    """Atomically take the scope lock; return a token, or None if already held."""
    ttl = settings.student_action_lock_seconds if ttl_seconds is None else ttl_seconds
    now = now_utc()
    token = uuid.uuid4().hex
    try:
        # Drop expired leases left behind by a crashed request before claiming.
        db.query(ActionLock).filter(
            ActionLock.scope_key == scope_key,
            ActionLock.expires_at <= now,
        ).delete(synchronize_session=False)
        db.add(ActionLock(scope_key=scope_key, token=token, expires_at=now + timedelta(seconds=ttl)))
        db.commit()
        return token
    except IntegrityError:
        db.rollback()
        return None


def release_action_lock(db: Session, scope_key: str, token: Optional[str]) -> None:
    if not token:
        return
    try:
        db.query(ActionLock).filter(
            ActionLock.scope_key == scope_key,
            ActionLock.token == token,
        ).delete(synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()


def action_in_progress(action: str) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail={
            "code": "ACTION_IN_PROGRESS",
            "action": action,
            "retryAfterSeconds": 1,
        },
        headers={"Retry-After": "1"},
    )


def latest_session_action_at(db: Session, session: LabSession) -> Optional[datetime]:
    """Most recent compile/run action for this student+question across sessions."""
    row = (
        db.query(SessionProcess.created_at)
        .join(LabSession, LabSession.id == SessionProcess.session_id)
        .filter(
            LabSession.user_id == session.user_id,
            LabSession.assignment_question_id == session.assignment_question_id,
            SessionProcess.kind.in_(("compile", "run")),
        )
        .order_by(SessionProcess.created_at.desc(), SessionProcess.id.desc())
        .first()
    )
    return row[0] if row else None


def session_run_state(db: Session, session: LabSession, staff: bool = False) -> dict:
    """Fields merged into session API responses so clients can render countdowns."""
    if staff:
        return {
            "runBusy": False,
            "nextRunAllowedAt": None,
            "runCooldownSeconds": 0,
        }
    now = now_utc()
    busy = (
        db.query(ActionLock.scope_key)
        .filter(ActionLock.scope_key == action_scope(session), ActionLock.expires_at > now)
        .first()
        is not None
    )
    next_allowed = _next_allowed(
        latest_session_action_at(db, session), settings.student_run_cooldown_seconds
    )
    return {
        "runBusy": busy,
        "nextRunAllowedAt": iso(next_allowed) if next_allowed and next_allowed > now else None,
        "runCooldownSeconds": settings.student_run_cooldown_seconds,
    }


def latest_submission_at(db: Session, user_id: uuid.UUID, aq_id: uuid.UUID) -> Optional[datetime]:
    row = (
        db.query(Submission.created_at)
        .filter(
            Submission.user_id == user_id,
            Submission.assignment_question_id == aq_id,
        )
        .order_by(Submission.created_at.desc(), Submission.id.desc())
        .first()
    )
    return row[0] if row else None


def active_submission_runs(db: Session, user_id: uuid.UUID, aq_id: uuid.UUID) -> list[GradeRun]:
    """Queued/preparing/running grade runs for one student's question."""
    return (
        db.query(GradeRun)
        .join(Submission, Submission.id == GradeRun.submission_id)
        .filter(
            Submission.user_id == user_id,
            Submission.assignment_question_id == aq_id,
            GradeRun.status.in_(ACTIVE_RUN_STATES),
        )
        .order_by(GradeRun.queued_at.desc(), GradeRun.id.desc())
        .all()
    )


def submit_state(db: Session, user_id: uuid.UUID, aq_id: uuid.UUID, staff: bool = False) -> dict:
    """Cooldown + in-flight summary for the submit button of one question."""
    if staff:
        return {
            "nextSubmitAllowedAt": None,
            "activeRunId": None,
            "submitCooldownSeconds": 0,
            "maxInFlight": settings.student_submit_max_in_flight,
        }
    now = now_utc()
    active = active_submission_runs(db, user_id, aq_id)
    next_allowed = _next_allowed(
        latest_submission_at(db, user_id, aq_id), settings.student_submit_cooldown_seconds
    )
    return {
        "nextSubmitAllowedAt": iso(next_allowed) if next_allowed and next_allowed > now else None,
        "activeRunId": str(active[0].id) if active else None,
        "submitCooldownSeconds": settings.student_submit_cooldown_seconds,
        "maxInFlight": settings.student_submit_max_in_flight,
    }
