import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, func, or_, text
from sqlalchemy.orm import Session

from .infrastructure.agent_client import delete_sandbox, grade_run, health_sandbox, stop_sandbox
from .config import get_settings, validate_runtime_secrets
from .db import SessionLocal
from .env_profiles import resolve_profile_snapshot, selected_image
from .exports import process_export_job
from .state_rules import run_belongs_to_current_version
from .services.node_scheduler import lock_node_fence
from .models import (
    AssignmentQuestion,
    AuditLog,
    ExportJob,
    GradeEvent,
    GradeRun,
    LabSession,
    NodeFence,
    QuestionCase,
    QuestionVersion,
    SnapshotBlob,
    Submission,
    TestResult,
    WorkspaceSnapshot,
)

WORKER_ID = os.environ.get("WORKER_ID", "worker-A")
WORKER_NODE = os.environ.get("WORKER_NODE", os.environ.get("NODE_ID", "A"))
REAP_SESSIONS = os.environ.get("REAP_SESSIONS", "1").lower() not in {"0", "false", "no"}
PROCESS_EXPORTS = os.environ.get("PROCESS_EXPORTS", "1").lower() not in {"0", "false", "no"}
LEASE_SECONDS = int(os.environ.get("GRADE_LEASE_SECONDS", "600"))
SESSION_IDLE_SECONDS = int(os.environ.get("SESSION_IDLE_SECONDS", "900"))
SESSION_DESTROY_SECONDS = int(os.environ.get("SESSION_DESTROY_SECONDS", "7200"))
REAP_INTERVAL_SECONDS = int(os.environ.get("SESSION_REAP_INTERVAL_SECONDS", "30"))
GRADE_EVENT_RETENTION_DAYS = int(os.environ.get("GRADE_EVENT_RETENTION_DAYS", "7"))
GRADE_EVENT_REAP_INTERVAL_SECONDS = int(os.environ.get("GRADE_EVENT_REAP_INTERVAL_SECONDS", "3600"))
PACKAGE_SYNC_RETRIES = int(os.environ.get("GRADE_PACKAGE_SYNC_RETRIES", "45"))
PACKAGE_SYNC_RETRY_SECONDS = float(os.environ.get("GRADE_PACKAGE_SYNC_RETRY_SECONDS", "2"))
REAP_LOCK_KEY = 76190231


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def clear_ticket(session: LabSession) -> None:
    session.terminal_ticket_hash = None
    session.terminal_ticket_expires_at = None
    session.terminal_ticket_consumed_at = None


def audit_session(db: Session, session: LabSession, action: str, details: dict) -> None:
    db.add(
        AuditLog(
            actor_id=None,
            action=action,
            resource_type="lab_session",
            resource_id=str(session.id),
            course_id=session.course_id,
            request_id=WORKER_ID,
            after_summary=details,
            result="ok",
        )
    )


def reap_sessions() -> None:
    db = SessionLocal()
    locked = False
    try:
        locked = bool(db.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": REAP_LOCK_KEY}).scalar())
        if not locked:
            return
        now = utcnow()
        idle_cutoff = now - timedelta(seconds=SESSION_IDLE_SECONDS)
        active = (
            db.query(LabSession)
            .filter(LabSession.status.in_(["ready", "idle"]), LabSession.updated_at < idle_cutoff)
            .all()
        )
        for session in active:
            try:
                health = health_sandbox(str(session.id), node_id=session.node_id or "A")
            except Exception as exc:
                print(f"reaper: health failed {session.id}: {exc}", flush=True)
                continue
            last_raw = health.get("last_activity_at")
            last_activity = None
            if last_raw is not None:
                try:
                    last_activity = datetime.fromtimestamp(float(last_raw), tz=timezone.utc)
                except (TypeError, ValueError, OSError):
                    last_activity = None
            db_activity = as_utc(session.updated_at)
            if last_activity is None:
                last_activity = db_activity
            if last_activity > db_activity:
                session.updated_at = last_activity
                db.commit()
            latest_activity = max(db_activity, last_activity)
            if now - latest_activity < timedelta(seconds=SESSION_IDLE_SECONDS):
                continue
            try:
                stop_sandbox(str(session.id), node_id=session.node_id or "A")
            except Exception as exc:
                print(f"reaper: stop failed {session.id}: {exc}", flush=True)
                db.rollback()
                continue
            session.status = "stopped"
            session.updated_at = now
            clear_ticket(session)
            audit_session(db, session, "session.idle_stop", {"idleSeconds": SESSION_IDLE_SECONDS})
            db.commit()
            print(f"reaper: stopped idle session {session.id}", flush=True)

        destroy_cutoff = now - timedelta(seconds=SESSION_DESTROY_SECONDS)
        stopped = (
            db.query(LabSession)
            .filter(LabSession.status == "stopped", LabSession.updated_at < destroy_cutoff)
            .all()
        )
        for session in stopped:
            try:
                delete_sandbox(str(session.id), node_id=session.node_id or "A")
            except Exception as exc:
                print(f"reaper: destroy failed {session.id}: {exc}", flush=True)
                db.rollback()
                continue
            session.status = "terminated"
            session.updated_at = now
            clear_ticket(session)
            audit_session(db, session, "session.destroy", {"stoppedForSeconds": SESSION_DESTROY_SECONDS})
            db.commit()
            print(f"reaper: destroyed stopped session {session.id}", flush=True)
    except Exception as exc:
        db.rollback()
        print(f"reaper error: {exc}", flush=True)
    finally:
        if locked:
            try:
                db.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": REAP_LOCK_KEY})
                db.commit()
            except Exception:
                db.rollback()
        db.close()


def reap_grade_events() -> int:
    """Delete grading events past the 7-day SSE replay retention window."""
    db = SessionLocal()
    try:
        cutoff = utcnow() - timedelta(days=max(1, GRADE_EVENT_RETENTION_DAYS))
        deleted = int(
            db.query(GradeEvent)
            .filter(GradeEvent.created_at < cutoff)
            .delete(synchronize_session=False)
            or 0
        )
        db.commit()
        return deleted
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def add_event(db: Session, run_id, event_type: str, student: dict, teacher: dict | None = None) -> int:
    # Event writers for one run must be serialized.  Sessions are configured
    # with autoflush=False, so allocating seq from a query without flushing
    # would let two events in the same transaction receive the same number.
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:key AS text), 0))"),
        {"key": f"ospilot:grade-event:{run_id}"},
    )
    seq = (
        db.query(func.coalesce(func.max(GradeEvent.seq), 0))
        .filter(GradeEvent.grade_run_id == run_id)
        .scalar()
        + 1
    )
    db.add(
        GradeEvent(
            grade_run_id=run_id,
            seq=seq,
            type=event_type,
            student_payload={**student, "seq": seq},
            teacher_payload={**(teacher or student), "seq": seq},
        )
    )
    # Make the inserted event visible to the next max(seq) query in this
    # transaction before the caller commits.
    db.flush()
    return seq


def node_is_fenced(db: Session, node_id: str) -> bool:
    row = db.get(NodeFence, node_id)
    return bool(row and row.fenced)


def _lock_run_fresh(db: Session, run_id) -> Optional[GradeRun]:
    """Lock and refresh a GradeRun regardless of the identity-map cache."""
    return (
        db.query(GradeRun)
        .filter(GradeRun.id == run_id)
        .populate_existing()
        .with_for_update()
        .one_or_none()
    )


def _lease_is_valid(run: GradeRun, now: datetime) -> bool:
    return run.lease_expires_at is not None and as_utc(run.lease_expires_at) > now


def _finish_run_without_result(
    db: Session,
    run: GradeRun,
    *,
    status: str,
    error_code: str,
    message: str,
    now: datetime,
) -> None:
    """Record a safe terminal state without score/TestResult/current pointer."""
    run.status = status
    run.error_code = error_code
    run.finished_at = now
    run.lease_token = None
    run.lease_expires_at = None
    add_event(
        db,
        run.id,
        "error",
        {"runId": str(run.id), "errorKind": error_code, "message": message},
    )
    db.commit()


def _lock_claimed_run(db: Session, run_id, lease_token: str) -> Optional[GradeRun]:
    """Enter process_run: lock NodeFence then GradeRun and validate ownership.

    Lock order is always NodeFence -> GradeRun (same as Fence and final commit).
    Returns a fresh, locked row only when the run is still owned and its node
    generation/lease are valid.  Lost ownership rolls back without writing;
    owned-but-invalid work records a safe terminal state and commits.
    """
    now = utcnow()
    fence = lock_node_fence(db, WORKER_NODE)
    run = _lock_run_fresh(db, run_id)
    if run is None or run.lease_token != lease_token or run.status not in {"preparing", "running"}:
        db.rollback()
        return None
    if fence.fenced or run.node_generation is None or run.node_generation != fence.generation:
        if run.node_generation is None:
            _finish_run_without_result(
                db,
                run,
                status="cancelled",
                error_code="node_generation_missing",
                message="node generation is missing for legacy work",
                now=now,
            )
        else:
            _finish_run_without_result(
                db,
                run,
                status="cancelled",
                error_code="node_fenced",
                message="node fenced before grading started",
                now=now,
            )
        return None
    if not _lease_is_valid(run, now):
        _finish_run_without_result(
            db,
            run,
            status="error",
            error_code="lease_expired",
            message="grade lease expired before grading started",
            now=now,
        )
        return None
    return run


def _lock_valid_running_run(db: Session, run_id, lease_token: str) -> Optional[GradeRun]:
    """Lock NodeFence then GradeRun for an agent result/final commit.

    Every post-agent state transition (timeout, error, retry, final result)
    must go through this fresh locked validation, never through the
    identity-mapped object loaded before the agent call.
    """
    now = utcnow()
    fence = lock_node_fence(db, WORKER_NODE)
    run = _lock_run_fresh(db, run_id)
    if run is None or run.lease_token != lease_token or run.status != "running":
        db.rollback()
        return None
    if run.node_id != WORKER_NODE:
        _finish_run_without_result(
            db,
            run,
            status="error",
            error_code="worker_node_mismatch",
            message="run no longer belongs to this worker node",
            now=now,
        )
        return None
    if fence.fenced or run.node_generation is None or run.node_generation != fence.generation:
        if run.node_generation is None:
            _finish_run_without_result(
                db,
                run,
                status="cancelled",
                error_code="node_generation_missing",
                message="node generation is missing for legacy work",
                now=now,
            )
        else:
            _finish_run_without_result(
                db,
                run,
                status="cancelled",
                error_code="node_fenced",
                message="node fenced before result commit",
                now=now,
            )
        return None
    if not _lease_is_valid(run, now):
        _finish_run_without_result(
            db,
            run,
            status="error",
            error_code="lease_expired",
            message="grade lease expired before result commit",
            now=now,
        )
        return None
    return run


def claim_run() -> Optional[tuple]:
    db = SessionLocal()
    try:
        # Fence, claim and Worker final commit all serialize on the NodeFence
        # row first; GradeRun locks are always acquired afterwards.
        fence = lock_node_fence(db, WORKER_NODE)
        if fence.fenced:
            db.rollback()
            return None
        node_generation = int(fence.generation or 0)
        now = utcnow()
        run = (
            db.query(GradeRun)
            .filter(
                or_(
                    GradeRun.status == "queued",
                    and_(
                        GradeRun.status.in_(["preparing", "running"]),
                        GradeRun.lease_expires_at.isnot(None),
                        GradeRun.lease_expires_at < now,
                    ),
                )
            )
            .filter(GradeRun.node_id == WORKER_NODE)
            .order_by(GradeRun.queued_at.asc())
            .with_for_update(skip_locked=True)
            .first()
        )
        if not run:
            db.rollback()
            return None
        token = secrets.token_urlsafe(24)
        run.status = "preparing"
        run.worker_id = WORKER_ID
        run.node_id = WORKER_NODE
        run.lease_token = token
        run.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
        run.node_generation = node_generation
        run.attempts = (run.attempts or 0) + 1
        run.started_at = run.started_at or now
        add_event(
            db,
            run.id,
            "stage",
            {"runId": str(run.id), "stage": "preparing", "ts": now.isoformat()},
        )
        db.commit()
        return str(run.id), token
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def parse_result(agent_result: dict) -> dict:
    result = agent_result.get("result")
    if isinstance(result, dict):
        return result
    raw = (agent_result.get("stdout") or "").strip()
    if not raw:
        return {"status": "error", "error_kind": "empty_grader_output", "tests": []}
    try:
        return json.loads(raw)
    except Exception:
        return {"status": "error", "error_kind": "invalid_grader_json", "tests": []}


def process_run(run_id: str, lease_token: str) -> None:
    db = SessionLocal()
    try:
        # Lock NodeFence -> GradeRun before touching any run state.  This
        # transaction is committed for the running transition before the slow
        # Agent call, then a new transaction is opened for the final result.
        run = _lock_claimed_run(db, run_id, lease_token)
        if run is None:
            return
        submission = db.get(Submission, run.submission_id)
        if not submission:
            run.status = "error"
            run.error_code = "submission_missing"
            run.finished_at = utcnow()
            run.lease_token = None
            run.lease_expires_at = None
            add_event(db, run.id, "error", {"runId": str(run.id), "errorKind": "submission_missing", "message": "submission missing"})
            db.commit()
            return
        snap = db.get(WorkspaceSnapshot, submission.snapshot_id)
        blob = db.get(SnapshotBlob, snap.blob_id) if snap else None
        if not blob:
            run.status = "error"
            run.error_code = "snapshot_missing"
            run.finished_at = utcnow()
            run.lease_token = None
            run.lease_expires_at = None
            add_event(db, run.id, "error", {"runId": str(run.id), "errorKind": "snapshot_missing", "message": "snapshot missing"})
            db.commit()
            return
        run.status = "running"
        run.lease_expires_at = utcnow() + timedelta(seconds=LEASE_SECONDS)
        add_event(db, run.id, "stage", {"runId": str(run.id), "stage": "running", "ts": utcnow().isoformat()})
        total_expected = int(
            db.query(func.count(QuestionCase.id))
            .filter(
                QuestionCase.question_version_id == run.question_version_id,
                QuestionCase.kind == "validation",
            )
            .scalar()
            or 0
        )
        add_event(
            db,
            run.id,
            "progress",
            {"runId": str(run.id), "done": 0, "total": total_expected},
        )
        db.commit()
        try:
            question_version = db.get(QuestionVersion, run.question_version_id)
            profile = (
                resolve_profile_snapshot(
                    db,
                    question_version.env_profile if question_version else "",
                    question_version.env_profile_snapshot if question_version else None,
                )
                if question_version is not None
                else None
            )
            agent_result = grade_run(
                {
                    "run_id": str(run.id),
                    "snapshot_sha256": blob.sha256,
                    "question_version_id": str(run.question_version_id),
                    "assignment_question_id": str(getattr(submission, "assignment_question_id", "") or ""),
                    "assignment_question_version_id": str(getattr(run, "assignment_question_version_id", "") or ""),
                    "rubric_version": str(getattr(run, "rubric_version", "") or ""),
                    "max_score": run.max_score,
                    "params_seed": run.params_seed or "seed",
                    "expected_image_digest": run.image_digest or "",
                    "toolchain_image": selected_image(profile, "toolchainImage", ""),
                },
                node_id=WORKER_NODE,
            )
        except Exception as exc:
            run = _lock_valid_running_run(db, run.id, lease_token)
            if run is None:
                return
            detail = str(getattr(exc, "detail", exc))
            status_code = getattr(exc, "status_code", None)
            # Question packages are created on the control node and
            # replicated to execution nodes on a timer.  A run can be
            # claimed before the new package reaches this node, so wait
            # briefly and requeue instead of failing the regrade.
            if (
                status_code == 404
                and "question package not found" in detail
                and (run.attempts or 0) < PACKAGE_SYNC_RETRIES
            ):
                run.status = "queued"
                run.worker_id = None
                run.lease_token = None
                run.lease_expires_at = None
                run.node_generation = None
                db.commit()
                time.sleep(PACKAGE_SYNC_RETRY_SECONDS)
                return
            run.status = "error"
            run.error_code = "agent_error"
            run.finished_at = utcnow()
            run.lease_token = None
            run.lease_expires_at = None
            add_event(db, run.id, "error", {"runId": str(run.id), "errorKind": "agent_error", "message": str(exc)[:500]})
            db.commit()
            return
        image_digest = str(agent_result.get("image_digest") or "")[:128]
        digest_mismatch = bool(agent_result.get("image_digest_mismatch"))
        if digest_mismatch:
            # The toolchain image changed since the run was queued (for example
            # a deliberate grader upgrade followed by an auto-regrade).  The
            # grade is still valid, but the drift has to be visible to the
            # teacher instead of being silently accepted.
            expected = str(agent_result.get("expected_image_digest") or "")[:128]
            add_event(
                db,
                run.id,
                "toolchain_changed",
                {"runId": str(run.id)},
                teacher={
                    "runId": str(run.id),
                    "expectedImageDigest": expected,
                    "actualImageDigest": image_digest,
                    "message": "判题工具链镜像与排队时不一致",
                },
            )
        if agent_result.get("timed_out"):
            run = _lock_valid_running_run(db, run.id, lease_token)
            if run is None:
                return
            run.status = "timeout"
            run.error_code = "run_timeout"
            run.finished_at = utcnow()
            run.lease_token = None
            run.lease_expires_at = None
            if image_digest:
                run.image_digest = image_digest
            add_event(db, run.id, "error", {"runId": str(run.id), "errorKind": "run_timeout", "message": "grader timed out"})
            db.commit()
            return
        result = parse_result(agent_result)
        status_value = result.get("status", "error")
        if status_value != "done":
            run = _lock_valid_running_run(db, run.id, lease_token)
            if run is None:
                return
            run.status = "error"
            run.error_code = str(result.get("error_kind") or "grader_error")
            run.finished_at = utcnow()
            run.lease_token = None
            run.lease_expires_at = None
            if image_digest:
                run.image_digest = image_digest
            add_event(db, run.id, "error", {"runId": str(run.id), "errorKind": run.error_code, "message": str(result.get("error_kind") or "grader error")})
            db.commit()
            return
        tests = result.get("tests") or []
        if not isinstance(tests, list):
            raise ValueError("tests must be a list")
        total_score = 0
        by_layer: dict[str, int] = {}
        for t in tests:
            points = int(t.get("points", 0))
            max_points = int(t.get("max_points", 0))
            if points < 0 or max_points < 0 or points > max_points:
                raise ValueError("invalid test points")
            total_score += points
            layer = str(t.get("layer", "L0"))
            by_layer[layer] = by_layer.get(layer, 0) + points
        # All final validation happens in this one locked transaction BEFORE
        # any TestResult/score/current pointer is written.
        run = _lock_valid_running_run(db, run.id, lease_token)
        if run is None:
            return
        if total_score > run.max_score:
            raise ValueError("score exceeds max_score")
        if image_digest:
            run.image_digest = image_digest
        db.query(TestResult).filter(TestResult.grade_run_id == run.id).delete()
        passed = 0
        total_validation = sum(1 for t in tests if str(t.get("kind", "validation")) == "validation")
        progress_done = 0
        for t in tests:
            kind = str(t.get("kind", "validation"))
            status_text = str(t.get("status", "fail"))
            if kind == "validation":
                if status_text == "pass":
                    passed += 1
            db.add(
                TestResult(
                    grade_run_id=run.id,
                    test_id=str(t.get("test_id", "")),
                    kind=kind,
                    layer=str(t.get("layer", "L0")),
                    status=status_text,
                    points=int(t.get("points", 0)),
                    max_points=int(t.get("max_points", 0)),
                    message=(str(t.get("message", ""))[:4096] if t.get("message") is not None else None),
                    detail=t.get("detail") if isinstance(t.get("detail"), dict) else {},
                )
            )
            if kind == "validation":
                progress_done += 1
                add_event(
                    db,
                    run.id,
                    "progress",
                    {"runId": str(run.id), "done": progress_done, "total": total_validation},
                )
        run.status = "done"
        run.score = total_score
        run.by_layer = by_layer
        run.finished_at = utcnow()
        run.lease_token = None
        run.lease_expires_at = None

        # A run may finish after the teacher has applied a newer assignment
        # question version. Lock the assignment question in the same
        # transaction as the teacher's version update and only let a run of
        # the currently-effective version replace the submission's current
        # grade. Older successful runs remain as history but cannot roll the
        # student's grade back to an obsolete version.
        aq = (
            db.query(AssignmentQuestion)
            .filter(AssignmentQuestion.id == submission.assignment_question_id)
            .with_for_update(read=True)
            .one_or_none()
        )
        replaces_current = run_belongs_to_current_version(
            run.assignment_question_version_id,
            aq.current_version_id if aq is not None else None,
        )
        if replaces_current:
            old_current = submission.current_grade_run_id
            if old_current and old_current != run.id:
                old_run = db.get(GradeRun, old_current)
                if old_run:
                    old_run.superseded_by = run.id
            submission.current_grade_run_id = run.id
        add_event(
            db,
            run.id,
            "progress",
            {"runId": str(run.id), "done": total_validation, "total": total_validation},
        )
        for test in tests:
            add_event(
                db,
                run.id,
                "test",
                {},
                teacher={
                    "runId": str(run.id),
                    "testId": str(test.get("test_id", "")),
                    "status": str(test.get("status", "fail")),
                    "points": int(test.get("points", 0)),
                    "maxPoints": int(test.get("max_points", 0)),
                    "message": str(test.get("message") or "")[:4096],
                },
            )
        add_event(
            db,
            run.id,
            "done",
            {
                "runId": str(run.id),
                "score": total_score,
                "maxScore": run.max_score,
                "validationsPassed": passed,
                "validationsTotal": total_validation,
                "ts": utcnow().isoformat(),
            },
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        try:
            run = _lock_valid_running_run(db, run_id, lease_token)
            if run is not None:
                run.status = "error"
                run.error_code = "worker_error"
                run.finished_at = utcnow()
                run.lease_token = None
                run.lease_expires_at = None
                add_event(db, run.id, "error", {"runId": str(run.id), "errorKind": "worker_error", "message": str(exc)[:500]})
                db.commit()
        except Exception:
            db.rollback()
    finally:
        db.close()


def claim_export_job() -> Optional[str]:
    db = SessionLocal()
    try:
        now = utcnow()
        stale = (
            db.query(ExportJob)
            .filter(
                ExportJob.status == "processing",
                ExportJob.started_at.is_not(None),
                ExportJob.started_at < now - timedelta(minutes=10),
            )
            .all()
        )
        for job in stale:
            job.status = "failed"
            job.error = "worker lease expired"
            job.finished_at = now
            db.add(
                AuditLog(
                    actor_id=job.requested_by,
                    action="export.fail",
                    resource_type="export_job",
                    resource_id=str(job.id),
                    course_id=job.course_id,
                    request_id=WORKER_ID,
                    before_summary={"status": "processing"},
                    after_summary={"status": "failed", "error": job.error},
                    result="error",
                )
            )
        if stale:
            db.commit()
        job = (
            db.query(ExportJob)
            .filter(ExportJob.status == "queued")
            .order_by(ExportJob.created_at.asc())
            .with_for_update(skip_locked=True)
            .first()
        )
        if job is None:
            return None
        job.status = "processing"
        job.started_at = now
        db.commit()
        return str(job.id)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main() -> None:
    validate_runtime_secrets(get_settings(), require_jwt=False)
    last_reap = 0.0
    last_event_reap = 0.0
    while True:
        now = time.monotonic()
        if REAP_SESSIONS and REAP_INTERVAL_SECONDS > 0 and now - last_reap >= REAP_INTERVAL_SECONDS:
            try:
                reap_sessions()
            except Exception as exc:
                print(f"reaper loop error: {exc}", flush=True)
            last_reap = now
        if (
            REAP_SESSIONS
            and GRADE_EVENT_REAP_INTERVAL_SECONDS > 0
            and now - last_event_reap >= GRADE_EVENT_REAP_INTERVAL_SECONDS
        ):
            try:
                deleted = reap_grade_events()
                if deleted:
                    print(f"reaper: deleted {deleted} expired grade events", flush=True)
            except Exception as exc:
                print(f"grade event reaper error: {exc}", flush=True)
            last_event_reap = now
        claimed = claim_run()
        if claimed is not None:
            run_id, lease_token = claimed
            process_run(run_id, lease_token)
            continue
        if not PROCESS_EXPORTS:
            time.sleep(1.0)
            continue
        try:
            export_id = claim_export_job()
        except Exception as exc:
            print(f"export claim error: {exc}", flush=True)
            export_id = None
        if export_id is not None:
            try:
                process_export_job(export_id)
            except Exception as exc:
                print(f"export worker error: {exc}", flush=True)
            continue
        time.sleep(1.0)


if __name__ == "__main__":
    main()
