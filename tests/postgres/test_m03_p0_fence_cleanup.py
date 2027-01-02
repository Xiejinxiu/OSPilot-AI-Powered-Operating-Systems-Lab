"""M03 Phase 2A: T-06/T-07 Fence vs Agent cleanup failure and API crash.

Agent HTTP is stubbed (allowed).  Fence, DB transactions, audit and reaper use
real production code against the real PostgreSQL test database.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[2]
API_DIR = ROOT / "services" / "api"
PG_DIR = Path(__file__).resolve().parent
for _path in (API_DIR, PG_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import app.models as models  # noqa: E402
import app.modules.sessions.fence_service as fence_service  # noqa: E402
import app.services.node_scheduler as node_scheduler  # noqa: E402
import app.worker as worker  # noqa: E402
from m03_support import create_learning_base  # noqa: E402

pytestmark = pytest.mark.postgres


@pytest.fixture
def env(pg_env):
    """Alias the shared real-PostgreSQL fixture for compact M03 test code."""
    return pg_env


def _fence(env, base, *, reason: str, fenced: bool = True):
    with env.Session() as db:
        admin = db.get(models.User, base.admin_id)
        return node_scheduler.set_node_fence(db, "A", fenced, reason, admin)


def _assert_no_cleanup_task_table(db) -> None:
    tables = {
        row[0]
        for row in db.execute(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public'"
            )
        ).all()
    }
    assert not any(
        ("outbox" in name.lower()) or ("cleanup" in name.lower()) or name.lower().startswith("m03_")
        for name in tables
    ), f"unexpected durable cleanup/outbox table present: {sorted(tables)}"


@pytest.mark.parametrize("failure_kind", ["timeout", "http_500", "network"])
def test_t06_agent_stop_failure_fence_marks_db_cleaned_but_container_survives(
    env, monkeypatch, failure_kind: str
):
    """T-06 CURRENT BUG: any stop_sandbox failure is swallowed.

    DB records terminated/stopped and the audit counts zero stopped containers,
    while the simulated Agent container is still running and there is no
    persistent cleanup job/retry record.
    """
    base = create_learning_base(
        env,
        username="t06-" + failure_kind,
        create_workspace=True,
        session_status="ready",
        ticket=True,
    )
    containers = {str(base.session_id): "running"}
    stop_calls = []

    def failing_stop(session_id, node_id="A"):
        stop_calls.append((str(session_id), node_id))
        if failure_kind == "timeout":
            raise TimeoutError("simulated Agent stop timeout")
        if failure_kind == "http_500":
            raise HTTPException(status_code=500, detail="simulated Agent 500")
        raise ConnectionResetError("simulated Agent network reset")

    monkeypatch.setattr(fence_service, "stop_sandbox", failing_stop)

    result = _fence(env, base, reason="T-06 stop failure " + failure_kind)
    assert result["fenced"] is True
    assert result["terminatedSessions"] == 1
    assert result["cancelledRuns"] == 0
    assert stop_calls == [(str(base.session_id), "A")], "no automatic retry occurred inside fence"
    assert containers[str(base.session_id)] == "running", "Agent container was not stopped"

    with env.Session() as db:
        session = db.get(models.LabSession, base.session_id)
        instance = db.get(models.SandboxInstance, base.instance_id)
        fence = db.get(models.NodeFence, "A")
        audit = db.query(models.AuditLog).filter(models.AuditLog.action == "node.fence").one()
        # CURRENT BUG: DB and audit claim cleanup, while the container survives.
        assert fence is not None and fence.fenced is True
        assert session.status == "terminated"
        assert session.terminal_ticket_hash is None
        assert session.terminal_ticket_expires_at is None
        assert session.terminal_ticket_consumed_at is None
        assert instance.status == "stopped"
        assert audit.after_summary["terminatedSessions"] == 1
        assert audit.after_summary["stoppedContainers"] == 0
        # There is no persisted failure record / cleanup task / retry queue.
        assert "failedStop" not in audit.after_summary
        assert "cleanupJobId" not in audit.after_summary
        _assert_no_cleanup_task_table(db)


def test_t07_fence_commit_then_api_exit_has_no_cleanup_recovery(env, monkeypatch):
    """T-07: real subprocess commits Fence, performs no Agent cleanup, then
    exits with os._exit(0).  A fresh process/reaper has no durable job to run.

    Current production code calls Agent stop synchronously *before* commit, so
    the injected stop implementation raises (Agent unavailable / cleanup not
    performed) and the swallowed failure lets the Fence commit complete.  The
    resulting DB state is the same state a post-commit crash would leave if
    cleanup were deferred: Fence committed, container still running, no Outbox.
    """
    base = create_learning_base(
        env,
        username="t07",
        create_workspace=True,
        session_status="ready",
        ticket=True,
    )
    containers = {str(base.session_id): "running"}

    script = textwrap.dedent(
        f"""
        import os
        import sys
        import uuid

        sys.path.insert(0, {str(API_DIR)!r})
        import app.models as models
        from app.modules.sessions import fence_service
        from app.services import node_scheduler
        from app.db import SessionLocal

        def _no_cleanup(*args, **kwargs):
            # Simulates a post-commit crash window in which no Agent cleanup
            # has run (the real code would call stop before commit; the DB
            # result after the swallowed failure is the same).
            raise RuntimeError("simulated Agent unavailable: cleanup not performed")

        fence_service.stop_sandbox = _no_cleanup
        with SessionLocal() as db:
            admin = db.get(models.User, uuid.UUID({str(base.admin_id)!r}))
            node_scheduler.set_node_fence(db, "A", True, "T-07 crash after fence commit", admin)
        os._exit(0)
        """
    )
    child_env = os.environ.copy()
    assert child_env.get("TEST_DATABASE_URL"), "TEST_DATABASE_URL must be set for T-07 subprocess"
    child_env["DATABASE_URL"] = child_env["TEST_DATABASE_URL"]
    child_env["PYTHONPATH"] = str(API_DIR) + os.pathsep + child_env.get("PYTHONPATH", "")
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(ROOT),
        env=child_env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert completed.returncode == 0, f"child failed: stdout={completed.stdout!r} stderr={completed.stderr!r}"

    with env.Session() as db:
        fence = db.get(models.NodeFence, "A")
        session = db.get(models.LabSession, base.session_id)
        instance = db.get(models.SandboxInstance, base.instance_id)
        audit = db.query(models.AuditLog).filter(models.AuditLog.action == "node.fence").one()
        assert fence is not None and fence.fenced is True
        assert fence.reason == "T-07 crash after fence commit"
        assert session.status == "terminated"
        assert session.terminal_ticket_hash is None
        assert instance.status == "stopped"
        assert audit.after_summary["terminatedSessions"] == 1
        assert audit.after_summary["stoppedContainers"] == 0
        _assert_no_cleanup_task_table(db)
    assert containers[str(base.session_id)] == "running", "no Agent cleanup ran"

    # Simulate API restart + the only existing recovery path: the reaper.
    calls = []
    monkeypatch.setattr(worker, "SessionLocal", env.Session)
    monkeypatch.setattr(
        worker,
        "health_sandbox",
        lambda session_id, node_id="A": calls.append(("health", str(session_id), node_id)) or {"status": "running", "last_activity_at": None},
    )
    monkeypatch.setattr(
        worker,
        "stop_sandbox",
        lambda session_id, node_id="A": calls.append(("stop", str(session_id), node_id)) or {"status": "stopped"},
    )
    monkeypatch.setattr(
        worker,
        "delete_sandbox",
        lambda session_id, node_id="A": calls.append(("delete", str(session_id), node_id)) or {"ok": True},
    )
    worker.reap_sessions()
    assert calls == [], "reaper does not process terminated/fenced sessions or orphan containers"
    assert containers[str(base.session_id)] == "running"
    with env.Session() as db:
        assert db.get(models.LabSession, base.session_id).status == "terminated"


class _SimulatedProcessExit(BaseException):
    pass


def test_t07_api_crash_during_agent_stop_leaves_no_fence_or_cleanup(env, monkeypatch):
    """Additional T-07 observation: an uncatchable process exit during the
    synchronous Agent stop aborts before commit; nothing durable is written."""
    base = create_learning_base(
        env,
        username="t07crash",
        create_workspace=True,
        session_status="ready",
        ticket=True,
    )
    containers = {str(base.session_id): "running"}

    def crash_stop(session_id, node_id="A"):
        raise _SimulatedProcessExit("simulated process kill during Agent stop")

    monkeypatch.setattr(fence_service, "stop_sandbox", crash_stop)
    with pytest.raises(_SimulatedProcessExit):
        _fence(env, base, reason="T-07 crash during stop")

    with env.Session() as db:
        fence = db.get(models.NodeFence, "A")
        session = db.get(models.LabSession, base.session_id)
        instance = db.get(models.SandboxInstance, base.instance_id)
        # Nothing committed: Fence did not become durable at all.
        assert fence is None
        assert session.status == "ready"
        assert session.terminal_ticket_hash is not None
        assert instance.status == "running"
        _assert_no_cleanup_task_table(db)
    assert containers[str(base.session_id)] == "running"
