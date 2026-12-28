"""Seed helpers for M03 Phase 2A PostgreSQL fault-safety tests.

These helpers only create realistic database rows needed to drive the real
API/Worker functions under test.  They never monkeypatch or reimplement any
M03 business rule.
"""
from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
API_DIR = ROOT / "services" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

os.environ.setdefault("JWT_SECRET", "test-jwt-secret-" + "x" * 48)
os.environ.setdefault("AGENT_TOKEN", "test-agent-token-" + "y" * 48)

import app.models as models  # noqa: E402


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_role(db, code: str) -> models.Role:
    role = db.query(models.Role).filter(models.Role.code == code).first()
    if role is None:
        role = models.Role(code=code, name=code)
        db.add(role)
        db.flush()
    return role


def create_user(db, username: str, roles=("student",)):
    role_rows = [_ensure_role(db, code) for code in roles]
    user = models.User(
        username=username,
        display_name=username,
        password_hash="m03-test-hash",
        must_change_password=False,
        is_active=True,
        session_epoch=0,
    )
    db.add(user)
    db.flush()
    for role in role_rows:
        db.add(models.UserRole(user_id=user.id, role_id=role.id))
    db.flush()
    return user


def create_learning_base(
    env,
    *,
    username: str = "student1",
    create_workspace: bool = False,
    session_status: str | None = None,
    node_id: str = "A",
    mode: str = "terminal",
    ticket: bool = False,
):
    """Create one complete course/question/assignment context and a student.

    ``session_status`` requires ``create_workspace=True``.  A session row is
    only created when ``session_status`` is supplied, so callers can choose
    between "new session" (no workspace/session), "workspace only" (worker
    tests), and "existing session" (resume/fence tests).
    """
    if session_status is not None and not create_workspace:
        raise ValueError("session_status requires create_workspace=True")

    with env.Session() as db:
        student = create_user(db, username, ("student",))
        admin = create_user(db, "admin-" + username, ("admin",))
        course = models.Course(code="M03-" + username, title="M03 course", term="2026-2027-1", status="active")
        db.add(course)
        db.flush()
        category = models.QuestionCategory(code="M03-" + username, name="M03 category")
        db.add(category)
        db.flush()
        question = models.Question(slug="m03-" + username, title="M03 question", category_id=category.id, status="published")
        db.add(question)
        db.flush()
        snapshot = {
            "id": str(uuid.uuid4()),
            "code": "cpp-toolchain",
            "version": 1,
            "name": "test profile",
            "description": "",
            "terminalImage": "example.invalid/terminal:v1",
            "ideImage": "example.invalid/ide:v1",
            "toolchainImage": "example.invalid/toolchain:v1",
        }
        question_version = models.QuestionVersion(
            question_id=question.id,
            version=1,
            title="M03 question",
            content_hash=uuid.uuid4().hex + uuid.uuid4().hex,
            max_score=100,
            rubric={},
            rubric_version="r1",
            env_profile="cpp-toolchain",
            env_profile_snapshot=snapshot,
            gdb_required=False,
            status="published",
            package_path="",
        )
        db.add(question_version)
        db.flush()
        assignment = models.Assignment(
            course_id=course.id,
            title="M03 assignment",
            status="published",
            schedule_version=1,
            created_by=admin.id,
        )
        db.add(assignment)
        db.flush()
        aq = models.AssignmentQuestion(
            assignment_id=assignment.id,
            ordinal=0,
            status="active",
            current_version_id=None,
        )
        db.add(aq)
        db.flush()
        aqv = models.AssignmentQuestionVersion(
            assignment_question_id=aq.id,
            version=1,
            question_version_id=question_version.id,
            max_score=100,
            rubric_version="r1",
            status="published",
            created_by=admin.id,
        )
        db.add(aqv)
        db.flush()
        aq.current_version_id = aqv.id
        jti = str(uuid.uuid4())
        db.add(
            models.AuthSession(
                user_id=student.id,
                jti=jti,
                refresh_token_id=None,
                expires_at=utcnow() + timedelta(hours=1),
                revoked_at=None,
            )
        )

        workspace_id = None
        session_id = None
        instance_id = None

        if create_workspace:
            workspace = models.Workspace(
                user_id=student.id,
                course_id=course.id,
                node_id=node_id,
                assignment_question_id=aq.id,
                quota_bytes=1024 * 1024 * 1024,
                used_bytes=0,
                status="active",
            )
            db.add(workspace)
            db.flush()
            workspace_id = workspace.id

            if session_status is not None:
                lab_session = models.LabSession(
                    user_id=student.id,
                    course_id=course.id,
                    assignment_id=assignment.id,
                    assignment_question_id=aq.id,
                    assignment_question_version_id=aqv.id,
                    question_version_id=question_version.id,
                    workspace_id=workspace.id,
                    generation=1,
                    params_seed="m03-seed",
                    mode=mode,
                    gdb_enabled=False,
                    status=session_status,
                    node_id=node_id,
                )
                if ticket:
                    lab_session.terminal_ticket_hash = "ticket-hash-" + uuid.uuid4().hex
                    lab_session.terminal_ticket_expires_at = utcnow() + timedelta(seconds=60)
                    lab_session.terminal_ticket_consumed_at = None
                db.add(lab_session)
                db.flush()
                session_id = lab_session.id
                instance_status = {
                    "ready": "running",
                    "idle": "running",
                    "stopped": "stopped",
                    "terminated": "stopped",
                    "creating": "creating",
                    "failed": "stopped",
                }.get(session_status, "stopped")
                instance = models.SandboxInstance(
                    session_id=lab_session.id,
                    generation=1,
                    node_id=node_id,
                    container_id="container-" + str(lab_session.id),
                    host_port=20000,
                    profile_digest="sha256:" + uuid.uuid4().hex + uuid.uuid4().hex,
                    mode=mode,
                    gdb_enabled=False,
                    status=instance_status,
                    health={"agent": "ok"},
                )
                db.add(instance)
                db.flush()
                instance_id = instance.id

        db.commit()
        return SimpleNamespace(
            user_id=student.id,
            admin_id=admin.id,
            username=username,
            jti=jti,
            course_id=course.id,
            question_id=question.id,
            question_version_id=question_version.id,
            assignment_id=assignment.id,
            assignment_question_id=aq.id,
            aqv_id=aqv.id,
            workspace_id=workspace_id,
            session_id=session_id,
            instance_id=instance_id,
            node_id=node_id,
        )


def add_session_for_new_user(
    env,
    base,
    username: str,
    *,
    session_status: str = "ready",
    node_id: str = "A",
    ticket: bool = False,
):
    """Add another student's workspace/session on the same course/question."""
    with env.Session() as db:
        user = create_user(db, username, ("student",))
        workspace = models.Workspace(
            user_id=user.id,
            course_id=base.course_id,
            node_id=node_id,
            assignment_question_id=base.assignment_question_id,
            quota_bytes=1024 * 1024 * 1024,
            used_bytes=0,
            status="active",
        )
        db.add(workspace)
        db.flush()
        lab_session = models.LabSession(
            user_id=user.id,
            course_id=base.course_id,
            assignment_id=base.assignment_id,
            assignment_question_id=base.assignment_question_id,
            assignment_question_version_id=base.aqv_id,
            question_version_id=base.question_version_id,
            workspace_id=workspace.id,
            generation=1,
            params_seed="m03-seed-extra",
            mode="terminal",
            gdb_enabled=False,
            status=session_status,
            node_id=node_id,
        )
        if ticket:
            lab_session.terminal_ticket_hash = "ticket-hash-" + uuid.uuid4().hex
            lab_session.terminal_ticket_expires_at = utcnow() + timedelta(seconds=60)
        db.add(lab_session)
        db.flush()
        instance = models.SandboxInstance(
            session_id=lab_session.id,
            generation=1,
            node_id=node_id,
            container_id="container-" + str(lab_session.id),
            host_port=20001,
            profile_digest="sha256:" + uuid.uuid4().hex + uuid.uuid4().hex,
            mode="terminal",
            gdb_enabled=False,
            status="running" if session_status in {"ready", "idle"} else "stopped",
            health={"agent": "ok"},
        )
        db.add(instance)
        jti = str(uuid.uuid4())
        db.add(
            models.AuthSession(
                user_id=user.id,
                jti=jti,
                refresh_token_id=None,
                expires_at=utcnow() + timedelta(hours=1),
                revoked_at=None,
            )
        )
        db.commit()
        return SimpleNamespace(
            user_id=user.id,
            jti=jti,
            workspace_id=workspace.id,
            session_id=lab_session.id,
            instance_id=instance.id,
        )


def seed_grade_run(
    env,
    base,
    *,
    status: str = "queued",
    node_id: str = "A",
    lease_token: str | None = None,
    lease_expires_at=None,
    attempts: int = 0,
    worker_id: str | None = None,
    max_score: int = 100,
    params_seed: str = "m03-grade-seed",
):
    """Create a Submission + snapshot + GradeRun for a base with a workspace."""
    if base.workspace_id is None:
        raise ValueError("seed_grade_run requires create_workspace=True")
    with env.Session() as db:
        sha = uuid.uuid4().hex + uuid.uuid4().hex
        blob = models.SnapshotBlob(
            sha256=sha,
            storage_key="/tmp/m03-" + sha,
            reliable_key=None,
            size=1,
            manifest={},
            reliable_status="ok",
            ref_count=1,
        )
        db.add(blob)
        db.flush()
        snapshot = models.WorkspaceSnapshot(
            workspace_id=base.workspace_id,
            user_id=base.user_id,
            assignment_question_id=base.assignment_question_id,
            blob_id=blob.id,
            generation=1,
        )
        db.add(snapshot)
        db.flush()
        submission = models.Submission(
            user_id=base.user_id,
            course_id=base.course_id,
            node_id=node_id,
            assignment_id=base.assignment_id,
            assignment_question_id=base.assignment_question_id,
            assignment_question_version_id=base.aqv_id,
            question_version_id=base.question_version_id,
            snapshot_id=snapshot.id,
            attempt_no=1,
            idempotency_key="m03-idem-" + uuid.uuid4().hex,
            request_fingerprint="m03-fingerprint",
            due_at_snapshot=None,
            current_grade_run_id=None,
        )
        db.add(submission)
        db.flush()
        run = models.GradeRun(
            submission_id=submission.id,
            kind="initial",
            status=status,
            worker_id=worker_id,
            node_id=node_id,
            lease_token=lease_token,
            lease_expires_at=lease_expires_at,
            attempts=attempts,
            assignment_question_version_id=base.aqv_id,
            question_version_id=base.question_version_id,
            rubric_version="r1",
            rubric_snapshot={},
            params_seed=params_seed,
            max_score=max_score,
            image_digest="",
            result_schema="2.0",
        )
        db.add(run)
        db.flush()
        db.commit()
        return SimpleNamespace(
            run_id=run.id,
            submission_id=submission.id,
            snapshot_id=snapshot.id,
            blob_id=blob.id,
            snapshot_sha256=sha,
        )


def worker_result(points: int = 10, max_points: int = 10) -> dict:
    """A minimal successful Agent grading response accepted by process_run."""
    return {
        "result": {
            "status": "done",
            "tests": [
                {
                    "test_id": "m03_validation",
                    "kind": "validation",
                    "layer": "L1",
                    "status": "pass",
                    "points": points,
                    "max_points": max_points,
                    "message": "",
                    "detail": {},
                }
            ],
        },
        "image_digest": "a" * 64,
    }
