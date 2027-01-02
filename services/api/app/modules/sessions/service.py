"""Lab-session lifecycle: launch/resume, ticket issuing, teardown."""

import secrets
import uuid
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...config import get_settings
from ...env_profiles import resolve_profile_snapshot, selected_image
from ...infrastructure.agent_client import (
    create_sandbox,
    delete_sandbox,
    disconnect_sandbox,
    stop_sandbox,
)
from ...models import (
    Assignment,
    AssignmentQuestion,
    AssignmentQuestionVersion,
    LabSession,
    NodeFence,
    QuestionVersion,
    SandboxInstance,
    User,
    Workspace,
)
from ...security import current_role_set, get_active_auth_session, hash_token, lock_user
from ...services.action_throttle import session_run_state
from ...services.node_scheduler import release_workspace_node, reserve_workspace_node
from ...shared.audit import audit
from ...shared.time import iso, now_utc
from ...state_rules import effective_gdb_requested
from ..assignments.rules import check_assignment_open
from .constants import ACTIVE_SESSION_STATES
from .rules import clear_terminal_ticket

settings = get_settings()


def record_workspace_snapshot_usage(
    db: Session, workspace_id: uuid.UUID, snapshot_size: int
) -> None:
    """Raise the workspace usage high-water mark in the caller's transaction.

    The row lock serializes submissions for the same workspace. Refreshing the
    locked row is required so a waiter cannot overwrite a larger usage written
    by the transaction that held the lock before it. Nothing is committed here.
    """

    workspace = (
        db.query(Workspace)
        .filter(Workspace.id == workspace_id)
        .with_for_update()
        .populate_existing()
        .first()
    )
    if workspace is None:
        return
    workspace.used_bytes = max(int(workspace.used_bytes or 0), int(snapshot_size))


def issue_terminal_ticket(db: Session, session: LabSession, auth_jti: str) -> str:
    if not auth_jti:
        raise ValueError("auth_jti is required")
    user = db.get(User, session.user_id)
    epoch = int(user.session_epoch or 0) if user is not None else 0
    token = f"{epoch}.{auth_jti}.{secrets.token_urlsafe(32)}"
    session.terminal_ticket_hash = hash_token(token)
    session.terminal_ticket_expires_at = now_utc() + timedelta(seconds=60)
    session.terminal_ticket_consumed_at = None
    session.updated_at = now_utc()
    return token


def terminal_url(session_id: uuid.UUID, ticket: str) -> str:
    return f"/api/v1/terminal/enter?sessionId={session_id}&ticket={ticket}"


def session_view(session: LabSession, ticket: str | None = None) -> dict:
    data = {
        "id": str(session.id),
        "assignmentQuestionId": str(session.assignment_question_id),
        "assignmentQuestionVersionId": str(session.assignment_question_version_id),
        "generation": session.generation,
        "mode": session.mode,
        "gdbEnabled": session.gdb_enabled,
        "status": session.status,
        "nodeId": session.node_id,
        "createdAt": iso(session.created_at),
        "updatedAt": iso(session.updated_at),
    }
    if ticket:
        data["terminalUrl"] = terminal_url(session.id, ticket)
    return data


def _session_view_with_throttle(db: Session, session: LabSession, user: User, ticket: str | None = None) -> dict:
    data = session_view(session, ticket)
    staff = bool(current_role_set(db, user.id) & {"teacher", "admin"})
    data.update(session_run_state(db, session, staff=staff))
    return data


def terminate_user_sessions(db: Session, user_id: uuid.UUID) -> int:
    """Stop live containers so existing terminal/IDE websockets cannot survive logout."""
    try:
        sessions = (
            db.query(LabSession)
            .filter(LabSession.user_id == user_id, LabSession.status.in_(ACTIVE_SESSION_STATES))
            .all()
        )
    except AttributeError:
        return 0
    now = now_utc()
    stopped = 0
    stopped_ids = set()
    for session in sessions:
        stop_ok = False
        try:
            stop_sandbox(str(session.id), node_id=session.node_id or "A")
            stopped += 1
            stop_ok = True
        except Exception:
            # Authentication is still revoked by the caller.  Leave the DB
            # status untouched so the reaper can retry instead of claiming the
            # container was terminated when it may still be running.
            pass
        try:
            # Even if stopping the container failed, close the proxy sockets
            # that belong to this session instead of only relying on Docker.
            disconnect_sandbox(str(session.id), node_id=session.node_id or "A")
        except Exception:
            pass
        if stop_ok:
            session.status = "terminated"
            session.updated_at = now
            stopped_ids.add(session.id)
        clear_terminal_ticket(session)
    try:
        instances = db.query(SandboxInstance).filter(SandboxInstance.session_id.in_([s.id for s in sessions])).all()
    except AttributeError:
        instances = []
    for instance in instances:
        if instance.session_id in stopped_ids:
            instance.status = "stopped"
            instance.updated_at = now
    return stopped


def disconnect_auth_session_websockets(
    db: Session, user_id: uuid.UUID, auth_jtis: list[str]
) -> int:
    """Close active terminal/IDE proxy sockets for specific AuthSessions.

    Closing a browser login session should not stop the shared lab container,
    but it must terminate sockets that were opened by that AuthSession.
    Agent calls are best-effort; after the AuthSession is revoked, Nginx's
    terminal auth also rejects new handshakes for this jti.
    """
    jtis = {str(jti) for jti in auth_jtis if jti}
    if not jtis:
        return 0
    try:
        sessions = (
            db.query(LabSession)
            .filter(
                LabSession.user_id == user_id,
                LabSession.status.in_(ACTIVE_SESSION_STATES),
            )
            .all()
        )
    except Exception:
        return 0
    closed = 0
    for session in sessions:
        node_id = session.node_id or "A"
        for jti in jtis:
            try:
                result = disconnect_sandbox(str(session.id), node_id=node_id, auth_jti=jti)
                if isinstance(result, dict):
                    closed += int(result.get("closed", 0) or 0)
            except Exception:
                pass
    return closed


def launch_or_resume_session(
    db: Session,
    user: User,
    aq: AssignmentQuestion,
    aqv: AssignmentQuestionVersion,
    a: Assignment,
    mode: str,
    gdb: bool,
    *,
    auth_jti: str,
) -> dict:
    if mode not in ("terminal", "ide"):
        raise HTTPException(status_code=400, detail="invalid mode")
    question_version = db.get(QuestionVersion, aqv.question_version_id)
    profile = resolve_profile_snapshot(
        db,
        question_version.env_profile if question_version else "",
        question_version.env_profile_snapshot if question_version else None,
    )
    terminal_image = selected_image(profile, "terminalImage", "")
    ide_image = selected_image(profile, "ideImage", "")
    gdb = effective_gdb_requested(gdb, bool(question_version and question_version.gdb_required))
    # Serialize session creation per user; the partial unique index in the
    # database is the final guard against two active sessions for one
    # user/assignment-question combination.
    locked_user = lock_user(db, user.id)
    if locked_user is None or not locked_user.is_active:
        raise HTTPException(status_code=401, detail="user inactive")
    # get_current_user validated the access session before this request queued
    # for the user lock.  A concurrent logout-all / logout / refresh /
    # password change may have committed while we waited, so re-check the
    # binding AuthSession under the lock before creating or resuming a sandbox.
    if get_active_auth_session(db, locked_user.id, auth_jti, now=now_utc()) is None:
        raise HTTPException(status_code=401, detail="access session revoked")
    user = locked_user
    session = (
        db.query(LabSession)
        .filter(
            LabSession.user_id == user.id,
            LabSession.assignment_question_id == aq.id,
            LabSession.status.in_(ACTIVE_SESSION_STATES),
        )
        .order_by(LabSession.created_at.desc())
        .first()
    )
    if session and session.status == "creating":
        raise HTTPException(status_code=409, detail="session is creating")
    check_assignment_open(a, allow_closed=bool(session))
    was_stopped = bool(session and session.status == "stopped")
    workspace = db.query(Workspace).filter(
        Workspace.user_id == user.id, Workspace.assignment_question_id == aq.id
    ).first()
    reserved_node = None
    if session is not None:
        node_id = session.node_id or "A"
    elif workspace is not None:
        node_id = workspace.node_id or "A"
    else:
        node_id = reserve_workspace_node(db, mode)
        reserved_node = node_id
    try:
        fence = db.get(NodeFence, node_id)
        if fence is not None and fence.fenced:
            raise HTTPException(status_code=503, detail="node fenced")
        if workspace is None:
            workspace = Workspace(
                user_id=user.id,
                course_id=a.course_id,
                node_id=node_id,
                assignment_question_id=aq.id,
                quota_bytes=settings.session_default_quota_bytes,
            )
            db.add(workspace)
            db.flush()
        elif not workspace.node_id:
            workspace.node_id = node_id
            db.flush()
        if session and session.status in ("ready", "idle") and session.mode == mode and session.gdb_enabled == gdb:
            ticket = issue_terminal_ticket(db, session, auth_jti)
            db.commit()
            return _session_view_with_throttle(db, session, user, ticket)
        if session:
            delete_sandbox(str(session.id), node_id=session.node_id or "A")
            session.generation += 1
            session.mode = mode
            session.gdb_enabled = gdb
            session.assignment_question_version_id = aqv.id
            session.question_version_id = aqv.question_version_id
            session.status = "creating"
            session.updated_at = now_utc()
            db.flush()
        else:
            session = LabSession(
                user_id=user.id,
                course_id=a.course_id,
                assignment_id=a.id,
                assignment_question_id=aq.id,
                assignment_question_version_id=aqv.id,
                question_version_id=aqv.question_version_id,
                workspace_id=workspace.id,
                generation=1,
                params_seed=secrets.token_urlsafe(16),
                mode=mode,
                gdb_enabled=gdb,
                status="creating",
                node_id=node_id,
            )
            db.add(session)
            db.flush()
        try:
            created = create_sandbox(
                {
                    "session_id": str(session.id),
                    "user_id": str(user.id),
                    "assignment_question_id": str(aq.id),
                    "question_version_id": str(aqv.question_version_id),
                    "mode": mode,
                    "gdb": gdb,
                    "terminal_image": terminal_image,
                    "ide_image": ide_image,
                },
                node_id=session.node_id or "A",
            )
        except HTTPException:
            session.status = "failed"
            db.commit()
            raise
        db.add(
            SandboxInstance(
                session_id=session.id,
                generation=session.generation,
                node_id=session.node_id or "A",
                container_id=str(created.get("container_id", "")),
                host_port=created.get("host_port"),
                profile_digest=str(created.get("profile_digest", "")),
                mode=mode,
                gdb_enabled=gdb,
                status=str(created.get("status", "running")),
                health={"agent": "ok"},
            )
        )
        session.status = "ready"
        session.updated_at = now_utc()
        ticket = issue_terminal_ticket(db, session, auth_jti)
        action = "session.resume" if was_stopped else "session.create"
        audit(db, user.id, action, "lab_session", str(session.id), a.course_id, after={"mode": mode, "gdb": gdb, "generation": session.generation})
        db.commit()
        return _session_view_with_throttle(db, session, user, ticket)
    finally:
        if reserved_node is not None:
            release_workspace_node(reserved_node, mode)


def invalidate_question_sessions(db: Session, aq_id: uuid.UUID, now: datetime) -> int:
    sessions = (
        db.query(LabSession)
        .filter(
            LabSession.assignment_question_id == aq_id,
            LabSession.status.in_(["creating", "ready", "idle"]),
        )
        .with_for_update()
        .all()
    )
    for session in sessions:
        if session.status in ("ready", "idle"):
            try:
                stop_sandbox(str(session.id), node_id=session.node_id or "A")
            except Exception:
                pass
        session.status = "stopped"
        session.updated_at = now
        clear_terminal_ticket(session)
    return len(sessions)
