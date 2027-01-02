from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.models as m  # noqa: E402
import app.modules.sessions.fence_service as fence_service  # noqa: E402
import app.services.regrade_service as regrade_service  # noqa: E402
from m03_support import add_session_for_new_user, create_learning_base, seed_grade_run  # noqa: E402

pytestmark = pytest.mark.postgres


def _now():
    return datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)


def test_m06_fence_command_terminates_active_sessions_and_instances_without_commit_real_postgres(
    pg_env, monkeypatch
):
    base = create_learning_base(
        pg_env,
        username="r05-m06-base",
        create_workspace=True,
        session_status="ready",
        ticket=True,
    )
    extra = add_session_for_new_user(
        pg_env,
        base,
        "r05-m06-extra",
        session_status="ready",
        ticket=True,
    )
    terminal = add_session_for_new_user(
        pg_env,
        base,
        "r05-m06-terminal",
        session_status="terminated",
        ticket=True,
    )
    now = _now()
    stop_calls = []

    def fake_stop(session_id, node_id="A"):
        stop_calls.append((session_id, node_id))
        return {"status": "stopped"}

    monkeypatch.setattr(fence_service, "stop_sandbox", fake_stop)

    with pg_env.Session() as db:
        terminated, stopped = fence_service.terminate_sessions_for_node_fence(db, "A", now)
        db.flush()
        with pg_env.engine.connect() as conn:
            visible = dict(
                conn.execute(
                    text("SELECT id::text, status FROM lab_sessions WHERE node_id = 'A'")
                ).all()
            )
        assert visible[str(base.session_id)] == "ready"
        assert visible[str(extra.session_id)] == "ready"
        assert visible[str(terminal.session_id)] == "terminated"
        db.rollback()

    assert (terminated, stopped) == (2, 2)
    assert sorted(stop_calls) == sorted(
        [
            (str(base.session_id), "A"),
            (str(extra.session_id), "A"),
        ]
    )
    with pg_env.Session() as db:
        assert db.get(m.LabSession, base.session_id).status == "ready"
        assert db.get(m.LabSession, extra.session_id).status == "ready"
        assert db.get(m.LabSession, base.session_id).terminal_ticket_hash is not None
        assert db.get(m.LabSession, terminal.session_id).terminal_ticket_hash is not None

    with pg_env.Session() as db:
        terminated, stopped = fence_service.terminate_sessions_for_node_fence(db, "A", now)
        db.commit()

    assert (terminated, stopped) == (2, 2)
    with pg_env.Session() as db:
        for session_id in (base.session_id, extra.session_id):
            session = db.get(m.LabSession, session_id)
            assert session.status == "terminated"
            assert session.updated_at == now
            assert session.terminal_ticket_hash is None
            assert session.terminal_ticket_expires_at is None
            assert session.terminal_ticket_consumed_at is None

        terminal_session = db.get(m.LabSession, terminal.session_id)
        assert terminal_session.status == "terminated"
        assert terminal_session.terminal_ticket_hash is not None

        instances = db.query(m.SandboxInstance).filter(m.SandboxInstance.node_id == "A").all()
        assert len(instances) == 3
        assert {instance.status for instance in instances} == {"stopped"}


def test_m09_fence_cancel_command_only_cancels_nonterminal_runs_without_commit_real_postgres(
    pg_env,
):
    now = _now()
    statuses = ("queued", "preparing", "running", "done", "error", "cancelled")
    seeded = {}
    for index, status in enumerate(statuses):
        base = create_learning_base(
            pg_env,
            username=f"r05-m09-{index}",
            create_workspace=True,
        )
        nonterminal = status in {"queued", "preparing", "running"}
        seeded[status] = seed_grade_run(
            pg_env,
            base,
            status=status,
            node_id="A",
            lease_token=f"lease-{status}" if nonterminal else None,
            lease_expires_at=now if nonterminal else None,
            worker_id="worker-a" if nonterminal else None,
        )

    with pg_env.Session() as db:
        cancelled = regrade_service.cancel_unfinished_runs_for_node_fence(db, "A", now)
        db.flush()
        with pg_env.engine.connect() as conn:
            visible = {
                row.status
                for row in conn.execute(
                    text("SELECT status FROM grade_runs WHERE node_id = 'A'")
                ).all()
            }
        assert visible == set(statuses)
        db.rollback()

    assert cancelled == 3
    with pg_env.Session() as db:
        assert {
            db.get(m.GradeRun, seeded[status].run_id).status for status in statuses
        } == set(statuses)
        assert db.query(m.NodeFence).count() == 0

    with pg_env.Session() as db:
        cancelled = regrade_service.cancel_unfinished_runs_for_node_fence(db, "A", now)
        db.commit()

    assert cancelled == 3
    with pg_env.Session() as db:
        for status in ("queued", "preparing", "running"):
            run = db.get(m.GradeRun, seeded[status].run_id)
            assert run.status == "cancelled"
            assert run.error_code == "node_fenced"
            assert run.finished_at == now
            assert run.lease_token is None
            assert run.lease_expires_at is None

        for status in ("done", "error", "cancelled"):
            run = db.get(m.GradeRun, seeded[status].run_id)
            assert run.status == status

        assert db.query(m.NodeFence).count() == 0
