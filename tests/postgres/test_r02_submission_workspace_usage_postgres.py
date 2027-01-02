from __future__ import annotations

import hashlib
import sys
import threading
import uuid
from collections import deque
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.models as m  # noqa: E402
import app.modules.sessions.service as sessions_service  # noqa: E402
import app.modules.submissions.router as submissions_router  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.shared.time import now_utc  # noqa: E402
from m03_support import create_learning_base  # noqa: E402
from pg_support import GATE_HEADER, join_thread, wait_for_lock_wait  # noqa: E402

pytestmark = pytest.mark.postgres

ORIGIN = "http://testserver"
PASSWORD = "password123"
SUBMIT_PATH = "/api/v1/submissions"


def _seed_submittable(env, username="r02-student"):
    base = create_learning_base(
        env,
        username=username,
        create_workspace=True,
        session_status="ready",
    )
    with env.Session() as db:
        student = db.get(m.User, base.user_id)
        student.password_hash = hash_password(PASSWORD)
        student.must_change_password = False
        db.add(m.Enrollment(course_id=base.course_id, user_id=base.user_id, role="student"))
        db.commit()
    return base


def _login(client, username):
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN},
        json={"username": username, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    return response.json()["accessToken"]


def _headers(token, gate=None):
    headers = {"Origin": ORIGIN, "Authorization": f"Bearer {token}"}
    if gate is not None:
        headers[GATE_HEADER] = gate.name
    return headers


def _submit_payload(base, key):
    return {
        "assignmentQuestionId": str(base.assignment_question_id),
        "labSessionId": str(base.session_id),
        "idempotencyKey": key,
    }


def _snapshot_payload(size, index):
    digest = hashlib.sha256(f"r02-snapshot-{index}-{size}".encode("utf-8")).hexdigest()
    return {
        "sha256": digest,
        "size": size,
        "storage_key": f"r02/{digest}",
        "reliable_key": None,
        "manifest": {},
        "reliable_status": "ok",
    }


def _install_capture(monkeypatch, sizes):
    payloads = deque(_snapshot_payload(size, index) for index, size in enumerate(sizes))
    calls = []
    lock = threading.Lock()

    def capture(session):
        with lock:
            calls.append(str(session.id))
            if not payloads:
                raise AssertionError("unexpected extra capture_snapshot call")
            return payloads.popleft()

    monkeypatch.setattr(submissions_router, "capture_snapshot", capture)
    return calls


def test_workspace_usage_command_is_monotonic_no_commit_and_missing_noop_real_postgres(pg_env):
    base = create_learning_base(
        pg_env,
        username="r02-usage",
        create_workspace=True,
    )

    with pg_env.Session() as db:
        sessions_service.record_workspace_snapshot_usage(db, base.workspace_id, 300)
        db.flush()
        with pg_env.engine.connect() as conn:
            independent_value = conn.execute(
                text("SELECT used_bytes FROM workspaces WHERE id = :id"),
                {"id": base.workspace_id},
            ).scalar_one()
        assert independent_value == 0
        db.rollback()

    with pg_env.Session() as db:
        assert db.get(m.Workspace, base.workspace_id).used_bytes == 0

    with pg_env.Session() as db:
        sessions_service.record_workspace_snapshot_usage(db, base.workspace_id, 300)
        db.commit()
    with pg_env.Session() as db:
        sessions_service.record_workspace_snapshot_usage(db, base.workspace_id, 100)
        db.commit()
    with pg_env.Session() as db:
        assert db.get(m.Workspace, base.workspace_id).used_bytes == 300

    with pg_env.Session() as db:
        sessions_service.record_workspace_snapshot_usage(db, uuid.uuid4(), 999)
        db.commit()


def test_workspace_usage_command_refreshes_stale_identity_map_real_postgres(pg_env):
    base = create_learning_base(
        pg_env,
        username="r02-refresh",
        create_workspace=True,
    )

    with pg_env.Session() as stale_db:
        stale_workspace = stale_db.get(m.Workspace, base.workspace_id)
        assert stale_workspace.used_bytes == 0

        with pg_env.Session() as other:
            sessions_service.record_workspace_snapshot_usage(other, base.workspace_id, 200)
            other.commit()

        sessions_service.record_workspace_snapshot_usage(stale_db, base.workspace_id, 100)
        stale_db.commit()

    with pg_env.Session() as db:
        assert db.get(m.Workspace, base.workspace_id).used_bytes == 200


def test_submission_creates_m08_snapshot_reference_and_updates_usage_through_m06_real_postgres(
    pg_env, monkeypatch
):
    base = _seed_submittable(pg_env)
    calls = _install_capture(monkeypatch, [256])
    client = TestClient(pg_env.app)
    try:
        token = _login(client, base.username)
        response = client.post(
            SUBMIT_PATH,
            headers=_headers(token),
            json=_submit_payload(base, "r02-success"),
        )
        assert response.status_code == 202, response.text
        body = response.json()
        assert body["status"] == "queued"
    finally:
        client.close()

    assert len(calls) == 1
    with pg_env.Session() as db:
        workspace = db.get(m.Workspace, base.workspace_id)
        assert workspace.used_bytes == 256

        submissions = (
            db.query(m.Submission)
            .filter(m.Submission.user_id == base.user_id)
            .all()
        )
        assert len(submissions) == 1
        submission = submissions[0]
        assert str(submission.id) == body["submissionId"]
        assert submission.attempt_no == 1

        snapshot = db.get(m.WorkspaceSnapshot, submission.snapshot_id)
        assert snapshot is not None
        assert snapshot.workspace_id == base.workspace_id
        assert snapshot.user_id == base.user_id
        assert snapshot.assignment_question_id == base.assignment_question_id
        assert snapshot.generation == 1

        blob = db.get(m.SnapshotBlob, snapshot.blob_id)
        assert blob is not None
        assert blob.size == 256

        run = db.get(m.GradeRun, uuid.UUID(body["gradeRunId"]))
        assert run is not None
        assert run.submission_id == submission.id
        assert run.kind == "initial"
        assert run.status == "queued"

        audit_row = (
            db.query(m.AuditLog)
            .filter(
                m.AuditLog.action == "submission.create",
                m.AuditLog.resource_id == str(submission.id),
            )
            .one_or_none()
        )
        assert audit_row is not None


def test_submission_idempotent_replay_does_not_duplicate_usage_or_rows_real_postgres(
    pg_env, monkeypatch
):
    base = _seed_submittable(pg_env, username="r02-idempotent")
    calls = _install_capture(monkeypatch, [128])
    payload = _submit_payload(base, "r02-idempotent-key")
    client = TestClient(pg_env.app)
    try:
        token = _login(client, base.username)
        first = client.post(SUBMIT_PATH, headers=_headers(token), json=payload)
        assert first.status_code == 202, first.text
        first_body = first.json()
        assert first_body["status"] == "queued"

        second = client.post(SUBMIT_PATH, headers=_headers(token), json=payload)
        assert second.status_code == 202, second.text
        second_body = second.json()
        assert second_body["status"] == "duplicate"
        assert second_body["submissionId"] == first_body["submissionId"]
        assert second_body["gradeRunId"] == first_body["gradeRunId"]
    finally:
        client.close()

    assert len(calls) == 1
    with pg_env.Session() as db:
        assert db.query(m.Submission).count() == 1
        assert db.query(m.WorkspaceSnapshot).count() == 1
        assert db.query(m.SnapshotBlob).count() == 1
        assert db.query(m.GradeRun).count() == 1
        assert (
            db.query(m.AuditLog)
            .filter(m.AuditLog.action == "submission.create")
            .count()
            == 1
        )
        assert db.get(m.Workspace, base.workspace_id).used_bytes == 128


@pytest.mark.parametrize("failure_point", ["grade_run", "audit"])
def test_submission_failure_rolls_back_usage_and_rows_real_postgres(
    pg_env, monkeypatch, failure_point
):
    base = _seed_submittable(pg_env, username=f"r02-fail-{failure_point}")
    _install_capture(monkeypatch, [512])
    client = TestClient(pg_env.app, raise_server_exceptions=False)
    try:
        token = _login(client, base.username)
        if failure_point == "grade_run":

            def boom(*args, **kwargs):
                raise RuntimeError("forced grade run failure")

            monkeypatch.setattr(submissions_router, "create_initial_grade_run", boom)
        else:

            def boom(*args, **kwargs):
                raise RuntimeError("forced audit failure")

            monkeypatch.setattr(submissions_router, "audit", boom)

        response = client.post(
            SUBMIT_PATH,
            headers=_headers(token),
            json=_submit_payload(base, f"r02-fail-{failure_point}-key"),
        )
        assert response.status_code == 500, response.text
    finally:
        client.close()

    with pg_env.Session() as db:
        assert db.get(m.Workspace, base.workspace_id).used_bytes == 0
        assert db.query(m.WorkspaceSnapshot).count() == 0
        assert db.query(m.Submission).count() == 0
        assert db.query(m.GradeRun).count() == 0
        assert db.query(m.GradeEvent).count() == 0
        assert db.query(m.SnapshotBlob).count() == 0
        assert (
            db.query(m.AuditLog)
            .filter(m.AuditLog.action == "submission.create")
            .count()
            == 0
        )


def test_concurrent_submissions_same_workspace_reject_second_in_flight_real_postgres(
    pg_env, monkeypatch
):
    base = _seed_submittable(pg_env, username="r02-concurrent")
    calls = _install_capture(monkeypatch, [200, 100])

    client = TestClient(pg_env.app)
    try:
        token = _login(client, base.username)
    finally:
        client.close()

    def submit(key, gate=None):
        request_client = TestClient(pg_env.app)
        try:
            return request_client.post(
                SUBMIT_PATH,
                headers=_headers(token, gate),
                json=_submit_payload(base, key),
            )
        finally:
            request_client.close()

    gate = pg_env.new_gate()
    first = pg_env.spawn(
        lambda: submit("r02-concurrent-a", gate),
        "r02-submit-a",
    )
    gate.wait_reached()
    second = pg_env.spawn(
        lambda: submit("r02-concurrent-b"),
        "r02-submit-b",
    )
    wait_for_lock_wait(pg_env.engine)
    gate.release.set()
    first_response = join_thread(first)
    second_response = join_thread(second)

    assert first_response.status_code == 202, first_response.text
    assert first_response.json()["status"] == "queued"
    assert second_response.status_code == 409, second_response.text
    assert second_response.json()["detail"] == "GRADE_IN_FLIGHT"
    assert second_response.headers.get("X-Active-Run-Id") == first_response.json()["gradeRunId"]
    # The rejected request must stop before capturing a snapshot.
    assert len(calls) == 1

    with pg_env.Session() as db:
        assert db.get(m.Workspace, base.workspace_id).used_bytes == 200

        submissions = (
            db.query(m.Submission)
            .filter(m.Submission.user_id == base.user_id)
            .order_by(m.Submission.attempt_no.asc())
            .all()
        )
        assert [submission.attempt_no for submission in submissions] == [1]

        for submission in submissions:
            snapshot = db.get(m.WorkspaceSnapshot, submission.snapshot_id)
            assert snapshot is not None
            assert snapshot.workspace_id == base.workspace_id
            assert snapshot.user_id == base.user_id
            assert snapshot.assignment_question_id == base.assignment_question_id
            assert snapshot.generation == 1

        assert db.query(m.WorkspaceSnapshot).count() == 1
        assert db.query(m.GradeRun).count() == 1
        assert [blob.size for blob in db.query(m.SnapshotBlob).all()] == [200]


def test_allowed_submissions_same_workspace_keep_max_usage_and_attempts_real_postgres(
    pg_env, monkeypatch
):
    base = _seed_submittable(pg_env, username="r02-high-water")
    calls = _install_capture(monkeypatch, [200, 100])

    client = TestClient(pg_env.app)
    try:
        token = _login(client, base.username)
        first = client.post(
            SUBMIT_PATH,
            headers=_headers(token),
            json=_submit_payload(base, "r02-high-water-a"),
        )
        assert first.status_code == 202, first.text
        assert first.json()["status"] == "queued"

        # Make the second submission an allowed operation under the current
        # throttle contract: finish the first run and age the first submission
        # beyond the submit cooldown in the real PostgreSQL database.
        with pg_env.Session() as db:
            first_run = db.get(m.GradeRun, uuid.UUID(first.json()["gradeRunId"]))
            assert first_run is not None
            first_run.status = "done"
            first_run.score = 100
            first_run.finished_at = now_utc()
            first_submission = db.get(m.Submission, uuid.UUID(first.json()["submissionId"]))
            assert first_submission is not None
            first_submission.created_at = now_utc() - timedelta(minutes=5)
            db.commit()

        second = client.post(
            SUBMIT_PATH,
            headers=_headers(token),
            json=_submit_payload(base, "r02-high-water-b"),
        )
        assert second.status_code == 202, second.text
        assert second.json()["status"] == "queued"
    finally:
        client.close()

    assert len(calls) == 2
    with pg_env.Session() as db:
        # The later snapshot is smaller; the persisted usage must keep the
        # high-water mark from the first submission rather than overwrite it.
        assert db.get(m.Workspace, base.workspace_id).used_bytes == 200

        submissions = (
            db.query(m.Submission)
            .filter(m.Submission.user_id == base.user_id)
            .order_by(m.Submission.attempt_no.asc())
            .all()
        )
        assert [submission.attempt_no for submission in submissions] == [1, 2]
        assert len({submission.id for submission in submissions}) == 2

        for submission in submissions:
            snapshot = db.get(m.WorkspaceSnapshot, submission.snapshot_id)
            assert snapshot is not None
            assert snapshot.workspace_id == base.workspace_id
            assert snapshot.user_id == base.user_id
            assert snapshot.assignment_question_id == base.assignment_question_id
            assert snapshot.generation == 1

        assert db.query(m.WorkspaceSnapshot).count() == 2
        assert db.query(m.GradeRun).count() == 2
        assert sorted(blob.size for blob in db.query(m.SnapshotBlob).all()) == [100, 200]
