"""Phase 1 throttle + gradebook metadata tests.

These exercise the real routes against an in-memory SQLite database with the
agent/snapshot calls stubbed out.  They cover the server-side enforcement that
must hold even when a student bypasses the frontend countdown.
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))


@compiles(JSONB, "sqlite")
def _compile_jsonb(element, compiler, **kw):
    return "JSON"


@compiles(PGUUID, "sqlite")
def _compile_uuid(element, compiler, **kw):
    return "CHAR(36)"


from app import models  # noqa: E402
import app.modules.grading.service as grading_service  # noqa: E402
import app.modules.sessions.router as sessions_router  # noqa: E402
import app.modules.submissions.router as submissions_router  # noqa: E402
import app.security as security  # noqa: E402
import app.services.action_throttle as action_throttle  # noqa: E402
from app.db import Base  # noqa: E402
from app.main import app  # noqa: E402
from app.shared.time import now_utc  # noqa: E402

TABLES = [
    models.Role.__table__,
    models.User.__table__,
    models.UserRole.__table__,
    models.Course.__table__,
    models.Enrollment.__table__,
    models.Question.__table__,
    models.QuestionVersion.__table__,
    models.Assignment.__table__,
    models.AssignmentQuestion.__table__,
    models.AssignmentQuestionVersion.__table__,
    models.Workspace.__table__,
    models.LabSession.__table__,
    models.SessionProcess.__table__,
    models.ActionLock.__table__,
    models.SnapshotBlob.__table__,
    models.WorkspaceSnapshot.__table__,
    models.Submission.__table__,
    models.GradeRun.__table__,
    models.TestResult.__table__,
    models.GradeAdjustment.__table__,
    models.GradeEvent.__table__,
    models.AuditLog.__table__,
    models.IdempotencyRecord.__table__,
]


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine, tables=TABLES)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    state = {"user": None}

    def fake_current_user(request=None, credentials=None, db=None):
        return state["user"]

    app.dependency_overrides[security.get_db] = override_get_db
    app.dependency_overrides[security.get_current_user] = fake_current_user

    # Avoid Docker/agent calls while keeping route logic intact.
    monkeypatch.setattr(
        submissions_router,
        "capture_snapshot",
        lambda session: {"sha256": "a" * 64, "size": 1},
    )

    def fake_store(db, payload):
        blob = db.query(models.SnapshotBlob).filter(models.SnapshotBlob.sha256 == payload["sha256"]).first()
        if blob is None:
            blob = models.SnapshotBlob(sha256=payload["sha256"], storage_key="snap", size=1)
            db.add(blob)
            db.flush()
        return blob

    monkeypatch.setattr(submissions_router, "store_snapshot_blob", fake_store)
    monkeypatch.setattr(
        sessions_router,
        "compile_sandbox",
        lambda sid, node_id=None: {
            "command": ["make"],
            "exit_code": 0,
            "stdout": "ok",
            "stderr": "",
            "timed_out": False,
        },
    )
    monkeypatch.setattr(
        sessions_router,
        "run_sandbox",
        lambda sid, sample_id=None, node_id=None: {
            "command": ["sched"],
            "exit_code": 0,
            "stdout": "out",
            "stderr": "",
            "timed_out": False,
            "timeout_seconds": 10,
            "sample_id": sample_id or "s1",
        },
    )
    monkeypatch.setattr(action_throttle.settings, "student_run_cooldown_seconds", 3)
    monkeypatch.setattr(action_throttle.settings, "student_compile_cooldown_seconds", 3)
    monkeypatch.setattr(action_throttle.settings, "student_submit_cooldown_seconds", 15)
    monkeypatch.setattr(action_throttle.settings, "student_submit_max_in_flight", 1)

    client = TestClient(app)
    try:
        yield SimpleNamespace(engine=engine, Session=session_factory, client=client, state=state)
    finally:
        app.dependency_overrides.pop(security.get_db, None)
        app.dependency_overrides.pop(security.get_current_user, None)
        client.close()
        engine.dispose()


def _user_snapshot(user):
    return SimpleNamespace(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        is_active=True,
    )


def seed_env(env, *, extra_roles=()):
    with env.Session() as db:
        role_codes = ["student", "teacher", "admin"]
        roles = {}
        for code in role_codes:
            role = db.query(models.Role).filter(models.Role.code == code).first()
            if role is None:
                role = models.Role(code=code, name=code)
                db.add(role)
                db.flush()
            roles[code] = role
        student = models.User(
            username="student1",
            display_name="Student One",
            password_hash="x",
            is_active=True,
        )
        teacher = models.User(
            username="teacher1",
            display_name="Teacher One",
            password_hash="x",
            is_active=True,
        )
        db.add_all([student, teacher])
        db.flush()
        db.add(models.UserRole(user_id=student.id, role_id=roles["student"].id))
        db.add(models.UserRole(user_id=teacher.id, role_id=roles["teacher"].id))
        for code in extra_roles:
            db.add(models.UserRole(user_id=teacher.id, role_id=roles[code].id))
        course = models.Course(code="OS101", title="OS", term="2026-2027-1", status="active")
        db.add(course)
        db.flush()
        db.add(models.Enrollment(course_id=course.id, user_id=student.id, role="student"))
        db.add(models.Enrollment(course_id=course.id, user_id=teacher.id, role="teacher"))
        question = models.Question(
            slug="os-sched",
            title="Scheduler",
            category_id=uuid.uuid4(),
            status="published",
        )
        db.add(question)
        db.flush()
        qv = models.QuestionVersion(
            question_id=question.id,
            version=1,
            title="Scheduler",
            content_hash="hash",
            max_score=100,
            status="published",
            package_path="",
        )
        db.add(qv)
        db.flush()
        now = now_utc()
        assignment = models.Assignment(
            course_id=course.id,
            title="Lab 1",
            status="published",
            opens_at=now - timedelta(days=1),
            due_at=now + timedelta(days=1),
        )
        db.add(assignment)
        db.flush()
        aq = models.AssignmentQuestion(
            assignment_id=assignment.id,
            ordinal=0,
            status="active",
        )
        db.add(aq)
        db.flush()
        aqv = models.AssignmentQuestionVersion(
            assignment_question_id=aq.id,
            version=1,
            question_version_id=qv.id,
            max_score=100,
            rubric_version="r1",
            status="published",
        )
        db.add(aqv)
        db.flush()
        aq.current_version_id = aqv.id
        workspace = models.Workspace(
            user_id=student.id,
            course_id=course.id,
            assignment_question_id=aq.id,
        )
        db.add(workspace)
        db.flush()
        session = models.LabSession(
            user_id=student.id,
            course_id=course.id,
            assignment_id=assignment.id,
            assignment_question_id=aq.id,
            assignment_question_version_id=aqv.id,
            question_version_id=qv.id,
            workspace_id=workspace.id,
            generation=1,
            params_seed="seed",
            mode="terminal",
            status="ready",
            node_id="A",
        )
        db.add(session)
        db.commit()
        return SimpleNamespace(
            student=_user_snapshot(student),
            teacher=_user_snapshot(teacher),
            course_id=course.id,
            assignment_id=assignment.id,
            aq_id=aq.id,
            aqv_id=aqv.id,
            qv_id=qv.id,
            session_id=session.id,
            workspace_id=workspace.id,
        )


def _submit(env, ctx, key):
    return env.client.post(
        "/api/v1/submissions",
        json={
            "assignmentQuestionId": str(ctx.aq_id),
            "labSessionId": str(ctx.session_id),
            "idempotencyKey": key,
        },
    )


def test_submit_throttle_in_flight_cooldown_and_idempotency(env):
    ctx = seed_env(env)
    env.state["user"] = ctx.student

    first = _submit(env, ctx, "k1")
    assert first.status_code == 202
    assert first.json()["status"] == "queued"

    # Idempotent replay is answered before any throttle check.
    replay = _submit(env, ctx, "k1")
    assert replay.status_code == 202
    assert replay.json()["status"] == "duplicate"

    # A queued/running grade run blocks another submission for the same question.
    blocked = _submit(env, ctx, "k2")
    assert blocked.status_code == 409
    assert blocked.json()["detail"] == "GRADE_IN_FLIGHT"
    assert blocked.headers.get("X-Active-Run-Id")

    state = env.client.get(f"/api/v1/assignment-questions/{ctx.aq_id}/submit-state")
    assert state.status_code == 200
    assert state.json()["activeRunId"] is not None
    assert state.json()["submitCooldownSeconds"] == 15

    # Finish the run, then the cooldown still rejects rapid resubmission.
    with env.Session() as db:
        run = db.query(models.GradeRun).order_by(models.GradeRun.queued_at.asc()).first()
        run.status = "done"
        run.score = 100
        run.finished_at = now_utc()
        db.commit()

    cooled = _submit(env, ctx, "k3")
    assert cooled.status_code == 429
    assert cooled.json()["detail"]["code"] == "RATE_LIMITED"
    assert cooled.json()["detail"]["action"] == "submit"
    assert int(cooled.headers["Retry-After"]) >= 1

    state = env.client.get(f"/api/v1/assignment-questions/{ctx.aq_id}/submit-state")
    assert state.status_code == 200
    assert state.json()["activeRunId"] is None
    assert state.json()["nextSubmitAllowedAt"] is not None

    # Age the last submission beyond the cooldown and the request passes again.
    with env.Session() as db:
        submission = db.query(models.Submission).order_by(models.Submission.created_at.asc()).first()
        submission.created_at = now_utc() - timedelta(minutes=5)
        db.commit()

    accepted = _submit(env, ctx, "k4")
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["status"] == "queued"


def test_staff_student_is_exempt_from_submit_and_run_throttle(env):
    ctx = seed_env(env, extra_roles=("student",))
    env.state["user"] = ctx.teacher
    with env.Session() as db:
        enrollment = (
            db.query(models.Enrollment)
            .filter(models.Enrollment.course_id == ctx.course_id, models.Enrollment.user_id == ctx.teacher.id)
            .one()
        )
        enrollment.role = "student"
        workspace = db.get(models.Workspace, ctx.workspace_id)
        workspace.user_id = ctx.teacher.id
        session = db.get(models.LabSession, ctx.session_id)
        session.user_id = ctx.teacher.id
        db.commit()

    first = _submit(env, ctx, "staff-k1")
    assert first.status_code == 202, first.text
    # Teacher+student skips both in-flight and cooldown checks.
    second = _submit(env, ctx, "staff-k2")
    assert second.status_code == 202, second.text
    assert second.json()["status"] == "queued"

    run1 = env.client.post(f"/api/v1/sessions/{ctx.session_id}/run", json={})
    assert run1.status_code == 200, run1.text
    run2 = env.client.post(f"/api/v1/sessions/{ctx.session_id}/run", json={})
    assert run2.status_code == 200, run2.text


def test_run_and_compile_throttle_lock_and_session_state(env):
    ctx = seed_env(env)
    env.state["user"] = ctx.student

    first = env.client.post(f"/api/v1/sessions/{ctx.session_id}/run", json={})
    assert first.status_code == 200
    assert first.json()["stage"] == "run"

    cooled = env.client.post(f"/api/v1/sessions/{ctx.session_id}/run", json={})
    assert cooled.status_code == 429
    assert cooled.json()["detail"]["code"] == "RATE_LIMITED"
    assert cooled.json()["detail"]["action"] == "run"
    assert int(cooled.headers["Retry-After"]) >= 1

    detail = env.client.get(f"/api/v1/sessions/{ctx.session_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["runBusy"] is False
    assert body["runCooldownSeconds"] == 3
    assert body["nextRunAllowedAt"] is not None

    # An existing lock blocks concurrent work regardless of cooldown.
    with env.Session() as db:
        for process in db.query(models.SessionProcess).all():
            process.created_at = now_utc() - timedelta(minutes=5)
        db.add(
            models.ActionLock(
                scope_key=action_throttle.action_scope(db.get(models.LabSession, ctx.session_id)),
                token="held-by-another-request",
                expires_at=now_utc() + timedelta(seconds=60),
            )
        )
        db.commit()

    busy = env.client.post(f"/api/v1/sessions/{ctx.session_id}/run", json={})
    assert busy.status_code == 429
    assert busy.json()["detail"]["code"] == "ACTION_IN_PROGRESS"

    detail = env.client.get(f"/api/v1/sessions/{ctx.session_id}")
    assert detail.status_code == 200
    assert detail.json()["runBusy"] is True

    with env.Session() as db:
        db.query(models.ActionLock).delete()
        for process in db.query(models.SessionProcess).all():
            process.created_at = now_utc() - timedelta(minutes=5)
        db.commit()

    compiled = env.client.post(f"/api/v1/sessions/{ctx.session_id}/compile")
    assert compiled.status_code == 200

    # Compile and run share the same workbench cooldown.
    after_compile = env.client.post(f"/api/v1/sessions/{ctx.session_id}/run", json={})
    assert after_compile.status_code == 429
    assert after_compile.json()["detail"]["action"] == "run"

    # The lock taken by the completed request was released.
    detail = env.client.get(f"/api/v1/sessions/{ctx.session_id}")
    assert detail.json()["runBusy"] is False


def test_gradebook_items_include_best_latest_and_active_metadata(env):
    ctx = seed_env(env)
    now = now_utc()
    due = now + timedelta(days=1)
    with env.Session() as db:
        assignment = db.get(models.Assignment, ctx.assignment_id)
        assignment.due_at = due
        db.commit()

        submissions = []
        runs = []
        for attempt, score, status in ((1, 60, "done"), (2, 85, "done"), (3, 50, "done"), (4, None, "queued")):
            submission = models.Submission(
                user_id=ctx.student.id,
                course_id=ctx.course_id,
                node_id="A",
                assignment_id=ctx.assignment_id,
                assignment_question_id=ctx.aq_id,
                assignment_question_version_id=ctx.aqv_id,
                question_version_id=ctx.qv_id,
                snapshot_id=uuid.uuid4(),
                attempt_no=attempt,
                idempotency_key=f"gradebook-{attempt}",
                request_fingerprint="fp",
                due_at_snapshot=due,
                created_at=now - timedelta(minutes=10 - attempt),
            )
            db.add(submission)
            db.flush()
            run = models.GradeRun(
                submission_id=submission.id,
                node_id="A",
                kind="initial",
                status=status,
                assignment_question_version_id=ctx.aqv_id,
                question_version_id=ctx.qv_id,
                max_score=100,
                score=score,
                queued_at=now - timedelta(minutes=10 - attempt),
                finished_at=None if status != "done" else now - timedelta(minutes=9 - attempt),
            )
            db.add(run)
            db.flush()
            submission.current_grade_run_id = run.id if status == "done" else None
            submissions.append(submission)
            runs.append(run)
        db.commit()

        book = grading_service.build_course_gradebook(
            db, ctx.course_id, only_user_id=ctx.student.id, student_visible=True
        )

    assert book["courseMax"] == 100
    assert len(book["students"]) == 1
    student = book["students"][0]
    assert student["autoTotal"] == 85
    assert student["attempts"] == 4
    item = student["items"][0]
    assert item["bestScore"] == 85
    assert item["bestAttemptNo"] == 2
    assert item["bestSubmissionId"] == str(submissions[1].id)
    assert item["bestAt"] is not None
    assert item["latestAttemptNo"] == 4
    assert item["latestStatus"] == "queued"
    assert item["hasActiveRun"] is True
    assert item["dueAt"] == due.isoformat()
    assert item["opensAt"] is not None
