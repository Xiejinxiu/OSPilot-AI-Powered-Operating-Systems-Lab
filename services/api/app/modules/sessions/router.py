"""HTTP routes for lab sessions, the workspace and terminal entry."""

import uuid
from contextlib import contextmanager
from datetime import timedelta

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
)
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.orm import Session

from ...config import get_settings
from ...infrastructure.agent_client import (
    compile_sandbox,
    delete_sandbox,
    read_workspace_file,
    reset_sandbox_workspace,
    run_sandbox,
    workspace_files,
    write_workspace_file,
)
from ...models import (
    Assignment,
    AssignmentQuestion,
    AuthSession,
    Course,
    LabSession,
    SessionProcess,
    User,
)
from ...security import (
    create_terminal_cookie,
    current_role_set,
    decode_jwt,
    get_current_user,
    get_db,
    hash_token,
    require_roles,
)
from ...services.action_throttle import (
    action_in_progress,
    action_scope,
    acquire_action_lock,
    check_cooldown,
    latest_session_action_at,
    release_action_lock,
    session_run_state,
)
from ...shared.audit import audit
from ...shared.time import as_utc, iso, now_utc
from ..assignments.rules import current_aqv
from ..courses.service import require_course_activity
from .constants import TERMINAL_READY_STATES
from .schemas import SessionRequest, WorkspaceFileWriteRequest, WorkspaceRunRequest
from .service import launch_or_resume_session, session_view

settings = get_settings()

router = APIRouter()


def _request_auth_jti(request: Request) -> str:
    jti = getattr(request.state, "access_jti", None)
    if not jti:
        raise HTTPException(status_code=401, detail="authentication required")
    return str(jti)


@router.post("/api/v1/assignment-questions/{aq_id}/sessions")
def create_session(
    aq_id: uuid.UUID,
    request: Request,
    payload: SessionRequest | None = None,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> dict:
    payload = payload or SessionRequest()
    aq = db.get(AssignmentQuestion, aq_id)
    if not aq or aq.status != "active":
        raise HTTPException(status_code=404, detail="assignment question not found")
    a = db.get(Assignment, aq.assignment_id)
    if not a or a.status != "published":
        raise HTTPException(status_code=404, detail="assignment not found")
    require_course_activity(db, user, db.get(Course, a.course_id))
    aqv = current_aqv(db, aq)
    if not aqv:
        raise HTTPException(status_code=409, detail="assignment question has no published version")
    return launch_or_resume_session(
        db, user, aq, aqv, a, payload.mode, payload.gdb, auth_jti=_request_auth_jti(request)
    )


@router.get("/api/v1/sessions/{session_id}")
def session_detail(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    session = db.get(LabSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="session not found")
    staff = bool(current_role_set(db, user.id) & {"teacher", "admin"})
    if session.user_id != user.id and not staff:
        raise HTTPException(status_code=403, detail="forbidden")
    view = session_view(session)
    view.update(session_run_state(db, session, staff=staff or session.user_id != user.id))
    return view


def _can_access_session(db: Session, user: User, session: LabSession) -> bool:
    return session.user_id == user.id or bool(current_role_set(db, user.id) & {"teacher", "admin"})


def _workbench_session(db: Session, user: User, session_id: uuid.UUID) -> LabSession:
    session = db.get(LabSession, session_id)
    if not session or session.user_id != user.id:
        raise HTTPException(status_code=404, detail="session not found")
    if session.status not in {"ready", "idle"}:
        raise HTTPException(status_code=409, detail="session is not running")
    return session


def _touch_session(db: Session, session: LabSession) -> None:
    now = now_utc()
    if not session.updated_at or now - as_utc(session.updated_at) >= timedelta(seconds=30):
        session.updated_at = now
        db.commit()


def _process_view(process: SessionProcess, staff: bool) -> dict:
    limit = 65536 if staff else 4096
    return {
        "id": str(process.id),
        "sessionId": str(process.session_id),
        "generation": process.generation,
        "kind": process.kind,
        "command": process.command,
        "exitCode": process.exit_code,
        "timedOut": process.timed_out,
        "stdout": (process.stdout or "")[:limit],
        "stderr": (process.stderr or "")[:limit],
        "truncated": not staff and (len(process.stdout or "") > limit or len(process.stderr or "") > limit),
        "createdAt": iso(process.created_at),
    }


@contextmanager
def _workbench_action_guard(db: Session, session: LabSession, user: User, action: str):
    """Serialize and rate-limit run/compile actions for the owning student."""
    staff = bool(current_role_set(db, user.id) & {"teacher", "admin"})
    if staff:
        yield True
        return
    scope = action_scope(session)
    token = acquire_action_lock(db, scope)
    if token is None:
        raise action_in_progress(action)
    try:
        cooldown = (
            settings.student_run_cooldown_seconds
            if action == "run"
            else settings.student_compile_cooldown_seconds
        )
        check_cooldown(latest_session_action_at(db, session), cooldown, action)
        yield False
    finally:
        release_action_lock(db, scope, token)


def _compile_session_impl(session: LabSession, user: User, db: Session, staff: bool) -> dict:
    result = compile_sandbox(str(session.id), node_id=session.node_id or "A")
    process = SessionProcess(
        session_id=session.id,
        generation=session.generation,
        kind="compile",
        command=result.get("command") or [],
        exit_code=result.get("exit_code"),
        stdout=str(result.get("stdout") or "")[:65536],
        stderr=str(result.get("stderr") or "")[:65536],
        timed_out=bool(result.get("timed_out")),
    )
    db.add(process)
    db.commit()
    return _process_view(process, staff)


@router.post("/api/v1/sessions/{session_id}/compile")
def compile_session(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    session = db.get(LabSession, session_id)
    if not session or not _can_access_session(db, user, session):
        raise HTTPException(status_code=404, detail="session not found")
    if session.status not in {"ready", "idle"}:
        raise HTTPException(status_code=409, detail="session is not running")
    with _workbench_action_guard(db, session, user, "compile") as staff:
        return _compile_session_impl(session, user, db, staff)


@router.get("/api/v1/sessions/{session_id}/workspace")
def session_workspace(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    session = _workbench_session(db, user, session_id)
    data = workspace_files(str(session.id), node_id=session.node_id or "A")
    _touch_session(db, session)
    return data


@router.get("/api/v1/sessions/{session_id}/workspace/file")
def session_workspace_file(
    session_id: uuid.UUID,
    path: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    session = _workbench_session(db, user, session_id)
    data = read_workspace_file(str(session.id), path, node_id=session.node_id or "A")
    _touch_session(db, session)
    return data


@router.put("/api/v1/sessions/{session_id}/workspace/file")
def save_session_workspace_file(
    session_id: uuid.UUID,
    payload: WorkspaceFileWriteRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    session = _workbench_session(db, user, session_id)
    data = write_workspace_file(
        str(session.id),
        payload.path,
        payload.content,
        node_id=session.node_id or "A",
    )
    _touch_session(db, session)
    return data


@router.post("/api/v1/sessions/{session_id}/workspace/reset")
def reset_session_workspace(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    session = _workbench_session(db, user, session_id)
    data = reset_sandbox_workspace(str(session.id), node_id=session.node_id or "A")
    _touch_session(db, session)
    return data


@router.post("/api/v1/sessions/{session_id}/run")
def run_session(
    session_id: uuid.UUID,
    payload: WorkspaceRunRequest | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    session = _workbench_session(db, user, session_id)
    with _workbench_action_guard(db, session, user, "run") as staff:
        compile_data = _compile_session_impl(session, user, db, staff)
        if compile_data.get("exitCode") != 0 or compile_data.get("timedOut"):
            _touch_session(db, session)
            return {"stage": "compile", "compile": compile_data, "run": None}
        result = run_sandbox(
            str(session.id),
            payload.sample_id if payload else None,
            node_id=session.node_id or "A",
        )
        command = result.get("command") or []
        run_process = SessionProcess(
            session_id=session.id,
            generation=session.generation,
            kind="run",
            command=["timeout", f"{result.get('timeout_seconds', 10)}s", "sh", "-c", str(command)],
            exit_code=result.get("exit_code"),
            stdout=str(result.get("stdout") or "")[:65536],
            stderr=str(result.get("stderr") or "")[:65536],
            timed_out=bool(result.get("timed_out")),
        )
        db.add(run_process)
        session.updated_at = now_utc()
        db.commit()
        return {
            "stage": "run",
            "sampleId": result.get("sample_id"),
            "compile": compile_data,
            "run": _process_view(run_process, staff),
        }


@router.get("/api/v1/sessions/{session_id}/processes")
def list_session_processes(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    session = db.get(LabSession, session_id)
    if not session or not _can_access_session(db, user, session):
        raise HTTPException(status_code=404, detail="session not found")
    processes = (
        db.query(SessionProcess)
        .filter(SessionProcess.session_id == session.id, SessionProcess.kind.in_(["compile", "run"]))
        .order_by(SessionProcess.created_at.desc())
        .limit(20)
        .all()
    )
    staff = bool(current_role_set(db, user.id) & {"teacher", "admin"})
    return [_process_view(process, staff) for process in processes]


@router.post("/api/v1/sessions/{session_id}/resume")
def resume_session(
    session_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> dict:
    session = db.get(LabSession, session_id)
    if not session or session.user_id != user.id:
        raise HTTPException(status_code=404, detail="session not found")
    if session.status not in ("stopped", "ready", "idle"):
        raise HTTPException(status_code=409, detail="session cannot be resumed")
    aq = db.get(AssignmentQuestion, session.assignment_question_id)
    a = db.get(Assignment, session.assignment_id)
    if not aq or not a or a.status != "published":
        raise HTTPException(status_code=404, detail="assignment not found")
    require_course_activity(db, user, db.get(Course, a.course_id))
    aqv = current_aqv(db, aq)
    if not aqv:
        raise HTTPException(status_code=409, detail="assignment question has no published version")
    return launch_or_resume_session(
        db,
        user,
        aq,
        aqv,
        a,
        session.mode,
        session.gdb_enabled,
        auth_jti=_request_auth_jti(request),
    )


@router.delete("/api/v1/sessions/{session_id}")
def end_session(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    session = db.get(LabSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="session not found")
    if session.user_id != user.id and not (current_role_set(db, user.id) & {"teacher", "admin"}):
        raise HTTPException(status_code=403, detail="forbidden")
    delete_sandbox(str(session.id), node_id=session.node_id or "A")
    session.status = "terminated"
    session.terminal_ticket_hash = None
    session.updated_at = now_utc()
    audit(db, user.id, "session.terminate", "lab_session", str(session.id), session.course_id)
    db.commit()
    return {"ok": True}


@router.get("/api/v1/terminal/enter")
def enter_terminal(sessionId: uuid.UUID, ticket: str, db: Session = Depends(get_db)):
    session = db.get(LabSession, sessionId)
    if not session:
        raise HTTPException(status_code=404, detail="session not found")
    now = now_utc()
    if (
        not session.terminal_ticket_hash
        or session.terminal_ticket_hash != hash_token(ticket)
        or session.terminal_ticket_consumed_at is not None
        or (session.terminal_ticket_expires_at and as_utc(session.terminal_ticket_expires_at) < now)
    ):
        raise HTTPException(status_code=401, detail="invalid or expired ticket")
    if session.status != "ready":
        raise HTTPException(status_code=409, detail="session not ready")
    user = db.get(User, session.user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="user inactive")
    parts = ticket.split(".", 2)
    if len(parts) != 3 or parts[1] == "":
        raise HTTPException(status_code=401, detail="ticket revoked")
    if parts[0] != str(int(user.session_epoch or 0)):
        raise HTTPException(status_code=401, detail="ticket revoked")
    auth_jti = parts[1]
    auth_session = (
        db.query(AuthSession)
        .filter(
            AuthSession.jti == auth_jti,
            AuthSession.user_id == session.user_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
        )
        .first()
    )
    if (
        auth_session is None
        or auth_session.revoked_at is not None
        or as_utc(auth_session.expires_at) <= now
    ):
        raise HTTPException(status_code=401, detail="ticket auth session revoked")
    session.terminal_ticket_consumed_at = now
    session.updated_at = now
    db.commit()
    target_path = f"/ide/{session.id}/" if session.mode == "ide" else f"/terminal/{session.id}/"
    response = RedirectResponse(url=target_path, status_code=303)
    response.set_cookie(
        key=settings.terminal_cookie_name,
        value=create_terminal_cookie(
            str(session.id),
            str(session.user_id),
            session.generation,
            int(user.session_epoch or 0),
            auth_jti=auth_jti,
        ),
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/ide" if session.mode == "ide" else "/terminal",
        max_age=8 * 3600,
    )
    return response


@router.get("/api/v1/internal/terminal-auth")
def terminal_auth(
    request: Request,
    db: Session = Depends(get_db),
):
    token = request.cookies.get(settings.terminal_cookie_name)
    if not token:
        return JSONResponse(status_code=401, content={"detail": "terminal cookie missing"})
    try:
        payload = decode_jwt(token)
    except HTTPException:
        return JSONResponse(status_code=401, content={"detail": "invalid terminal cookie"})
    if payload.get("type") != "terminal":
        return JSONResponse(status_code=401, content={"detail": "invalid terminal token"})
    original_uri = request.headers.get("x-original-uri", "")
    if "/ide/" in original_uri:
        marker = "/ide/"
        expected_mode = "ide"
    elif "/terminal/" in original_uri:
        marker = "/terminal/"
        expected_mode = "terminal"
    else:
        return JSONResponse(status_code=401, content={"detail": "invalid terminal route"})
    sid_text = original_uri.split(marker, 1)[1].split("/", 1)[0]
    if sid_text != payload.get("sid"):
        return JSONResponse(status_code=401, content={"detail": "session mismatch"})
    try:
        session_id = uuid.UUID(str(payload.get("sid")))
    except (TypeError, ValueError):
        return JSONResponse(status_code=401, content={"detail": "invalid session id"})
    session = db.get(LabSession, session_id)
    if not session or session.status not in TERMINAL_READY_STATES or str(session.user_id) != payload.get("sub"):
        return JSONResponse(status_code=401, content={"detail": "session unavailable"})
    if session.mode != expected_mode:
        return JSONResponse(status_code=401, content={"detail": "session mode mismatch"})
    if payload.get("gen") != session.generation:
        return JSONResponse(status_code=401, content={"detail": "session generation mismatch"})
    user = db.get(User, session.user_id)
    if not user or not user.is_active:
        return JSONResponse(status_code=401, content={"detail": "user inactive"})
    if int(payload.get("epoch", 0)) != int(user.session_epoch or 0):
        return JSONResponse(status_code=401, content={"detail": "session epoch revoked"})
    auth_jti = payload.get("ajti")
    if not auth_jti:
        return JSONResponse(status_code=401, content={"detail": "terminal session not bound"})
    now = now_utc()
    auth_session = (
        db.query(AuthSession)
        .filter(
            AuthSession.jti == str(auth_jti),
            AuthSession.user_id == session.user_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
        )
        .first()
    )
    if (
        auth_session is None
        or auth_session.revoked_at is not None
        or as_utc(auth_session.expires_at) <= now
    ):
        return JSONResponse(status_code=401, content={"detail": "terminal auth session revoked"})
    if not session.updated_at or now - as_utc(session.updated_at) >= timedelta(seconds=60):
        session.updated_at = now
        db.commit()
    upstream = settings.agent_upstream_a
    if session.node_id == "B" and settings.agent_upstream_b:
        upstream = settings.agent_upstream_b
    return Response(
        status_code=204,
        headers={"X-Agent-Upstream": upstream, "X-Auth-Session-Jti": str(auth_jti)},
    )
