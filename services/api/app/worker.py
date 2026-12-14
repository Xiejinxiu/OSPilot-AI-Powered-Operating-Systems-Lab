import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from .agent_client import grade_run
from .db import SessionLocal
from .models import (
    GradeEvent,
    GradeRun,
    SnapshotBlob,
    Submission,
    TestResult,
    WorkspaceSnapshot,
)

WORKER_ID = os.environ.get("WORKER_ID", "worker-A")
LEASE_SECONDS = int(os.environ.get("GRADE_LEASE_SECONDS", "600"))


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def add_event(db: Session, run_id, event_type: str, student: dict, teacher: dict | None = None) -> int:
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
    return seq


def claim_run() -> Optional[tuple]:
    db = SessionLocal()
    try:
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
        run.lease_token = token
        run.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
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
        run = db.get(GradeRun, run_id)
        if not run or run.lease_token != lease_token:
            return
        submission = db.get(Submission, run.submission_id)
        if not submission:
            run.status = "error"
            run.error_code = "submission_missing"
            run.finished_at = utcnow()
            add_event(db, run.id, "error", {"runId": str(run.id), "errorKind": "submission_missing", "message": "submission missing"})
            db.commit()
            return
        snap = db.get(WorkspaceSnapshot, submission.snapshot_id)
        blob = db.get(SnapshotBlob, snap.blob_id) if snap else None
        if not blob:
            run.status = "error"
            run.error_code = "snapshot_missing"
            run.finished_at = utcnow()
            add_event(db, run.id, "error", {"runId": str(run.id), "errorKind": "snapshot_missing", "message": "snapshot missing"})
            db.commit()
            return
        run.status = "running"
        run.lease_expires_at = utcnow() + timedelta(seconds=LEASE_SECONDS)
        add_event(db, run.id, "stage", {"runId": str(run.id), "stage": "running", "ts": utcnow().isoformat()})
        db.commit()
        try:
            agent_result = grade_run(
                {
                    "run_id": str(run.id),
                    "snapshot_sha256": blob.sha256,
                    "question_version_id": str(run.question_version_id),
                    "max_score": run.max_score,
                }
            )
        except Exception as exc:
            run = db.get(GradeRun, run.id)
            if run and run.lease_token == lease_token and run.status not in {"done", "error", "timeout", "cancelled"}:
                run.status = "error"
                run.error_code = "agent_error"
                run.finished_at = utcnow()
                add_event(db, run.id, "error", {"runId": str(run.id), "errorKind": "agent_error", "message": str(exc)[:500]})
                db.commit()
            return
        if agent_result.get("timed_out"):
            run = db.get(GradeRun, run.id)
            if run and run.lease_token == lease_token and run.status not in {"done", "error", "timeout", "cancelled"}:
                run.status = "timeout"
                run.error_code = "run_timeout"
                run.finished_at = utcnow()
                add_event(db, run.id, "error", {"runId": str(run.id), "errorKind": "run_timeout", "message": "grader timed out"})
                db.commit()
            return
        result = parse_result(agent_result)
        status_value = result.get("status", "error")
        if status_value != "done":
            run = db.get(GradeRun, run.id)
            if run and run.lease_token == lease_token and run.status not in {"done", "error", "timeout", "cancelled"}:
                run.status = "error"
                run.error_code = str(result.get("error_kind") or "grader_error")
                run.finished_at = utcnow()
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
        if total_score > run.max_score:
            raise ValueError("score exceeds max_score")
        run = db.get(GradeRun, run.id)
        if not run or run.lease_token != lease_token or run.status in {"done", "error", "timeout", "cancelled"}:
            db.rollback()
            return
        db.query(TestResult).filter(TestResult.grade_run_id == run.id).delete()
        passed = 0
        total_validation = 0
        for t in tests:
            kind = str(t.get("kind", "validation"))
            status_text = str(t.get("status", "fail"))
            if kind == "validation":
                total_validation += 1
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
        run.status = "done"
        run.score = total_score
        run.by_layer = by_layer
        run.finished_at = utcnow()
        run.lease_expires_at = None
        old_current = submission.current_grade_run_id
        if old_current and old_current != run.id:
            old_run = db.get(GradeRun, old_current)
            if old_run:
                old_run.superseded_by = run.id
        submission.current_grade_run_id = run.id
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
            run = db.get(GradeRun, run_id)
            if run and run.lease_token == lease_token and run.status not in {"done", "error", "timeout", "cancelled"}:
                run.status = "error"
                run.error_code = "worker_error"
                run.finished_at = utcnow()
                add_event(db, run.id, "error", {"runId": str(run.id), "errorKind": "worker_error", "message": str(exc)[:500]})
                db.commit()
        except Exception:
            db.rollback()
    finally:
        db.close()


def main() -> None:
    while True:
        claimed = claim_run()
        if claimed is None:
            time.sleep(1.0)
            continue
        run_id, lease_token = claimed
        process_run(run_id, lease_token)


if __name__ == "__main__":
    main()
