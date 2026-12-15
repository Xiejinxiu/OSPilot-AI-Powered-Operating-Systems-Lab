import asyncio
import csv
import hashlib
import io
import json
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import yaml
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .agent_client import agent_health, create_sandbox, delete_sandbox, health_sandbox, snapshot_sandbox, stop_sandbox
from .config import get_settings
from .db import SessionLocal
from .exports import export_file_path, export_view
from .question_import import _package_hash, import_question_batch
from .models import (
    Appeal,
    Assignment,
    AssignmentQuestion,
    AssignmentQuestionVersion,
    AuditLog,
    AuthSession,
    Course,
    Enrollment,
    ExportJob,
    GradeAdjustment,
    GradeEvent,
    GradeRun,
    LabSession,
    NodeFence,
    Question,
    QuestionCase,
    QuestionCategory,
    QuestionVersion,
    RefreshToken,
    RegradeBatch,
    Role,
    SandboxInstance,
    SnapshotBlob,
    Submission,
    TestResult,
    User,
    UserRole,
    Workspace,
    WorkspaceSnapshot,
)
from .security import (
    create_access_token,
    create_terminal_cookie,
    current_role_set,
    decode_jwt,
    get_current_user,
    get_db,
    hash_password,
    hash_token,
    new_refresh_token,
    require_roles,
    user_roles,
    verify_password,
)

settings = get_settings()
app = FastAPI(title="OSPilot API", version="1.5.2")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.public_origin, "http://127.0.0.1:8080", "http://localhost:8080"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

TERMINAL_READY_STATES = {"ready", "idle"}
ACTIVE_SESSION_STATES = ("creating", "ready", "idle", "stopped")
LIVE_SESSION_STATES = ("creating", "ready", "idle")
TERMINAL_EVENT_TYPES = {"done", "error"}
RUN_TERMINAL_STATES = {"done", "timeout", "error", "cancelled"}


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(alias="oldPassword")
    new_password: str = Field(alias="newPassword", min_length=8)
    model_config = ConfigDict(populate_by_name=True)


class CreateCourseRequest(BaseModel):
    code: str
    title: str
    term: str = "2026-2027-1"


class SessionRequest(BaseModel):
    mode: str = "terminal"
    gdb: bool = False


class SubmitRequest(BaseModel):
    assignment_question_id: uuid.UUID = Field(alias="assignmentQuestionId")
    lab_session_id: uuid.UUID = Field(alias="labSessionId")
    idempotency_key: str = Field(alias="idempotencyKey", min_length=1, max_length=128)
    model_config = ConfigDict(populate_by_name=True)


class ScheduleRequest(BaseModel):
    opens_at: Optional[datetime] = Field(default=None, alias="opensAt")
    due_at: Optional[datetime] = Field(default=None, alias="dueAt")
    reason: Optional[str] = None
    model_config = ConfigDict(populate_by_name=True)


class AssignmentQuestionUpdateRequest(BaseModel):
    question_version_id: Optional[uuid.UUID] = Field(default=None, alias="questionVersionId")
    max_score: Optional[int] = Field(default=None, alias="maxScore", ge=1, le=100000)
    model_config = ConfigDict(populate_by_name=True)


class AssignmentCreateRequest(BaseModel):
    course_id: uuid.UUID = Field(alias="courseId")
    title: str
    opens_at: Optional[datetime] = Field(default=None, alias="opensAt")
    due_at: Optional[datetime] = Field(default=None, alias="dueAt")
    model_config = ConfigDict(populate_by_name=True)


class QuestionCasePoints(BaseModel):
    test_id: str = Field(alias="testId")
    points: int = Field(ge=0)
    model_config = ConfigDict(populate_by_name=True)


class QuestionCasePointsRequest(BaseModel):
    cases: list[QuestionCasePoints]


class NodeFenceRequest(BaseModel):
    reason: str = Field(default="", max_length=512)


class AssignmentQuestionAddRequest(BaseModel):
    question_id: Optional[uuid.UUID] = Field(default=None, alias="questionId")
    question_version_id: Optional[uuid.UUID] = Field(default=None, alias="questionVersionId")
    max_score: Optional[int] = Field(default=None, alias="maxScore", ge=1, le=100000)
    model_config = ConfigDict(populate_by_name=True)


class AppealCreateRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=4000)
    target: str = Field(default="review", pattern="^(review|regrade)$")


class AppealResolveRequest(BaseModel):
    action: str = Field(pattern="^(uphold|reject|regrade)$")
    note: str = Field(min_length=1, max_length=4000)


class ManualRegradeRequest(BaseModel):
    reason: str = Field(default="manual regrade", max_length=4000)


class GradeAdjustmentCreateRequest(BaseModel):
    course_id: uuid.UUID = Field(alias="courseId")
    student_id: uuid.UUID = Field(alias="studentId")
    delta: int = Field(ge=-100000, le=100000)
    reason: str = Field(min_length=1, max_length=4000)
    model_config = ConfigDict(populate_by_name=True)


class ExportCreateRequest(BaseModel):
    type: str = Field(pattern="^(gradebook|question|submissions|cases)$")
    format: str = Field(default="xlsx", pattern="^(xlsx|csv|both)$")
    course_id: uuid.UUID = Field(alias="courseId")
    assignment_id: Optional[uuid.UUID] = Field(default=None, alias="assignmentId")
    assignment_question_id: Optional[uuid.UUID] = Field(default=None, alias="assignmentQuestionId")
    student_id: Optional[uuid.UUID] = Field(default=None, alias="studentId")
    model_config = ConfigDict(populate_by_name=True)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def normalize_dt(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def clear_terminal_ticket(session: LabSession) -> None:
    session.terminal_ticket_hash = None
    session.terminal_ticket_expires_at = None
    session.terminal_ticket_consumed_at = None


def request_fingerprint(
    user_id: uuid.UUID,
    aq_id: uuid.UUID,
    aqv_id: uuid.UUID,
    qv_id: uuid.UUID,
    session_id: uuid.UUID,
    generation: int,
) -> str:
    payload = {
        "userId": str(user_id),
        "assignmentQuestionId": str(aq_id),
        "assignmentQuestionVersionId": str(aqv_id),
        "questionVersionId": str(qv_id),
        "labSessionId": str(session_id),
        "generation": generation,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def audit(
    db: Session,
    actor_id: Optional[uuid.UUID],
    action: str,
    resource_type: str,
    resource_id: str,
    course_id: Optional[uuid.UUID] = None,
    before: dict | None = None,
    after: dict | None = None,
    result: str = "ok",
) -> None:
    db.add(
        AuditLog(
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            course_id=course_id,
            request_id=str(uuid.uuid4()),
            before_summary=before,
            after_summary=after,
            result=result,
        )
    )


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


def issue_refresh_token(db: Session, user: User) -> tuple[str, RefreshToken]:
    raw = new_refresh_token()
    token = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(raw),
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


def course_roles(db: Session, user_id: uuid.UUID, course_id: uuid.UUID) -> set[str]:
    rows = db.query(Enrollment.role).filter(
        Enrollment.course_id == course_id, Enrollment.user_id == user_id
    ).all()
    return {r[0] for r in rows}


def can_view_course_data(db: Session, user: User, course_id: uuid.UUID) -> bool:
    roles = current_role_set(db, user.id)
    if "admin" in roles:
        return True
    if "teacher" in roles:
        return True
    return bool(course_roles(db, user.id, course_id))


def require_course_enrollment(db: Session, user: User, course_id: uuid.UUID) -> None:
    if not can_view_course_data(db, user, course_id):
        raise HTTPException(status_code=403, detail="course access denied")


def assignment_visible_to_student(db: Session, user: User, assignment: Assignment) -> bool:
    if assignment.status != "published":
        return False
    if not course_roles(db, user.id, assignment.course_id):
        return False
    now = now_utc()
    if assignment.opens_at and now < as_utc(assignment.opens_at):
        return False
    return True


def current_aqv(db: Session, aq: AssignmentQuestion) -> Optional[AssignmentQuestionVersion]:
    if not aq.current_version_id:
        return None
    return db.get(AssignmentQuestionVersion, aq.current_version_id)


def issue_terminal_ticket(db: Session, session: LabSession) -> str:
    token = secrets.token_urlsafe(32)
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
    }
    if ticket:
        data["terminalUrl"] = terminal_url(session.id, ticket)
    return data


def get_latest_run(db: Session, submission: Submission) -> Optional[GradeRun]:
    if submission.current_grade_run_id:
        run = db.get(GradeRun, submission.current_grade_run_id)
        if run:
            return run
    return (
        db.query(GradeRun)
        .filter(GradeRun.submission_id == submission.id)
        .order_by(GradeRun.queued_at.desc())
        .first()
    )


def build_run_view(db: Session, run: GradeRun, teacher_view: bool) -> dict:
    results = (
        db.query(TestResult)
        .filter(TestResult.grade_run_id == run.id, TestResult.kind == "validation")
        .order_by(TestResult.test_id.asc())
        .all()
    )
    passed = sum(1 for t in results if t.status == "pass")
    total = len(results)
    compile_error = ""
    for t in results:
        if t.test_id == "build" and t.status != "pass":
            compile_error = (t.message or "")[:4096]
            break
    data = {
        "runId": str(run.id),
        "status": run.status,
        "score": run.score,
        "maxScore": run.max_score,
        "validationsPassed": passed,
        "validationsTotal": total,
        "compileError": compile_error,
        "errorKind": run.error_code,
        "kind": run.kind,
        "createdAt": iso(run.queued_at),
        "finishedAt": iso(run.finished_at),
    }
    if teacher_view:
        data["tests"] = [
            {
                "testId": t.test_id,
                "kind": t.kind,
                "layer": t.layer,
                "status": t.status,
                "points": t.points,
                "maxPoints": t.max_points,
                "message": t.message,
                "detail": t.detail,
            }
            for t in results
        ]
    return data


def submission_view(db: Session, submission: Submission, teacher_view: bool) -> dict:
    run = get_latest_run(db, submission)
    return {
        "id": str(submission.id),
        "attemptNo": submission.attempt_no,
        "assignmentQuestionId": str(submission.assignment_question_id),
        "questionVersionId": str(submission.question_version_id),
        "assignmentQuestionVersionId": str(submission.assignment_question_version_id),
        "createdAt": iso(submission.created_at),
        "dueAtSnapshot": iso(submission.due_at_snapshot),
        "currentGradeRunId": str(submission.current_grade_run_id) if submission.current_grade_run_id else None,
        "run": build_run_view(db, run, teacher_view) if run else None,
    }


def check_assignment_open(assignment: Assignment, allow_closed: bool = False) -> None:
    now = now_utc()
    if assignment.opens_at and now < as_utc(assignment.opens_at):
        raise HTTPException(status_code=403, detail="assignment not open")
    if not allow_closed and assignment.due_at and now >= as_utc(assignment.due_at):
        raise HTTPException(status_code=403, detail="assignment closed")


@app.get("/healthz")
@app.get("/api/v1/healthz")
def healthz(db: Session = Depends(get_db)) -> dict:
    db.execute(text("select 1"))
    return {"status": "ok"}


@app.post("/api/v1/auth/login")
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> dict:
    user = db.query(User).filter(User.username == payload.username).first()
    now = now_utc()
    if user is not None and user.locked_until is not None and as_utc(user.locked_until) > now:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="too many failed attempts")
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


@app.post("/api/v1/auth/refresh")
def refresh(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    raw = request.cookies.get(settings.refresh_cookie_name)
    if not raw:
        raise HTTPException(status_code=401, detail="refresh token missing")
    token = db.query(RefreshToken).filter(RefreshToken.token_hash == hash_token(raw)).first()
    if token is None:
        raise HTTPException(status_code=401, detail="refresh token invalid")
    if token.revoked_at is not None:
        revoke_all_refresh_tokens(db, token.user_id)
        revoke_all_auth_sessions(db, token.user_id)
        db.commit()
        raise HTTPException(status_code=401, detail="refresh token reused")
    if as_utc(token.expires_at) <= now_utc():
        token.revoked_at = now_utc()
        db.commit()
        raise HTTPException(status_code=401, detail="refresh token expired")
    user = db.get(User, token.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="user inactive")
    token.revoked_at = now_utc()
    revoke_auth_sessions_for_refresh(db, token.id)
    new_raw, new_row = issue_refresh_token(db, user)
    roles = user_roles(db, user.id)
    access = issue_access_session(db, user, roles, new_row.id)
    db.commit()
    set_refresh_cookie(response, new_raw)
    return {
        "accessToken": access,
        "tokenType": "bearer",
        "user": user_public(user, roles),
    }


@app.post("/api/v1/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    raw = request.cookies.get(settings.refresh_cookie_name)
    if raw:
        token = db.query(RefreshToken).filter(RefreshToken.token_hash == hash_token(raw)).first()
        if token:
            if token.revoked_at is None:
                token.revoked_at = now_utc()
            revoke_auth_sessions_for_refresh(db, token.id)
            db.commit()
    response.delete_cookie(settings.refresh_cookie_name, path="/api/v1/auth")
    return {"ok": True}


@app.get("/api/v1/me")
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return {"user": user_public(user, user_roles(db, user.id))}


@app.post("/api/v1/auth/change-password")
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
    db.commit()
    return {"ok": True, "reloginRequired": True}


@app.get("/api/v1/courses")
def list_courses(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    roles = current_role_set(db, user.id)
    if "admin" in roles or "teacher" in roles:
        courses = db.query(Course).order_by(Course.created_at.asc()).all()
    else:
        courses = (
            db.query(Course)
            .join(Enrollment, Enrollment.course_id == Course.id)
            .filter(Enrollment.user_id == user.id)
            .order_by(Course.created_at.asc())
            .all()
        )
    return [
        {
            "id": str(c.id),
            "code": c.code,
            "title": c.title,
            "term": c.term,
            "status": c.status,
            "role": next(iter(course_roles(db, user.id, c.id)), None),
        }
        for c in courses
    ]


@app.post("/api/v1/courses")
def create_course(
    payload: CreateCourseRequest,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    course = Course(code=payload.code, title=payload.title, term=payload.term)
    db.add(course)
    db.flush()
    audit(db, user.id, "course.create", "course", str(course.id), course.id, after={"code": course.code})
    db.commit()
    return {"id": str(course.id), "code": course.code, "title": course.title, "term": course.term}


@app.get("/api/v1/courses/{course_id}/roster")
def roster(
    course_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    rows = (
        db.query(Enrollment, User)
        .join(User, User.id == Enrollment.user_id)
        .filter(Enrollment.course_id == course_id)
        .order_by(User.username.asc())
        .all()
    )
    return [
        {
            "userId": str(u.id),
            "username": u.username,
            "displayName": u.display_name,
            "role": e.role,
            "mustChangePassword": u.must_change_password,
        }
        for e, u in rows
    ]


@app.post("/api/v1/courses/{course_id}/roster/import")
async def import_roster(
    course_id: uuid.UUID,
    file: UploadFile = File(...),
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    course = db.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    raw = await file.read()
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="roster too large")
    text_data = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text_data))
    required = {"student_no", "name"}
    if not reader.fieldnames or not required.issubset({f.strip() for f in reader.fieldnames}):
        raise HTTPException(status_code=400, detail="CSV must contain student_no and name columns")
    student_role = db.query(Role).filter(Role.code == "student").first()
    if not student_role:
        raise HTTPException(status_code=500, detail="student role missing")
    created: list[dict] = []
    existing = 0
    enrolled = 0
    for row in reader:
        student_no = (row.get("student_no") or "").strip()
        name = (row.get("name") or "").strip()
        if not student_no or not name:
            continue
        account = db.query(User).filter(User.username == student_no).first()
        if account is None:
            initial = secrets.token_urlsafe(8)
            account = User(
                username=student_no,
                display_name=name,
                password_hash=hash_password(initial),
                must_change_password=True,
            )
            db.add(account)
            db.flush()
            db.add(UserRole(user_id=account.id, role_id=student_role.id))
            created.append({"username": student_no, "initialPassword": initial})
        else:
            account.display_name = name or account.display_name
            existing += 1
            if not db.query(UserRole).filter(
                UserRole.user_id == account.id, UserRole.role_id == student_role.id
            ).first():
                db.add(UserRole(user_id=account.id, role_id=student_role.id))
        if not db.query(Enrollment).filter(
            Enrollment.course_id == course_id, Enrollment.user_id == account.id
        ).first():
            db.add(Enrollment(course_id=course_id, user_id=account.id, role="student"))
            enrolled += 1
    audit(
        db,
        user.id,
        "roster.import",
        "course",
        str(course_id),
        course_id,
        after={"created": len(created), "existing": existing, "enrolled": enrolled},
    )
    db.commit()
    return {"created": created, "existing": existing, "enrolled": enrolled}


@app.get("/api/v1/question-categories")
def question_categories(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    return [{"id": str(c.id), "code": c.code, "name": c.name} for c in db.query(QuestionCategory).order_by(QuestionCategory.code).all()]


@app.get("/api/v1/questions")
def list_questions(
    category: str | None = None,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    query = db.query(Question)
    if category:
        query = query.join(QuestionCategory).filter(QuestionCategory.code == category)
    rows = query.order_by(Question.slug.asc()).all()
    out = []
    for question in rows:
        qcategory = db.get(QuestionCategory, question.category_id)
        versions = (
            db.query(QuestionVersion)
            .filter(QuestionVersion.question_id == question.id)
            .order_by(QuestionVersion.version.desc())
            .all()
        )
        out.append(
            {
                "id": str(question.id),
                "slug": question.slug,
                "title": question.title,
                "status": question.status,
                "category": {"code": qcategory.code, "name": qcategory.name} if qcategory else None,
                "versions": [
                    {
                        "id": str(v.id),
                        "version": v.version,
                        "maxScore": v.max_score,
                        "status": v.status,
                        "gdbRequired": v.gdb_required,
                        "envProfile": v.env_profile,
                        "rubricVersion": v.rubric_version,
                        "contentHash": v.content_hash,
                        "publishedAt": iso(v.published_at),
                    }
                    for v in versions
                ],
            }
        )
    return out


@app.get("/api/v1/questions/{question_id}/versions/{version}")
def question_version_detail(
    question_id: uuid.UUID,
    version: int,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question = db.get(Question, question_id)
    if not question:
        raise HTTPException(status_code=404, detail="question not found")
    qv = (
        db.query(QuestionVersion)
        .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == version)
        .first()
    )
    if not qv:
        raise HTTPException(status_code=404, detail="question version not found")
    audit(
        db,
        user.id,
        "question_version.view",
        "question_version",
        str(qv.id),
        after={"teacherView": True, "version": qv.version},
    )
    db.commit()
    cases = (
        db.query(QuestionCase)
        .filter(QuestionCase.question_version_id == qv.id)
        .order_by(QuestionCase.kind.asc(), QuestionCase.ordinal.asc())
        .all()
    )
    return {
        "id": str(qv.id),
        "questionId": str(question.id),
        "slug": question.slug,
        "title": question.title,
        "version": qv.version,
        "maxScore": qv.max_score,
        "status": qv.status,
        "gdbRequired": qv.gdb_required,
        "envProfile": qv.env_profile,
        "rubric": qv.rubric,
        "rubricVersion": qv.rubric_version,
        "contentHash": qv.content_hash,
        "publishedAt": iso(qv.published_at),
        "cases": [
            {
                "id": str(c.id),
                "testId": c.test_id,
                "kind": c.kind,
                "points": c.points,
                "layer": c.layer,
                "validator": c.validator,
                "config": c.config,
                "inputKey": c.input_key,
                "expectedKey": c.expected_key,
                "ordinal": c.ordinal,
                "timeoutMs": c.timeout_ms,
                "dependencies": c.dependencies,
            }
            for c in cases
        ],
    }


@app.patch("/api/v1/questions/{question_id}/versions/{version}/cases")
def update_question_case_points(
    question_id: uuid.UUID,
    version: int,
    payload: QuestionCasePointsRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question = db.get(Question, question_id)
    if not question:
        raise HTTPException(status_code=404, detail="question not found")
    qv = (
        db.query(QuestionVersion)
        .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == version)
        .first()
    )
    if not qv:
        raise HTTPException(status_code=404, detail="question version not found")
    if qv.status != "draft":
        raise HTTPException(status_code=409, detail="published/archived question versions are immutable")
    cases = (
        db.query(QuestionCase)
        .filter(QuestionCase.question_version_id == qv.id, QuestionCase.kind == "validation")
        .all()
    )
    by_id = {case.test_id: case for case in cases}
    submitted = {item.test_id: item.points for item in payload.cases}
    if len(submitted) != len(payload.cases) or set(submitted) != set(by_id):
        raise HTTPException(status_code=400, detail="all validation cases must be supplied exactly once")
    if sum(submitted.values()) != qv.max_score:
        raise HTTPException(status_code=409, detail="validation points must sum to max_score")
    lab_dir = Path(qv.package_path) if qv.package_path else Path(settings.labs_root) / str(qv.id)
    yaml_path = lab_dir / "question.yaml"
    if not yaml_path.is_file():
        raise HTTPException(status_code=409, detail="question package is missing")
    manifest = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise HTTPException(status_code=409, detail="question.yaml is invalid")
    validations = manifest.get("validations") or []
    manifest_ids = {str(item.get("id")) for item in validations if isinstance(item, dict)}
    if manifest_ids != set(by_id):
        raise HTTPException(status_code=409, detail="question package cases do not match database")
    before = {case.test_id: case.points for case in cases}
    for item in validations:
        if isinstance(item, dict) and str(item.get("id")) in submitted:
            item["points"] = submitted[str(item.get("id"))]
    for test_id, points in submitted.items():
        by_id[test_id].points = points
    yaml_path.write_text(yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True), encoding="utf-8")
    qv.content_hash = _package_hash(lab_dir)
    audit(
        db,
        user.id,
        "question.case_points",
        "question_version",
        str(qv.id),
        after={"version": qv.version, "before": before, "after": submitted, "contentHash": qv.content_hash},
    )
    db.commit()
    return question_version_detail(question_id, version, user, db)


def refresh_question_status(db: Session, question: Question) -> None:
    statuses = {
        row[0]
        for row in db.query(QuestionVersion.status)
        .filter(QuestionVersion.question_id == question.id)
        .all()
    }
    if "published" in statuses:
        question.status = "published"
    elif "draft" in statuses:
        question.status = "draft"
    elif "archived" in statuses:
        question.status = "archived"


@app.post("/api/v1/questions/{question_id}/versions/{version}/publish")
def publish_question_version(
    question_id: uuid.UUID,
    version: int,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question = db.get(Question, question_id)
    if not question:
        raise HTTPException(status_code=404, detail="question not found")
    qv = (
        db.query(QuestionVersion)
        .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == version)
        .first()
    )
    if not qv:
        raise HTTPException(status_code=404, detail="question version not found")
    if qv.status == "published":
        return {"questionId": str(question.id), "questionVersionId": str(qv.id), "version": qv.version, "status": qv.status}
    if qv.status == "archived":
        raise HTTPException(status_code=409, detail="archived question version cannot be published")
    lab_dir = Path(qv.package_path) if qv.package_path else Path(settings.labs_root) / str(qv.id)
    if not (lab_dir / "question.yaml").is_file():
        raise HTTPException(status_code=409, detail="question package is missing")
    cases = (
        db.query(QuestionCase)
        .filter(QuestionCase.question_version_id == qv.id, QuestionCase.kind == "validation")
        .all()
    )
    if not cases or sum(int(case.points or 0) for case in cases) != qv.max_score:
        raise HTTPException(status_code=409, detail="validation points do not match max_score")
    qv.status = "published"
    qv.published_at = now_utc()
    refresh_question_status(db, question)
    audit(db, user.id, "question.publish", "question_version", str(qv.id), after={"question": question.slug, "version": qv.version})
    db.commit()
    return {"questionId": str(question.id), "questionVersionId": str(qv.id), "version": qv.version, "status": qv.status}


@app.post("/api/v1/questions/{question_id}/versions/{version}/archive")
def archive_question_version(
    question_id: uuid.UUID,
    version: int,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    question = db.get(Question, question_id)
    if not question:
        raise HTTPException(status_code=404, detail="question not found")
    qv = (
        db.query(QuestionVersion)
        .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == version)
        .first()
    )
    if not qv:
        raise HTTPException(status_code=404, detail="question version not found")
    if qv.status != "archived":
        qv.status = "archived"
        refresh_question_status(db, question)
        audit(db, user.id, "question.archive", "question_version", str(qv.id), after={"question": question.slug, "version": qv.version})
        db.commit()
    return {"questionId": str(question.id), "questionVersionId": str(qv.id), "version": qv.version, "status": qv.status}


@app.post("/api/v1/questions/import")
async def import_questions(
    file: UploadFile = File(...),
    publish: bool = Form(True),
    replace_draft: bool = Form(False, alias="replaceDraft"),
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    content = await file.read()
    imported = import_question_batch(db, user.id, content, publish=publish, replace_draft=replace_draft)
    return {"imported": imported}


@app.get("/api/v1/assignments")
def list_assignments(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    now = now_utc()
    rows = (
        db.query(Assignment)
        .filter(Assignment.status == "published")
        .order_by(Assignment.created_at.desc())
        .all()
    )
    out = []
    for a in rows:
        if "student" in current_role_set(db, user.id):
            if not course_roles(db, user.id, a.course_id):
                continue
            if a.opens_at and now < as_utc(a.opens_at):
                continue
        elif not (current_role_set(db, user.id) & {"teacher", "admin"}):
            continue
        out.append(
            {
                "id": str(a.id),
                "courseId": str(a.course_id),
                "title": a.title,
                "status": a.status,
                "opensAt": iso(a.opens_at),
                "dueAt": iso(a.due_at),
                "scheduleVersion": a.schedule_version,
            }
        )
    return out


@app.get("/api/v1/assignments/{assignment_id}")
def assignment_detail(
    assignment_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    a = db.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="assignment not found")
    roles = current_role_set(db, user.id)
    if "student" in roles:
        if not assignment_visible_to_student(db, user, a):
            raise HTTPException(status_code=403, detail="assignment not visible")
    elif not (roles & {"teacher", "admin"}):
        raise HTTPException(status_code=403, detail="forbidden")
    aqs = (
        db.query(AssignmentQuestion)
        .filter(AssignmentQuestion.assignment_id == a.id, AssignmentQuestion.status == "active")
        .order_by(AssignmentQuestion.ordinal.asc())
        .all()
    )
    questions = []
    for aq in aqs:
        aqv = current_aqv(db, aq)
        if not aqv:
            continue
        qv = db.get(QuestionVersion, aqv.question_version_id)
        if not qv:
            continue
        q = db.get(Question, qv.question_id)
        questions.append(
            {
                "assignmentQuestionId": str(aq.id),
                "ordinal": aq.ordinal,
                "questionVersionId": str(qv.id),
                "assignmentQuestionVersionId": str(aqv.id),
                "title": q.title if q else "",
                "maxScore": aqv.max_score,
                "gdbRequired": qv.gdb_required,
                "samples": [
                    {"testId": c.test_id, "inputKey": c.input_key, "expectedKey": c.expected_key}
                    for c in db.query(QuestionCase)
                    .filter(QuestionCase.question_version_id == qv.id, QuestionCase.kind == "sample")
                    .order_by(QuestionCase.ordinal.asc())
                    .all()
                ],
            }
        )
    return {
        "id": str(a.id),
        "courseId": str(a.course_id),
        "title": a.title,
        "opensAt": iso(a.opens_at),
        "dueAt": iso(a.due_at),
        "questions": questions,
    }


_NODE_HEALTH_CACHE: dict[str, tuple[float, bool]] = {}
_NODE_RESERVATION_LOCK = threading.Lock()
_NODE_RESERVATIONS = {"A": 0, "B": 0}
_NODE_IDE_RESERVATIONS = {"A": 0, "B": 0}


def node_healthy(node_id: str) -> bool:
    now = time.monotonic()
    cached = _NODE_HEALTH_CACHE.get(node_id)
    if cached and now - cached[0] < settings.node_health_ttl_seconds:
        return cached[1]
    ok = agent_health(node_id)
    _NODE_HEALTH_CACHE[node_id] = (now, ok)
    return ok


def choose_workspace_node(db: Session, mode: str) -> str:
    nodes = ["A"]
    if settings.agent_url_b:
        nodes.append("B")
    fenced = {
        row[0]
        for row in db.query(NodeFence.node_id).filter(NodeFence.fenced.is_(True)).all()
    }
    nodes = [node for node in nodes if node not in fenced]
    active = {
        node: int(
            db.query(func.count(LabSession.id))
            .filter(LabSession.node_id == node, LabSession.status.in_(LIVE_SESSION_STATES))
            .scalar()
            or 0
        )
        + int(_NODE_RESERVATIONS.get(node, 0))
        for node in nodes
    }
    capacity = max(1, settings.node_session_capacity)
    if len(nodes) == 1:
        if not node_healthy("A"):
            raise HTTPException(status_code=503, detail="agent unavailable")
        if active["A"] >= capacity:
            raise HTTPException(status_code=409, detail="node capacity full")
        return "A"
    healthy = [node for node in nodes if node_healthy(node)]
    if not healthy:
        raise HTTPException(status_code=503, detail="no agent available")
    available = [node for node in healthy if active[node] < capacity]
    if not available:
        raise HTTPException(status_code=409, detail="node capacity full")
    if mode == "ide":
        ide_active = {
            node: int(
                db.query(func.count(LabSession.id))
                .filter(
                    LabSession.node_id == node,
                    LabSession.status.in_(LIVE_SESSION_STATES),
                    LabSession.mode == "ide",
                )
                .scalar()
                or 0
            )
            + int(_NODE_IDE_RESERVATIONS.get(node, 0))
            for node in nodes
        }
        available = [node for node in available if ide_active[node] < max(1, settings.ide_quota)]
        if not available:
            raise HTTPException(status_code=409, detail="IDE_QUOTA_FULL")
        return sorted(available, key=lambda node: (ide_active[node], active[node], 0 if node == "B" else 1))[0]
    return sorted(available, key=lambda node: (active[node], 0 if node == "B" else 1))[0]


def reserve_workspace_node(db: Session, mode: str) -> str:
    with _NODE_RESERVATION_LOCK:
        node_id = choose_workspace_node(db, mode)
        _NODE_RESERVATIONS[node_id] = int(_NODE_RESERVATIONS.get(node_id, 0)) + 1
        if mode == "ide":
            _NODE_IDE_RESERVATIONS[node_id] = int(_NODE_IDE_RESERVATIONS.get(node_id, 0)) + 1
        return node_id


def release_workspace_node(node_id: str, mode: str) -> None:
    with _NODE_RESERVATION_LOCK:
        _NODE_RESERVATIONS[node_id] = max(0, int(_NODE_RESERVATIONS.get(node_id, 0)) - 1)
        if mode == "ide":
            _NODE_IDE_RESERVATIONS[node_id] = max(0, int(_NODE_IDE_RESERVATIONS.get(node_id, 0)) - 1)


def set_node_fence(db: Session, node_id: str, fenced: bool, reason: str, user: User) -> dict:
    if node_id not in {"A", "B"}:
        raise HTTPException(status_code=400, detail="invalid node id")
    row = db.get(NodeFence, node_id)
    if row is None:
        row = NodeFence(node_id=node_id, fenced=False)
        db.add(row)
    row.fenced = fenced
    row.reason = reason.strip()[:512]
    row.updated_by = user.id
    row.updated_at = now_utc()
    terminated = 0
    if fenced:
        now = now_utc()
        sessions = (
            db.query(LabSession)
            .filter(LabSession.node_id == node_id, LabSession.status.in_(ACTIVE_SESSION_STATES))
            .all()
        )
        for session in sessions:
            session.status = "terminated"
            session.updated_at = now
            clear_terminal_ticket(session)
            terminated += 1
    audit(
        db,
        user.id,
        "node.fence" if fenced else "node.unfence",
        "node",
        node_id,
        after={"fenced": fenced, "reason": row.reason, "terminatedSessions": terminated},
    )
    db.commit()
    return {"nodeId": node_id, "fenced": fenced, "terminatedSessions": terminated}


@app.post("/api/v1/teacher/nodes/{node_id}/fence")
def fence_node(
    node_id: str,
    payload: NodeFenceRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    return set_node_fence(db, node_id.upper(), True, payload.reason, user)


@app.post("/api/v1/teacher/nodes/{node_id}/unfence")
def unfence_node(
    node_id: str,
    payload: NodeFenceRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    return set_node_fence(db, node_id.upper(), False, payload.reason, user)


def launch_or_resume_session(
    db: Session,
    user: User,
    aq: AssignmentQuestion,
    aqv: AssignmentQuestionVersion,
    a: Assignment,
    mode: str,
    gdb: bool,
) -> dict:
    if mode not in ("terminal", "ide"):
        raise HTTPException(status_code=400, detail="invalid mode")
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
            ticket = issue_terminal_ticket(db, session)
            db.commit()
            return session_view(session, ticket)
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
                status=str(created.get("status", "running")),
                health={"agent": "ok"},
            )
        )
        session.status = "ready"
        session.updated_at = now_utc()
        ticket = issue_terminal_ticket(db, session)
        action = "session.resume" if was_stopped else "session.create"
        audit(db, user.id, action, "lab_session", str(session.id), a.course_id, after={"mode": mode, "gdb": gdb, "generation": session.generation})
        db.commit()
        return session_view(session, ticket)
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


def enqueue_auto_regrade(
    db: Session,
    user: User,
    aq: AssignmentQuestion,
    from_aqv: AssignmentQuestionVersion,
    to_aqv: AssignmentQuestionVersion,
    question_version: QuestionVersion,
    trigger: str,
    now: datetime,
) -> RegradeBatch:
    existing = (
        db.query(RegradeBatch)
        .filter(
            RegradeBatch.assignment_question_id == aq.id,
            RegradeBatch.to_assignment_question_version_id == to_aqv.id,
            RegradeBatch.trigger == trigger,
        )
        .first()
    )
    if existing:
        return existing
    submissions = (
        db.query(Submission)
        .filter(Submission.assignment_question_id == aq.id)
        .order_by(Submission.created_at.asc())
        .all()
    )
    batch = RegradeBatch(
        assignment_question_id=aq.id,
        from_assignment_question_version_id=from_aqv.id,
        to_assignment_question_version_id=to_aqv.id,
        trigger=trigger,
        status="done" if not submissions else "queued",
        total_submissions=len(submissions),
        created_by=user.id,
        finished_at=now if not submissions else None,
    )
    db.add(batch)
    db.flush()
    for submission in submissions:
        current = db.get(GradeRun, submission.current_grade_run_id) if submission.current_grade_run_id else None
        if current is None:
            current = (
                db.query(GradeRun)
                .filter(GradeRun.submission_id == submission.id)
                .order_by(GradeRun.queued_at.desc())
                .first()
            )
        if current is not None and current.question_version_id == question_version.id:
            rubric_snapshot = current.rubric_snapshot or {}
        else:
            rubric_snapshot = {
                "questionVersionId": str(question_version.id),
                "rubricVersion": question_version.rubric_version,
                "rubric": question_version.rubric or {},
                "maxScore": to_aqv.max_score,
            }
        db.add(
            GradeRun(
                submission_id=submission.id,
                node_id=submission.node_id,
                kind="auto_regrade",
                status="queued",
                assignment_question_version_id=to_aqv.id,
                question_version_id=question_version.id,
                rubric_version=to_aqv.rubric_version,
                rubric_snapshot=rubric_snapshot,
                regrade_batch_id=batch.id,
                params_seed=(current.params_seed if current else "seed") or "seed",
                image_digest=(current.image_digest if current else "") or "",
                result_schema=(current.result_schema if current else "2.0") or "2.0",
                max_score=to_aqv.max_score,
                queued_at=now,
            )
        )
    return batch


def clamp_final_total(auto_total: int, adjustment_total: int, course_max: int) -> int:
    return max(0, min(course_max, auto_total + adjustment_total))


def course_grade_questions(db: Session, course_id: uuid.UUID):
    return (
        db.query(AssignmentQuestion, Assignment, AssignmentQuestionVersion, QuestionVersion, Question)
        .join(Assignment, Assignment.id == AssignmentQuestion.assignment_id)
        .join(AssignmentQuestionVersion, AssignmentQuestionVersion.id == AssignmentQuestion.current_version_id)
        .join(QuestionVersion, QuestionVersion.id == AssignmentQuestionVersion.question_version_id)
        .join(Question, Question.id == QuestionVersion.question_id)
        .filter(
            Assignment.course_id == course_id,
            Assignment.status == "published",
            AssignmentQuestion.status == "active",
        )
        .order_by(Assignment.created_at.asc(), AssignmentQuestion.ordinal.asc())
        .all()
    )


def grade_adjustment_view(db: Session, adjustment: GradeAdjustment) -> dict:
    actor = db.get(User, adjustment.actor_id) if adjustment.actor_id else None
    return {
        "id": str(adjustment.id),
        "delta": adjustment.delta,
        "autoTotal": adjustment.auto_total,
        "adjustmentTotal": adjustment.adjustment_total,
        "courseMax": adjustment.course_max,
        "finalTotal": adjustment.final_total,
        "reason": adjustment.reason,
        "actorId": str(adjustment.actor_id) if adjustment.actor_id else None,
        "actorName": actor.display_name if actor else None,
        "createdAt": iso(adjustment.created_at),
    }


def build_course_gradebook(
    db: Session,
    course_id: uuid.UUID,
    only_user_id: Optional[uuid.UUID] = None,
) -> dict:
    course = db.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    question_rows = course_grade_questions(db, course_id)
    course_max = sum(row[2].max_score for row in question_rows)
    student_query = (
        db.query(User)
        .join(Enrollment, Enrollment.user_id == User.id)
        .filter(Enrollment.course_id == course_id, Enrollment.role == "student")
    )
    if only_user_id is not None:
        student_query = student_query.filter(User.id == only_user_id)
    students = student_query.order_by(User.username.asc()).all()

    per_question = []
    for aq, assignment, aqv, qv, question in question_rows:
        attempts: dict[uuid.UUID, int] = {}
        best: dict[uuid.UUID, tuple[int, datetime]] = {}
        submissions = db.query(Submission).filter(Submission.assignment_question_id == aq.id).all()
        for submission in submissions:
            attempts[submission.user_id] = attempts.get(submission.user_id, 0) + 1
            if not submission.current_grade_run_id:
                continue
            if (
                submission.due_at_snapshot
                and submission.created_at
                and as_utc(submission.created_at) > as_utc(submission.due_at_snapshot)
            ):
                continue
            run = db.get(GradeRun, submission.current_grade_run_id)
            if not run or run.status != "done" or run.score is None:
                continue
            current = best.get(submission.user_id)
            if (
                current is None
                or run.score > current[0]
                or (run.score == current[0] and as_utc(submission.created_at) < as_utc(current[1]))
            ):
                best[submission.user_id] = (run.score, submission.created_at)
        per_question.append((aq, assignment, aqv, qv, question, attempts, best))

    out_students = []
    for student in students:
        items = []
        auto_total = 0
        total_attempts = 0
        for aq, assignment, aqv, qv, question, attempts, best in per_question:
            best_value = best.get(student.id)
            best_score = best_value[0] if best_value else None
            if best_score is not None:
                auto_total += best_score
            item_attempts = attempts.get(student.id, 0)
            total_attempts += item_attempts
            items.append(
                {
                    "assignmentId": str(assignment.id),
                    "assignmentTitle": assignment.title,
                    "assignmentQuestionId": str(aq.id),
                    "questionTitle": question.title,
                    "maxScore": aqv.max_score,
                    "bestScore": best_score,
                    "attempts": item_attempts,
                }
            )
        adjustments = (
            db.query(GradeAdjustment)
            .filter(GradeAdjustment.course_id == course_id, GradeAdjustment.user_id == student.id)
            .order_by(GradeAdjustment.created_at.asc(), GradeAdjustment.id.asc())
            .all()
        )
        adjustment_total = sum(item.delta for item in adjustments)
        final_total = clamp_final_total(auto_total, adjustment_total, course_max)
        out_students.append(
            {
                "studentId": str(student.id),
                "username": student.username,
                "displayName": student.display_name,
                "autoTotal": auto_total,
                "adjustmentTotal": adjustment_total,
                "courseMax": course_max,
                "finalTotal": final_total,
                "attempts": total_attempts,
                "items": items,
                "adjustments": [grade_adjustment_view(db, item) for item in adjustments],
            }
        )
    return {
        "courseId": str(course.id),
        "courseCode": course.code,
        "courseTitle": course.title,
        "courseMax": course_max,
        "questions": [
            {
                "assignmentId": str(assignment.id),
                "assignmentTitle": assignment.title,
                "assignmentQuestionId": str(aq.id),
                "questionTitle": question.title,
                "maxScore": aqv.max_score,
            }
            for aq, assignment, aqv, qv, question in question_rows
        ],
        "students": out_students,
    }


def appeal_view(db: Session, appeal: Appeal) -> dict:
    submission = db.get(Submission, appeal.submission_id)
    student = db.get(User, appeal.student_id)
    handler = db.get(User, appeal.handler_id) if appeal.handler_id else None
    assignment = db.get(Assignment, submission.assignment_id) if submission else None
    aqv = db.get(AssignmentQuestionVersion, submission.assignment_question_version_id) if submission else None
    qv = db.get(QuestionVersion, aqv.question_version_id) if aqv else None
    question = db.get(Question, qv.question_id) if qv else None
    run = (
        db.get(GradeRun, submission.current_grade_run_id)
        if submission and submission.current_grade_run_id
        else None
    )
    return {
        "id": str(appeal.id),
        "submissionId": str(appeal.submission_id),
        "courseId": str(appeal.course_id),
        "assignmentQuestionId": str(appeal.assignment_question_id),
        "studentId": str(appeal.student_id),
        "username": student.username if student else None,
        "displayName": student.display_name if student else None,
        "attemptNo": submission.attempt_no if submission else None,
        "assignmentTitle": assignment.title if assignment else None,
        "questionTitle": question.title if question else None,
        "reason": appeal.reason,
        "target": appeal.target,
        "status": appeal.status,
        "handlerId": str(appeal.handler_id) if appeal.handler_id else None,
        "handlerName": handler.display_name if handler else None,
        "resolutionNote": appeal.resolution_note,
        "resolvedAt": iso(appeal.resolved_at),
        "regradeRunId": str(appeal.regrade_run_id) if appeal.regrade_run_id else None,
        "createdAt": iso(appeal.created_at),
        "updatedAt": iso(appeal.updated_at),
        "currentScore": run.score if run else None,
        "currentMaxScore": run.max_score if run else None,
        "currentRunStatus": run.status if run else None,
    }


def enqueue_manual_regrade(db: Session, submission: Submission, actor_id: uuid.UUID, reason: str) -> GradeRun:
    aq = db.get(AssignmentQuestion, submission.assignment_question_id)
    if not aq:
        raise HTTPException(status_code=404, detail="assignment question not found")
    aqv = current_aqv(db, aq)
    if not aqv:
        raise HTTPException(status_code=409, detail="question version unavailable")
    question_version = db.get(QuestionVersion, aqv.question_version_id)
    if not question_version:
        raise HTTPException(status_code=409, detail="question version unavailable")
    current = db.get(GradeRun, submission.current_grade_run_id) if submission.current_grade_run_id else None
    if current is None:
        current = (
            db.query(GradeRun)
            .filter(GradeRun.submission_id == submission.id)
            .order_by(GradeRun.queued_at.desc())
            .first()
        )
    now = now_utc()
    run = GradeRun(
        submission_id=submission.id,
        node_id=submission.node_id,
        kind="regrade",
        status="queued",
        assignment_question_version_id=aqv.id,
        question_version_id=aqv.question_version_id,
        rubric_version=aqv.rubric_version,
        rubric_snapshot={
            "questionVersionId": str(question_version.id),
            "rubricVersion": aqv.rubric_version,
            "rubric": question_version.rubric or {},
            "maxScore": aqv.max_score,
        },
        params_seed=(current.params_seed if current else "seed") or "seed",
        image_digest=(current.image_digest if current else "") or "",
        result_schema=(current.result_schema if current else "2.0") or "2.0",
        max_score=aqv.max_score,
        queued_at=now,
    )
    db.add(run)
    db.flush()
    db.add(
        GradeEvent(
            grade_run_id=run.id,
            seq=1,
            type="stage",
            student_payload={"runId": str(run.id), "stage": "queued", "seq": 1, "ts": iso(now)},
            teacher_payload={
                "runId": str(run.id),
                "stage": "queued",
                "seq": 1,
                "ts": iso(now),
                "reason": reason[:500],
                "actorId": str(actor_id),
            },
        )
    )
    return run


@app.post("/api/v1/assignment-questions/{aq_id}/sessions")
def create_session(
    aq_id: uuid.UUID,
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
    if not course_roles(db, user.id, a.course_id):
        raise HTTPException(status_code=403, detail="not enrolled")
    aqv = current_aqv(db, aq)
    if not aqv:
        raise HTTPException(status_code=409, detail="assignment question has no published version")
    return launch_or_resume_session(db, user, aq, aqv, a, payload.mode, payload.gdb)


@app.get("/api/v1/sessions/{session_id}")
def session_detail(
    session_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    session = db.get(LabSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="session not found")
    if session.user_id != user.id and not (current_role_set(db, user.id) & {"teacher", "admin"}):
        raise HTTPException(status_code=403, detail="forbidden")
    return session_view(session)


@app.post("/api/v1/sessions/{session_id}/resume")
def resume_session(
    session_id: uuid.UUID,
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
    aqv = current_aqv(db, aq)
    if not aqv:
        raise HTTPException(status_code=409, detail="assignment question has no published version")
    return launch_or_resume_session(db, user, aq, aqv, a, session.mode, session.gdb_enabled)


@app.delete("/api/v1/sessions/{session_id}")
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


@app.get("/api/v1/terminal/enter")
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
    session.terminal_ticket_consumed_at = now
    session.updated_at = now
    db.commit()
    target_path = f"/ide/{session.id}/" if session.mode == "ide" else f"/terminal/{session.id}/"
    response = RedirectResponse(url=target_path, status_code=303)
    response.set_cookie(
        key=settings.terminal_cookie_name,
        value=create_terminal_cookie(str(session.id), str(session.user_id), session.generation),
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/ide" if session.mode == "ide" else "/terminal",
        max_age=8 * 3600,
    )
    return response


@app.get("/api/v1/internal/terminal-auth")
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
    session = db.get(LabSession, payload.get("sid"))
    if not session or session.status not in TERMINAL_READY_STATES or str(session.user_id) != payload.get("sub"):
        return JSONResponse(status_code=401, content={"detail": "session unavailable"})
    if session.mode != expected_mode:
        return JSONResponse(status_code=401, content={"detail": "session mode mismatch"})
    if payload.get("gen") != session.generation:
        return JSONResponse(status_code=401, content={"detail": "session generation mismatch"})
    now = now_utc()
    if not session.updated_at or now - as_utc(session.updated_at) >= timedelta(seconds=60):
        session.updated_at = now
        db.commit()
    upstream = settings.agent_upstream_a
    if session.node_id == "B" and settings.agent_upstream_b:
        upstream = settings.agent_upstream_b
    response = JSONResponse(status_code=204, content=None)
    response.headers["X-Agent-Upstream"] = upstream
    return response


@app.get("/api/v1/assignments/{assignment_id}/progress")
def assignment_progress(
    assignment_id: uuid.UUID,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> dict:
    a = db.get(Assignment, assignment_id)
    if not a or not assignment_visible_to_student(db, user, a):
        raise HTTPException(status_code=404, detail="assignment not found")
    aqs = db.query(AssignmentQuestion).filter(
        AssignmentQuestion.assignment_id == a.id, AssignmentQuestion.status == "active"
    ).all()
    out = []
    for aq in aqs:
        submissions = db.query(Submission).filter(
            Submission.user_id == user.id, Submission.assignment_question_id == aq.id
        ).all()
        best = None
        latest = None
        for s in submissions:
            if latest is None or as_utc(s.created_at) > as_utc(latest.created_at):
                latest = s
            run = get_latest_run(db, s)
            if run and run.status == "done" and run.score is not None:
                if best is None or run.score > best:
                    best = run.score
        out.append(
            {
                "assignmentQuestionId": str(aq.id),
                "attempts": len(submissions),
                "bestScore": best,
                "latestSubmissionId": str(latest.id) if latest else None,
            }
        )
    return {"assignmentId": str(a.id), "questions": out}


@app.post("/api/v1/submissions", status_code=202)
def submit(
    payload: SubmitRequest,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> dict:
    aq = db.get(AssignmentQuestion, payload.assignment_question_id)
    if not aq or aq.status != "active":
        raise HTTPException(status_code=404, detail="assignment question not found")
    a = db.get(Assignment, aq.assignment_id)
    if not a or a.status != "published":
        raise HTTPException(status_code=404, detail="assignment not found")
    if not course_roles(db, user.id, a.course_id):
        raise HTTPException(status_code=403, detail="not enrolled")
    aqv = current_aqv(db, aq)
    if not aqv:
        raise HTTPException(status_code=409, detail="question version unavailable")
    session = db.get(LabSession, payload.lab_session_id)
    if not session or session.user_id != user.id or session.assignment_question_id != aq.id:
        raise HTTPException(status_code=404, detail="session not found")
    fingerprint = request_fingerprint(
        user.id, aq.id, aqv.id, aqv.question_version_id, session.id, session.generation
    )
    existing = db.query(Submission).filter(
        Submission.user_id == user.id,
        Submission.assignment_question_id == aq.id,
        Submission.idempotency_key == payload.idempotency_key,
    ).first()
    if existing:
        if existing.request_fingerprint != fingerprint:
            raise HTTPException(status_code=409, detail="idempotency key conflict")
        run = db.query(GradeRun).filter(GradeRun.submission_id == existing.id).order_by(GradeRun.queued_at.asc()).first()
        return {"submissionId": str(existing.id), "gradeRunId": str(run.id) if run else None, "status": "duplicate"}
    if session.status != "ready":
        raise HTTPException(status_code=409, detail="SESSION_NOT_READY")
    if now_utc() < as_utc(a.opens_at) if a.opens_at else False:
        raise HTTPException(status_code=403, detail="assignment not open")
    if a.due_at and now_utc() >= as_utc(a.due_at):
        raise HTTPException(status_code=403, detail="assignment closed")
    snapshot_payload = snapshot_sandbox(str(session.id), {}, node_id=session.node_id or "A")
    sha = snapshot_payload.get("sha256")
    if not sha:
        raise HTTPException(status_code=503, detail="snapshot failed")
    # Final transaction rechecks deadline.
    if now_utc() < as_utc(a.opens_at) if a.opens_at else False:
        raise HTTPException(status_code=403, detail="assignment not open")
    if a.due_at and now_utc() >= as_utc(a.due_at):
        raise HTTPException(status_code=403, detail="assignment closed")
    try:
        blob = db.query(SnapshotBlob).filter(SnapshotBlob.sha256 == sha).first()
        if blob is None:
            # Multiple students can submit byte-identical workspaces at the same
            # moment. Content-addressed blobs are shared, so insert idempotently
            # instead of letting a sha256 unique collision abort the submission.
            db.execute(
                pg_insert(SnapshotBlob)
                .values(
                    sha256=sha,
                    storage_key=snapshot_payload.get("storage_key", ""),
                    reliable_key=snapshot_payload.get("reliable_key"),
                    size=int(snapshot_payload.get("size", 0)),
                    manifest=snapshot_payload.get("manifest", {}),
                    reliable_status=snapshot_payload.get("reliable_status", "ok"),
                )
                .on_conflict_do_nothing(index_elements=["sha256"])
            )
            blob = db.query(SnapshotBlob).filter(SnapshotBlob.sha256 == sha).one()
        ws = db.get(Workspace, session.workspace_id)
        if ws is not None:
            # Serialize only submissions for this user/assignment workspace.
            # A global AssignmentQuestion row lock serializes every student and
            # can deadlock under classroom-sized concurrent submits.
            db.query(Workspace).filter(Workspace.id == ws.id).with_for_update().first()
        snap = WorkspaceSnapshot(
            workspace_id=session.workspace_id,
            user_id=user.id,
            assignment_question_id=aq.id,
            blob_id=blob.id,
            generation=session.generation,
        )
        db.add(snap)
        db.flush()
        max_attempt = db.query(func.coalesce(func.max(Submission.attempt_no), 0)).filter(
            Submission.assignment_question_id == aq.id, Submission.user_id == user.id
        ).scalar()
        submission = Submission(
            user_id=user.id,
            course_id=a.course_id,
            node_id=session.node_id,
            assignment_id=a.id,
            assignment_question_id=aq.id,
            assignment_question_version_id=aqv.id,
            question_version_id=aqv.question_version_id,
            snapshot_id=snap.id,
            attempt_no=int(max_attempt) + 1,
            idempotency_key=payload.idempotency_key,
            request_fingerprint=fingerprint,
            due_at_snapshot=a.due_at,
        )
        db.add(submission)
        db.flush()
        qv = db.get(QuestionVersion, aqv.question_version_id)
        run = GradeRun(
            submission_id=submission.id,
            node_id=session.node_id,
            kind="initial",
            status="queued",
            assignment_question_version_id=aqv.id,
            question_version_id=aqv.question_version_id,
            rubric_version=aqv.rubric_version,
            rubric_snapshot={"questionRubric": qv.rubric if qv else {}, "maxScore": aqv.max_score},
            params_seed=session.params_seed,
            max_score=aqv.max_score,
        )
        db.add(run)
        db.flush()
        db.add(
            GradeEvent(
                grade_run_id=run.id,
                seq=1,
                type="stage",
                student_payload={"runId": str(run.id), "stage": "queued", "seq": 1, "ts": iso(now_utc())},
                teacher_payload={"runId": str(run.id), "stage": "queued", "seq": 1, "ts": iso(now_utc())},
            )
        )
        if ws:
            ws.used_bytes = max(ws.used_bytes, blob.size)
        audit(db, user.id, "submission.create", "submission", str(submission.id), a.course_id, after={"attempt": submission.attempt_no})
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.query(Submission).filter(
            Submission.user_id == user.id,
            Submission.assignment_question_id == aq.id,
            Submission.idempotency_key == payload.idempotency_key,
        ).first()
        if existing and existing.request_fingerprint == fingerprint:
            run = db.query(GradeRun).filter(GradeRun.submission_id == existing.id).order_by(GradeRun.queued_at.asc()).first()
            return {"submissionId": str(existing.id), "gradeRunId": str(run.id) if run else None, "status": "duplicate"}
        raise HTTPException(status_code=409, detail="idempotency conflict")
    return {"submissionId": str(submission.id), "gradeRunId": str(run.id), "status": "queued"}


@app.get("/api/v1/submissions/{submission_id}")
def submission_detail(
    submission_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    submission = db.get(Submission, submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="submission not found")
    roles = current_role_set(db, user.id)
    teacher_view = bool(roles & {"teacher", "admin"})
    if not teacher_view and submission.user_id != user.id:
        raise HTTPException(status_code=403, detail="forbidden")
    if teacher_view:
        audit(
            db,
            user.id,
            "submission.view",
            "submission",
            str(submission.id),
            submission.course_id,
            after={"teacherView": True},
        )
        db.commit()
    return submission_view(db, submission, teacher_view)


@app.get("/api/v1/teacher/submissions/{submission_id}/snapshot")
def teacher_submission_snapshot(
    submission_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> FileResponse:
    submission = db.get(Submission, submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="submission not found")
    snapshot = db.get(WorkspaceSnapshot, submission.snapshot_id)
    blob = db.get(SnapshotBlob, snapshot.blob_id) if snapshot else None
    if not blob:
        raise HTTPException(status_code=404, detail="snapshot not found")
    path = Path(settings.data_root) / "snapshots" / f"{blob.sha256}.tar.zst"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="snapshot artifact not found")
    audit(
        db,
        user.id,
        "submission.snapshot.view",
        "submission",
        str(submission.id),
        submission.course_id,
        after={"teacherView": True, "sha256": blob.sha256},
    )
    db.commit()
    return FileResponse(path, media_type="application/zstd", filename=f"submission-{submission.id}.tar.zst")


@app.get("/api/v1/grade-runs/{run_id}")
def grade_run_detail(
    run_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    run = db.get(GradeRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="grade run not found")
    submission = db.get(Submission, run.submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="submission not found")
    roles = current_role_set(db, user.id)
    teacher_view = bool(roles & {"teacher", "admin"})
    if not teacher_view and submission.user_id != user.id:
        raise HTTPException(status_code=403, detail="forbidden")
    if teacher_view:
        audit(
            db,
            user.id,
            "grade_run.view",
            "grade_run",
            str(run.id),
            submission.course_id,
            after={"teacherView": True},
        )
        db.commit()
    return build_run_view(db, run, teacher_view)


@app.get("/api/v1/submissions/{submission_id}/events")
async def submission_events(
    submission_id: uuid.UUID,
    request: Request,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    submission = db.get(Submission, submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="submission not found")
    roles = current_role_set(db, user.id)
    teacher_view = bool(roles & {"teacher", "admin"})
    if not teacher_view and submission.user_id != user.id:
        raise HTTPException(status_code=403, detail="forbidden")
    if teacher_view:
        audit(
            db,
            user.id,
            "submission.events.view",
            "submission",
            str(submission.id),
            submission.course_id,
            after={"teacherView": True},
        )
        db.commit()
    run = get_latest_run(db, submission)
    if not run:
        raise HTTPException(status_code=404, detail="no grade run")
    run_id = str(run.id)
    last_seq = 0
    if last_event_id and ":" in last_event_id:
        rid, seq_text = last_event_id.rsplit(":", 1)
        if rid == run_id and seq_text.isdigit():
            last_seq = int(seq_text)

    async def event_stream():
        nonlocal last_seq
        last_heartbeat = asyncio.get_event_loop().time()
        while True:
            s = SessionLocal()
            try:
                events = (
                    s.query(GradeEvent)
                    .filter(GradeEvent.grade_run_id == run.id, GradeEvent.seq > last_seq)
                    .order_by(GradeEvent.seq.asc())
                    .limit(100)
                    .all()
                )
                current = s.get(GradeRun, run.id)
                current_status = current.status if current else "error"
            finally:
                s.close()
            for ev in events:
                payload = ev.teacher_payload if teacher_view and ev.teacher_payload else ev.student_payload
                data = json.dumps(payload, ensure_ascii=False)
                yield f"id: {run_id}:{ev.seq}\nevent: {ev.type}\ndata: {data}\n\n"
                last_seq = ev.seq
            now_loop = asyncio.get_event_loop().time()
            if current_status in RUN_TERMINAL_STATES and not events:
                break
            if now_loop - last_heartbeat >= 15:
                yield ": heartbeat\n\n"
                last_heartbeat = now_loop
            if request.is_disconnected():
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.get("/api/v1/teacher/submissions")
def teacher_submissions(
    assignmentId: uuid.UUID | None = None,
    assignment_question_id: uuid.UUID | None = None,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    q = db.query(Submission, User).join(User, User.id == Submission.user_id)
    if assignmentId:
        q = q.filter(Submission.assignment_id == assignmentId)
    if assignment_question_id:
        q = q.filter(Submission.assignment_question_id == assignment_question_id)
    rows = q.order_by(Submission.created_at.desc()).limit(200).all()
    out = []
    for s, u in rows:
        run = get_latest_run(db, s)
        out.append(
            {
                "submissionId": str(s.id),
                "studentId": str(u.id),
                "username": u.username,
                "displayName": u.display_name,
                "attemptNo": s.attempt_no,
                "assignmentId": str(s.assignment_id),
                "assignmentQuestionId": str(s.assignment_question_id),
                "createdAt": iso(s.created_at),
                "currentGradeRunId": str(s.current_grade_run_id) if s.current_grade_run_id else None,
                "run": build_run_view(db, run, True) if run else None,
            }
        )
    return out


@app.get("/api/v1/teacher/assignments")
def teacher_assignments(
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    rows = db.query(Assignment).order_by(Assignment.created_at.desc()).all()
    return [
        {
            "id": str(a.id),
            "courseId": str(a.course_id),
            "title": a.title,
            "status": a.status,
            "opensAt": iso(a.opens_at),
            "dueAt": iso(a.due_at),
            "scheduleVersion": a.schedule_version,
        }
        for a in rows
    ]


@app.post("/api/v1/teacher/assignments")
def create_assignment(
    payload: AssignmentCreateRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    course = db.get(Course, payload.course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    title = payload.title.strip()
    if not title or len(title) > 256:
        raise HTTPException(status_code=400, detail="title is required and must be <= 256 chars")
    opens_at = normalize_dt(payload.opens_at)
    due_at = normalize_dt(payload.due_at)
    if opens_at and due_at and due_at <= opens_at:
        raise HTTPException(status_code=400, detail="dueAt must be after opensAt")
    assignment = Assignment(
        course_id=course.id,
        title=title,
        status="draft",
        opens_at=opens_at,
        due_at=due_at,
        created_by=user.id,
    )
    db.add(assignment)
    db.flush()
    audit(
        db,
        user.id,
        "assignment.create",
        "assignment",
        str(assignment.id),
        course.id,
        after={"title": title, "opensAt": iso(opens_at), "dueAt": iso(due_at)},
    )
    db.commit()
    return {
        "id": str(assignment.id),
        "courseId": str(course.id),
        "title": assignment.title,
        "status": assignment.status,
        "opensAt": iso(assignment.opens_at),
        "dueAt": iso(assignment.due_at),
        "scheduleVersion": assignment.schedule_version,
    }


@app.get("/api/v1/teacher/assignments/{assignment_id}")
def teacher_assignment_detail(
    assignment_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    aqs = (
        db.query(AssignmentQuestion)
        .filter(AssignmentQuestion.assignment_id == assignment.id, AssignmentQuestion.status == "active")
        .order_by(AssignmentQuestion.ordinal.asc())
        .all()
    )
    questions = []
    for aq in aqs:
        aqv = current_aqv(db, aq)
        if not aqv:
            continue
        qv = db.get(QuestionVersion, aqv.question_version_id)
        q = db.get(Question, qv.question_id) if qv else None
        questions.append(
            {
                "assignmentQuestionId": str(aq.id),
                "ordinal": aq.ordinal,
                "status": aq.status,
                "title": q.title if q else "",
                "questionVersionId": str(aqv.question_version_id),
                "assignmentQuestionVersionId": str(aqv.id),
                "assignmentQuestionVersionStatus": aqv.status,
                "version": aqv.version,
                "maxScore": aqv.max_score,
                "gdbRequired": bool(qv.gdb_required) if qv else False,
            }
        )
    return {
        "id": str(assignment.id),
        "courseId": str(assignment.course_id),
        "title": assignment.title,
        "status": assignment.status,
        "opensAt": iso(assignment.opens_at),
        "dueAt": iso(assignment.due_at),
        "scheduleVersion": assignment.schedule_version,
        "questions": questions,
    }


@app.put("/api/v1/teacher/assignments/{assignment_id}/schedule")
def update_assignment_schedule(
    assignment_id: uuid.UUID,
    payload: ScheduleRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    provided = payload.model_fields_set & {"opens_at", "due_at"}
    if not provided:
        raise HTTPException(status_code=400, detail="opensAt or dueAt is required")
    before = {"opensAt": iso(assignment.opens_at), "dueAt": iso(assignment.due_at)}
    if "opens_at" in payload.model_fields_set:
        assignment.opens_at = normalize_dt(payload.opens_at)
    if "due_at" in payload.model_fields_set:
        assignment.due_at = normalize_dt(payload.due_at)
    if assignment.opens_at and assignment.due_at and as_utc(assignment.due_at) <= as_utc(assignment.opens_at):
        raise HTTPException(status_code=400, detail="dueAt must be after opensAt")
    assignment.schedule_version += 1
    assignment.updated_at = now_utc()
    after = {"opensAt": iso(assignment.opens_at), "dueAt": iso(assignment.due_at)}
    audit(
        db,
        user.id,
        "assignment.schedule",
        "assignment",
        str(assignment.id),
        assignment.course_id,
        before=before,
        after={**after, "scheduleVersion": assignment.schedule_version, "reason": payload.reason},
    )
    db.commit()
    return {"id": str(assignment.id), **after, "scheduleVersion": assignment.schedule_version}


@app.put("/api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}")
def update_assignment_question(
    assignment_id: uuid.UUID,
    aq_id: uuid.UUID,
    payload: AssignmentQuestionUpdateRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    if assignment.status not in ("draft", "published"):
        raise HTTPException(status_code=409, detail="assignment is not editable")
    aq = db.get(AssignmentQuestion, aq_id)
    if not aq or aq.assignment_id != assignment.id:
        raise HTTPException(status_code=404, detail="assignment question not found")
    if aq.status != "active":
        raise HTTPException(status_code=409, detail="assignment question is archived")
    if payload.question_version_id is None and payload.max_score is None:
        raise HTTPException(status_code=400, detail="questionVersionId or maxScore is required")
    current = current_aqv(db, aq)
    if not current:
        raise HTTPException(status_code=409, detail="assignment question has no published version")
    current_qv = db.get(QuestionVersion, current.question_version_id)
    if not current_qv:
        raise HTTPException(status_code=409, detail="current question version missing")
    new_qv = current_qv
    if payload.question_version_id is not None:
        new_qv = db.get(QuestionVersion, payload.question_version_id)
        if not new_qv:
            raise HTTPException(status_code=404, detail="question version not found")
        if new_qv.status != "published":
            raise HTTPException(status_code=409, detail="question version is not published")
        if new_qv.question_id != current_qv.question_id:
            raise HTTPException(status_code=400, detail="question version must belong to the same question")
    new_max_score = payload.max_score if payload.max_score is not None else current.max_score
    if new_qv.id == current_qv.id and new_max_score == current.max_score:
        raise HTTPException(status_code=400, detail="no effective change")
    now = now_utc()
    if assignment.status == "draft":
        current.question_version_id = new_qv.id
        current.max_score = new_max_score
        current.rubric_version = new_qv.rubric_version
        current.status = "draft"
        current.published_at = None
        invalidated = invalidate_question_sessions(db, aq.id, now)
        audit(
            db,
            user.id,
            "assignment_question.update",
            "assignment_question",
            str(aq.id),
            assignment.course_id,
            before={"questionVersionId": str(current_qv.id), "maxScore": current.max_score},
            after={
                "questionVersionId": str(new_qv.id),
                "maxScore": new_max_score,
                "version": current.version,
                "trigger": "draft_edit",
                "invalidatedSessions": invalidated,
            },
        )
        db.commit()
        return {
            "assignmentQuestionId": str(aq.id),
            "assignmentQuestionVersionId": str(current.id),
            "version": current.version,
            "questionVersionId": str(new_qv.id),
            "maxScore": new_max_score,
            "regradeBatchId": None,
            "regradeStatus": "not_applicable",
            "totalSubmissions": 0,
            "invalidatedSessions": invalidated,
        }
    max_version = (
        db.query(func.max(AssignmentQuestionVersion.version))
        .filter(AssignmentQuestionVersion.assignment_question_id == aq.id)
        .scalar()
        or 0
    )
    new_aqv = AssignmentQuestionVersion(
        assignment_question_id=aq.id,
        version=int(max_version) + 1,
        question_version_id=new_qv.id,
        max_score=new_max_score,
        rubric_version=new_qv.rubric_version,
        status="published",
        created_by=user.id,
        published_at=now,
    )
    db.add(new_aqv)
    db.flush()
    aq.current_version_id = new_aqv.id
    invalidated = invalidate_question_sessions(db, aq.id, now)
    trigger = "question_change" if new_qv.id != current_qv.id else "max_score_change"
    batch = enqueue_auto_regrade(db, user, aq, current, new_aqv, new_qv, trigger, now)
    audit(
        db,
        user.id,
        "assignment_question.update",
        "assignment_question",
        str(aq.id),
        assignment.course_id,
        before={
            "assignmentQuestionVersionId": str(current.id),
            "questionVersionId": str(current_qv.id),
            "maxScore": current.max_score,
        },
        after={
            "assignmentQuestionVersionId": str(new_aqv.id),
            "questionVersionId": str(new_qv.id),
            "maxScore": new_max_score,
            "version": new_aqv.version,
            "trigger": trigger,
            "regradeBatchId": str(batch.id),
            "invalidatedSessions": invalidated,
        },
    )
    db.commit()
    return {
        "assignmentQuestionId": str(aq.id),
        "assignmentQuestionVersionId": str(new_aqv.id),
        "version": new_aqv.version,
        "questionVersionId": str(new_qv.id),
        "maxScore": new_max_score,
        "regradeBatchId": str(batch.id),
        "regradeStatus": batch.status,
        "totalSubmissions": batch.total_submissions,
        "invalidatedSessions": invalidated,
    }


@app.post("/api/v1/teacher/assignments/{assignment_id}/questions")
def add_assignment_question(
    assignment_id: uuid.UUID,
    payload: AssignmentQuestionAddRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    if assignment.status not in ("draft", "published"):
        raise HTTPException(status_code=409, detail="assignment is not editable")
    if payload.question_id is None and payload.question_version_id is None:
        raise HTTPException(status_code=400, detail="questionId or questionVersionId is required")
    if payload.question_version_id is not None:
        qv = db.get(QuestionVersion, payload.question_version_id)
        if not qv:
            raise HTTPException(status_code=404, detail="question version not found")
        if qv.status != "published":
            raise HTTPException(status_code=409, detail="question version is not published")
        if payload.question_id is not None and qv.question_id != payload.question_id:
            raise HTTPException(status_code=400, detail="questionId does not match questionVersionId")
    else:
        qv = (
            db.query(QuestionVersion)
            .filter(
                QuestionVersion.question_id == payload.question_id,
                QuestionVersion.status == "published",
            )
            .order_by(QuestionVersion.version.desc())
            .first()
        )
        if not qv:
            raise HTTPException(status_code=409, detail="question has no published version")
    for existing_aq in (
        db.query(AssignmentQuestion)
        .filter(AssignmentQuestion.assignment_id == assignment.id, AssignmentQuestion.status == "active")
        .all()
    ):
        existing_aqv = current_aqv(db, existing_aq)
        if not existing_aqv:
            continue
        existing_qv = db.get(QuestionVersion, existing_aqv.question_version_id)
        if existing_qv and existing_qv.question_id == qv.question_id:
            raise HTTPException(status_code=409, detail="question is already in the assignment")
    max_score = payload.max_score if payload.max_score is not None else qv.max_score
    now = now_utc()
    max_ordinal = (
        db.query(func.max(AssignmentQuestion.ordinal))
        .filter(AssignmentQuestion.assignment_id == assignment.id)
        .scalar()
    )
    aq = AssignmentQuestion(
        assignment_id=assignment.id,
        ordinal=int(max_ordinal) + 1 if max_ordinal is not None else 0,
        status="active",
    )
    db.add(aq)
    db.flush()
    aqv = AssignmentQuestionVersion(
        assignment_question_id=aq.id,
        version=1,
        question_version_id=qv.id,
        max_score=max_score,
        rubric_version=qv.rubric_version,
        status="published" if assignment.status == "published" else "draft",
        created_by=user.id,
        published_at=now if assignment.status == "published" else None,
    )
    db.add(aqv)
    db.flush()
    aq.current_version_id = aqv.id
    assignment.updated_at = now
    audit(
        db,
        user.id,
        "assignment_question.add",
        "assignment_question",
        str(aq.id),
        assignment.course_id,
        after={
            "assignmentId": str(assignment.id),
            "questionVersionId": str(qv.id),
            "maxScore": max_score,
            "ordinal": aq.ordinal,
            "assignmentQuestionVersionId": str(aqv.id),
        },
    )
    db.commit()
    return {
        "assignmentQuestionId": str(aq.id),
        "assignmentQuestionVersionId": str(aqv.id),
        "assignmentId": str(assignment.id),
        "ordinal": aq.ordinal,
        "questionVersionId": str(qv.id),
        "maxScore": max_score,
        "status": aqv.status,
    }


@app.delete("/api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}")
def archive_assignment_question(
    assignment_id: uuid.UUID,
    aq_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    aq = db.get(AssignmentQuestion, aq_id)
    if not aq or aq.assignment_id != assignment.id:
        raise HTTPException(status_code=404, detail="assignment question not found")
    if aq.status == "archived":
        return {"ok": True, "assignmentQuestionId": str(aq.id), "status": "archived"}
    now = now_utc()
    aq.status = "archived"
    assignment.updated_at = now
    invalidated = invalidate_question_sessions(db, aq.id, now)
    audit(
        db,
        user.id,
        "assignment_question.archive",
        "assignment_question",
        str(aq.id),
        assignment.course_id,
        after={"assignmentId": str(assignment.id), "invalidatedSessions": invalidated},
    )
    db.commit()
    return {"ok": True, "assignmentQuestionId": str(aq.id), "status": "archived", "invalidatedSessions": invalidated}


@app.post("/api/v1/teacher/assignments/{assignment_id}/publish")
def publish_assignment(
    assignment_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    if assignment.status == "published":
        return teacher_assignment_detail(assignment_id, user, db)
    if assignment.status != "draft":
        raise HTTPException(status_code=409, detail="assignment cannot be published")
    active_aqs = (
        db.query(AssignmentQuestion)
        .filter(AssignmentQuestion.assignment_id == assignment.id, AssignmentQuestion.status == "active")
        .all()
    )
    if not active_aqs:
        raise HTTPException(status_code=409, detail="assignment has no active questions")
    now = now_utc()
    for aq in active_aqs:
        aqv = current_aqv(db, aq)
        if aqv is None:
            raise HTTPException(status_code=409, detail="assignment question has no version")
        if aqv.status == "draft":
            aqv.status = "published"
            aqv.published_at = now
    assignment.status = "published"
    assignment.updated_at = now
    audit(
        db,
        user.id,
        "assignment.publish",
        "assignment",
        str(assignment.id),
        assignment.course_id,
        after={"questions": len(active_aqs)},
    )
    db.commit()
    return teacher_assignment_detail(assignment_id, user, db)


@app.post("/api/v1/submissions/{submission_id}/appeals", status_code=201)
def create_appeal(
    submission_id: uuid.UUID,
    payload: AppealCreateRequest,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> dict:
    submission = db.get(Submission, submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="submission not found")
    if submission.user_id != user.id:
        raise HTTPException(status_code=403, detail="forbidden")
    reason = payload.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="reason is required")
    appeal = Appeal(
        submission_id=submission.id,
        course_id=submission.course_id,
        assignment_question_id=submission.assignment_question_id,
        student_id=user.id,
        reason=reason,
        target=payload.target,
        status="open",
    )
    db.add(appeal)
    db.flush()
    audit(
        db,
        user.id,
        "appeal.create",
        "appeal",
        str(appeal.id),
        submission.course_id,
        after={"submissionId": str(submission.id), "target": payload.target},
    )
    db.commit()
    return appeal_view(db, appeal)


@app.get("/api/v1/submissions/{submission_id}/appeals")
def list_submission_appeals(
    submission_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    submission = db.get(Submission, submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="submission not found")
    roles = current_role_set(db, user.id)
    teacher_view = bool(roles & {"teacher", "admin"})
    if not teacher_view and submission.user_id != user.id:
        raise HTTPException(status_code=403, detail="forbidden")
    appeals = (
        db.query(Appeal)
        .filter(Appeal.submission_id == submission.id)
        .order_by(Appeal.created_at.desc())
        .all()
    )
    return [appeal_view(db, appeal) for appeal in appeals]


@app.get("/api/v1/teacher/appeals")
def teacher_appeals(
    status: str | None = None,
    courseId: uuid.UUID | None = None,
    studentId: uuid.UUID | None = None,
    limit: int = 200,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    if status and status not in {"open", "upheld", "rejected", "regraded"}:
        raise HTTPException(status_code=422, detail="invalid appeal status")
    q = db.query(Appeal)
    if status:
        q = q.filter(Appeal.status == status)
    if courseId:
        q = q.filter(Appeal.course_id == courseId)
    if studentId:
        q = q.filter(Appeal.student_id == studentId)
    rows = q.order_by(Appeal.created_at.desc()).limit(max(1, min(limit, 200))).all()
    return [appeal_view(db, appeal) for appeal in rows]


@app.get("/api/v1/teacher/appeals/{appeal_id}")
def teacher_appeal_detail(
    appeal_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    appeal = db.get(Appeal, appeal_id)
    if not appeal:
        raise HTTPException(status_code=404, detail="appeal not found")
    return appeal_view(db, appeal)


@app.post("/api/v1/teacher/appeals/{appeal_id}")
def resolve_appeal(
    appeal_id: uuid.UUID,
    payload: AppealResolveRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    appeal = db.get(Appeal, appeal_id)
    if not appeal:
        raise HTTPException(status_code=404, detail="appeal not found")
    if appeal.status != "open":
        raise HTTPException(status_code=409, detail="appeal already resolved")
    note = payload.note.strip()
    if not note:
        raise HTTPException(status_code=422, detail="note is required")
    now = now_utc()
    before = {"status": appeal.status}
    run = None
    if payload.action == "regrade":
        submission = db.get(Submission, appeal.submission_id)
        if not submission:
            raise HTTPException(status_code=409, detail="submission unavailable")
        run = enqueue_manual_regrade(db, submission, user.id, note)
        appeal.regrade_run_id = run.id
    status_map = {"uphold": "upheld", "reject": "rejected", "regrade": "regraded"}
    appeal.status = status_map[payload.action]
    appeal.handler_id = user.id
    appeal.resolution_note = note
    appeal.resolved_at = now
    appeal.updated_at = now
    audit(
        db,
        user.id,
        "appeal.resolve",
        "appeal",
        str(appeal.id),
        appeal.course_id,
        before=before,
        after={
            "status": appeal.status,
            "action": payload.action,
            "regradeRunId": str(run.id) if run else None,
        },
    )
    db.commit()
    return appeal_view(db, appeal)


@app.post("/api/v1/teacher/submissions/{submission_id}/regrades")
def manual_regrade(
    submission_id: uuid.UUID,
    payload: ManualRegradeRequest | None = None,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    submission = db.get(Submission, submission_id)
    if not submission:
        raise HTTPException(status_code=404, detail="submission not found")
    reason = (payload.reason.strip() if payload and payload.reason else "") or "manual regrade"
    current = db.get(GradeRun, submission.current_grade_run_id) if submission.current_grade_run_id else None
    run = enqueue_manual_regrade(db, submission, user.id, reason)
    audit(
        db,
        user.id,
        "submission.regrade",
        "submission",
        str(submission.id),
        submission.course_id,
        before={
            "currentGradeRunId": str(submission.current_grade_run_id) if submission.current_grade_run_id else None,
            "score": current.score if current else None,
        },
        after={"runId": str(run.id), "kind": run.kind, "reason": reason[:500]},
    )
    db.commit()
    return {"submissionId": str(submission.id), "runId": str(run.id), "status": "queued", "kind": "regrade"}


@app.get("/api/v1/teacher/courses/{course_id}/gradebook")
def teacher_course_gradebook(
    course_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    return build_course_gradebook(db, course_id)


@app.post("/api/v1/teacher/grade-adjustments", status_code=201)
def create_grade_adjustment(
    payload: GradeAdjustmentCreateRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    reason = payload.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="reason is required")
    if payload.delta == 0:
        raise HTTPException(status_code=422, detail="delta must be non-zero")
    course = db.get(Course, payload.course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    student = db.get(User, payload.student_id)
    if not student:
        raise HTTPException(status_code=404, detail="student not found")
    enrollment = (
        db.query(Enrollment)
        .filter(
            Enrollment.course_id == course.id,
            Enrollment.user_id == student.id,
            Enrollment.role == "student",
        )
        .first()
    )
    if not enrollment:
        raise HTTPException(status_code=404, detail="student not enrolled in course")
    book = build_course_gradebook(db, course.id, only_user_id=student.id)
    if not book["students"]:
        raise HTTPException(status_code=404, detail="student not enrolled in course")
    row = book["students"][0]
    new_adjustment_total = row["adjustmentTotal"] + payload.delta
    final_total = clamp_final_total(row["autoTotal"], new_adjustment_total, book["courseMax"])
    adjustment = GradeAdjustment(
        course_id=course.id,
        user_id=student.id,
        actor_id=user.id,
        auto_total=row["autoTotal"],
        adjustment_total=new_adjustment_total,
        course_max=book["courseMax"],
        delta=payload.delta,
        final_total=final_total,
        reason=reason,
    )
    db.add(adjustment)
    db.flush()
    audit(
        db,
        user.id,
        "grade_adjustment.create",
        "grade_adjustment",
        str(adjustment.id),
        course.id,
        before={
            "studentId": str(student.id),
            "autoTotal": row["autoTotal"],
            "adjustmentTotal": row["adjustmentTotal"],
            "finalTotal": row["finalTotal"],
        },
        after={
            "studentId": str(student.id),
            "autoTotal": row["autoTotal"],
            "adjustmentTotal": new_adjustment_total,
            "finalTotal": final_total,
            "delta": payload.delta,
        },
    )
    db.commit()
    return {
        "adjustment": grade_adjustment_view(db, adjustment),
        "student": {
            "studentId": str(student.id),
            "autoTotal": row["autoTotal"],
            "adjustmentTotal": new_adjustment_total,
            "courseMax": book["courseMax"],
            "finalTotal": final_total,
        },
    }


@app.get("/api/v1/courses/{course_id}/my-grade")
def my_course_grade(
    course_id: uuid.UUID,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> dict:
    course = db.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    if not course_roles(db, user.id, course.id):
        raise HTTPException(status_code=403, detail="not enrolled")
    book = build_course_gradebook(db, course.id, only_user_id=user.id)
    if not book["students"]:
        raise HTTPException(status_code=403, detail="not enrolled")
    return {
        "courseId": book["courseId"],
        "courseCode": book["courseCode"],
        "courseTitle": book["courseTitle"],
        "courseMax": book["courseMax"],
        "questions": book["questions"],
        "student": book["students"][0],
    }

def export_media_type(path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if suffix == ".csv":
        return "text/csv; charset=utf-8"
    if suffix == ".zip":
        return "application/zip"
    return "application/octet-stream"


def can_access_export(db: Session, user: User, job: ExportJob) -> bool:
    roles = current_role_set(db, user.id)
    if roles & {"teacher", "admin"}:
        return True
    return job.requested_by == user.id


@app.post("/api/v1/exports", status_code=202)
def create_export(
    payload: ExportCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    roles = current_role_set(db, user.id)
    privileged = bool(roles & {"teacher", "admin"})
    if not privileged and "student" not in roles:
        raise HTTPException(status_code=403, detail="forbidden")
    course = db.get(Course, payload.course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    student_filter = payload.student_id
    if not privileged:
        if payload.type not in {"gradebook", "submissions"}:
            raise HTTPException(status_code=403, detail="students may export only own gradebook or submissions")
        if student_filter and student_filter != user.id:
            raise HTTPException(status_code=403, detail="forbidden")
        if not course_roles(db, user.id, course.id):
            raise HTTPException(status_code=403, detail="not enrolled")
        student_filter = user.id
    elif student_filter:
        if not db.get(User, student_filter):
            raise HTTPException(status_code=404, detail="student not found")

    assignment = None
    assignment_question = None
    if payload.assignment_id:
        assignment = db.get(Assignment, payload.assignment_id)
        if not assignment or assignment.course_id != course.id:
            raise HTTPException(status_code=422, detail="assignment is not in course")
    if payload.assignment_question_id:
        assignment_question = db.get(AssignmentQuestion, payload.assignment_question_id)
        if not assignment_question:
            raise HTTPException(status_code=404, detail="assignment question not found")
        owner_assignment = db.get(Assignment, assignment_question.assignment_id)
        if not owner_assignment or owner_assignment.course_id != course.id:
            raise HTTPException(status_code=422, detail="assignment question is not in course")
        if assignment and assignment.id != owner_assignment.id:
            raise HTTPException(status_code=422, detail="assignment question is not in assignment")
        assignment = assignment or owner_assignment
    if payload.type == "question":
        if not assignment_question:
            raise HTTPException(status_code=422, detail="assignmentQuestionId is required for question export")
        if assignment_question.status != "active" or assignment is None or assignment.status != "published":
            raise HTTPException(status_code=422, detail="assignment question is not active")

    filters = {}
    if student_filter:
        filters["studentId"] = str(student_filter)
    if payload.assignment_id:
        filters["assignmentId"] = str(payload.assignment_id)
    if payload.assignment_question_id:
        filters["assignmentQuestionId"] = str(payload.assignment_question_id)
    now = now_utc()
    job = ExportJob(
        requested_by=user.id,
        course_id=course.id,
        type=payload.type,
        format=payload.format,
        filters=filters,
        status="queued",
        data_cutoff_at=now,
    )
    db.add(job)
    db.flush()
    audit(
        db,
        user.id,
        "export.create",
        "export_job",
        str(job.id),
        course.id,
        after={"type": payload.type, "format": payload.format, "filters": filters},
    )
    db.commit()
    return export_view(job)


@app.get("/api/v1/exports/{export_id}")
def export_detail(
    export_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    job = db.get(ExportJob, export_id)
    if not job:
        raise HTTPException(status_code=404, detail="export not found")
    if not can_access_export(db, user, job):
        raise HTTPException(status_code=403, detail="forbidden")
    return export_view(job)


@app.get("/api/v1/exports/{export_id}/download")
def download_export(
    export_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    job = db.get(ExportJob, export_id)
    if not job:
        raise HTTPException(status_code=404, detail="export not found")
    if not can_access_export(db, user, job):
        raise HTTPException(status_code=403, detail="forbidden")
    if job.status != "done" or not job.file_key:
        raise HTTPException(status_code=409, detail="export not ready")
    if job.expires_at and now_utc() >= as_utc(job.expires_at):
        raise HTTPException(status_code=410, detail="export expired")
    path = export_file_path(job)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="export file not found")
    audit(
        db,
        user.id,
        "export.download",
        "export_job",
        str(job.id),
        job.course_id,
        after={"fileName": job.file_name},
    )
    db.commit()
    return FileResponse(path, filename=job.file_name or path.name, media_type=export_media_type(path))


@app.post("/api/v1/exports/{export_id}/retry")
def retry_export(
    export_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    job = db.get(ExportJob, export_id)
    if not job:
        raise HTTPException(status_code=404, detail="export not found")
    if not can_access_export(db, user, job):
        raise HTTPException(status_code=403, detail="forbidden")
    if job.status != "failed":
        raise HTTPException(status_code=409, detail="only failed exports can be retried")
    before = {"status": job.status, "error": job.error}
    job.status = "queued"
    job.error = None
    job.file_key = None
    job.file_name = None
    job.row_count = 0
    job.started_at = None
    job.finished_at = None
    job.expires_at = None
    job.data_cutoff_at = now_utc()
    audit(
        db,
        user.id,
        "export.retry",
        "export_job",
        str(job.id),
        job.course_id,
        before=before,
        after={"status": "queued"},
    )
    db.commit()
    return export_view(job)
def latest_runs_by_submission(runs: list[GradeRun]) -> list[GradeRun]:
    latest: dict[uuid.UUID, GradeRun] = {}
    for run in runs:
        current = latest.get(run.submission_id)
        if current is None or (
            (as_utc(run.queued_at), str(run.id)) > (as_utc(current.queued_at), str(current.id))
        ):
            latest[run.submission_id] = run
    return sorted(latest.values(), key=lambda item: as_utc(item.queued_at))


@app.get("/api/v1/teacher/regrade-batches/{batch_id}")
def get_regrade_batch(
    batch_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    batch = db.get(RegradeBatch, batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="regrade batch not found")
    all_runs = (
        db.query(GradeRun)
        .filter(GradeRun.regrade_batch_id == batch.id)
        .order_by(GradeRun.queued_at.asc(), GradeRun.id.asc())
        .all()
    )
    runs = latest_runs_by_submission(all_runs)
    total = len(runs)
    completed = sum(1 for r in runs if r.status == "done")
    failed = sum(1 for r in runs if r.status in {"error", "timeout", "cancelled"})
    active = total - completed - failed
    if total == 0:
        status = "done"
    elif active > 0:
        status = "running" if completed + failed > 0 else "queued"
    elif failed == 0:
        status = "done"
    elif completed == 0:
        status = "failed"
    else:
        status = "partial_failed"
    batch.status = status
    batch.completed = completed
    batch.failed = failed
    batch.total_submissions = total
    if active == 0:
        batch.finished_at = batch.finished_at or now_utc()
    db.commit()
    rows = []
    for run in runs:
        submission = db.get(Submission, run.submission_id)
        student = db.get(User, submission.user_id) if submission else None
        rows.append(
            {
                "runId": str(run.id),
                "submissionId": str(run.submission_id),
                "studentId": str(student.id) if student else None,
                "username": student.username if student else None,
                "displayName": student.display_name if student else None,
                "attemptNo": submission.attempt_no if submission else None,
                "status": run.status,
                "score": run.score,
                "maxScore": run.max_score,
                "errorKind": run.error_code,
                "createdAt": iso(run.queued_at),
                "finishedAt": iso(run.finished_at),
            }
        )
    return {
        "id": str(batch.id),
        "assignmentQuestionId": str(batch.assignment_question_id),
        "fromAssignmentQuestionVersionId": str(batch.from_assignment_question_version_id) if batch.from_assignment_question_version_id else None,
        "toAssignmentQuestionVersionId": str(batch.to_assignment_question_version_id),
        "trigger": batch.trigger,
        "status": status,
        "totalSubmissions": total,
        "completed": completed,
        "failed": failed,
        "active": active,
        "totalRuns": len(all_runs),
        "retryCount": max(0, len(all_runs) - total),
        "createdAt": iso(batch.created_at),
        "startedAt": iso(batch.started_at),
        "finishedAt": iso(batch.finished_at),
        "lastError": batch.last_error,
        "runs": rows,
    }


@app.post("/api/v1/teacher/regrade-batches/{batch_id}/retry")
def retry_regrade_batch(
    batch_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    batch = (
        db.query(RegradeBatch)
        .filter(RegradeBatch.id == batch_id)
        .with_for_update()
        .first()
    )
    if not batch:
        raise HTTPException(status_code=404, detail="regrade batch not found")
    all_runs = (
        db.query(GradeRun)
        .filter(GradeRun.regrade_batch_id == batch.id)
        .order_by(GradeRun.queued_at.asc(), GradeRun.id.asc())
        .all()
    )
    latest = latest_runs_by_submission(all_runs)
    if any(run.status in {"queued", "running"} for run in latest):
        raise HTTPException(status_code=409, detail="batch has active runs")
    latest_by_submission = {run.submission_id: run for run in latest}
    to_aqv = db.get(AssignmentQuestionVersion, batch.to_assignment_question_version_id)
    if not to_aqv:
        raise HTTPException(status_code=409, detail="target assignment question version unavailable")
    question_version = db.get(QuestionVersion, to_aqv.question_version_id)
    if not question_version:
        raise HTTPException(status_code=409, detail="target question version unavailable")
    submissions = (
        db.query(Submission)
        .filter(
            Submission.assignment_question_id == batch.assignment_question_id,
            Submission.created_at <= batch.created_at,
        )
        .order_by(Submission.created_at.asc())
        .all()
    )
    now = now_utc()
    created: list[GradeRun] = []
    for submission in submissions:
        previous = latest_by_submission.get(submission.id)
        if previous is not None and previous.status == "done":
            continue
        if previous is not None and previous.status not in {"error", "timeout", "cancelled"}:
            continue
        if previous is not None and previous.rubric_snapshot:
            rubric_snapshot = previous.rubric_snapshot
        else:
            rubric_snapshot = {
                "questionVersionId": str(question_version.id),
                "rubricVersion": to_aqv.rubric_version,
                "rubric": question_version.rubric or {},
                "maxScore": to_aqv.max_score,
            }
        run = GradeRun(
            submission_id=submission.id,
            node_id=submission.node_id,
            kind="auto_regrade",
            status="queued",
            assignment_question_version_id=to_aqv.id,
            question_version_id=to_aqv.question_version_id,
            rubric_version=to_aqv.rubric_version,
            rubric_snapshot=rubric_snapshot,
            regrade_batch_id=batch.id,
            params_seed=(previous.params_seed if previous else "seed") or "seed",
            image_digest=(previous.image_digest if previous else "") or "",
            result_schema=(previous.result_schema if previous else "2.0") or "2.0",
            max_score=to_aqv.max_score,
            queued_at=now,
        )
        db.add(run)
        db.flush()
        created.append(run)
    if not created:
        raise HTTPException(status_code=409, detail="no retryable submissions")
    assignment = db.get(Assignment, db.get(AssignmentQuestion, batch.assignment_question_id).assignment_id)
    before = {
        "status": batch.status,
        "completed": batch.completed,
        "failed": batch.failed,
        "totalSubmissions": batch.total_submissions,
    }
    batch.status = "queued"
    batch.finished_at = None
    batch.last_error = None
    batch.started_at = batch.started_at or now
    audit(
        db,
        user.id,
        "regrade.retry",
        "regrade_batch",
        str(batch.id),
        assignment.course_id if assignment else None,
        before=before,
        after={"newRuns": len(created), "runIds": [str(run.id) for run in created]},
    )
    db.commit()
    return get_regrade_batch(batch_id, user, db)
