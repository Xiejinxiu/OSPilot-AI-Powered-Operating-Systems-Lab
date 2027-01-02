"""M03 Phase 2A: T-04/T-05 Fence vs session creation/resume on real PostgreSQL.

Only Agent HTTP is stubbed (allowed).  Session creation/resume, node selection,
DB transactions and Fence all execute the real production functions.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
API_DIR = ROOT / "services" / "api"
PG_DIR = Path(__file__).resolve().parent
for _path in (API_DIR, PG_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import app.models as models  # noqa: E402
import app.modules.sessions.fence_service as fence_service  # noqa: E402
import app.modules.sessions.service as sessions_service  # noqa: E402
import app.services.node_scheduler as node_scheduler  # noqa: E402
from m03_support import (  # noqa: E402
    add_session_for_new_user,
    create_learning_base,
)
from pg_support import join_thread  # noqa: E402

pytestmark = pytest.mark.postgres


@pytest.fixture
def env(pg_env):
    """Alias the shared real-PostgreSQL fixture for compact M03 test code."""
    return pg_env


def _launch(env, base, *, mode: str = "terminal"):
    """Invoke the real launch_or_resume_session with its own DB session."""
    with env.Session() as db:
        user = db.get(models.User, base.user_id)
        aq = db.get(models.AssignmentQuestion, base.assignment_question_id)
        aqv = db.get(models.AssignmentQuestionVersion, base.aqv_id)
        assignment = db.get(models.Assignment, base.assignment_id)
        return sessions_service.launch_or_resume_session(
            db, user, aq, aqv, assignment, mode, False, auth_jti=base.jti
        )


def _fence(env, base, fenced: bool, reason: str):
    with env.Session() as db:
        admin = db.get(models.User, base.admin_id)
        return node_scheduler.set_node_fence(db, "A", fenced, reason, admin)


def test_t04_fence_races_new_session_creation_toctou(env, monkeypatch):
    """T-04 CURRENT BUG: Fence commits while a session is between fence-read
    and Agent creation; the session still commits ready on the fenced node."""
    base = create_learning_base(
        env,
        username="t04",
        create_workspace=False,
        session_status=None,
    )
    entered = threading.Event()
    release = threading.Event()
    create_calls = []

    def blocking_create(payload, node_id="A"):
        create_calls.append((dict(payload), node_id))
        entered.set()
        if not release.wait(timeout=20):
            raise AssertionError("test never released simulated Agent create")
        return {
            "container_id": "container-t04",
            "host_port": 21000,
            "status": "running",
            "profile_digest": "sha256:" + "b" * 64,
        }

    monkeypatch.setattr(sessions_service, "create_sandbox", blocking_create)
    monkeypatch.setattr(
        fence_service,
        "stop_sandbox",
        lambda *args, **kwargs: {"status": "stopped"},
    )

    thread = env.spawn(lambda: _launch(env, base), name="m03-t04-session")
    try:
        assert entered.wait(timeout=15), "session creation did not reach Agent create"
        # At this point the request has already read NodeFence=false (it is
        # inside create_sandbox now).  Its LabSession row is still uncommitted,
        # so Fence's active-session scan cannot see it.
        with env.Session() as db:
            committed_sessions = db.query(models.LabSession).all()
            assert committed_sessions == []
            assert db.get(models.NodeFence, "A") is None

        fence_result = _fence(env, base, True, "T-04 fence during session create")
        assert fence_result["fenced"] is True
        with env.Session() as db:
            assert db.get(models.NodeFence, "A").fenced is True
            # The in-flight session is still uncommitted and invisible.
            assert db.query(models.LabSession).count() == 0
    finally:
        release.set()
        result = join_thread(thread, timeout=20)

    assert result["status"] == "ready"
    assert result["nodeId"] == "A"
    assert len(create_calls) == 1
    with env.Session() as db:
        sessions = db.query(models.LabSession).all()
        instances = db.query(models.SandboxInstance).all()
        fence = db.get(models.NodeFence, "A")
        # CURRENT BUG: Fence is committed as true, but the session is now
        # ready on node A and a SandboxInstance was created for it.
        assert fence is not None and fence.fenced is True
        assert len(sessions) == 1
        assert sessions[0].status == "ready"
        assert sessions[0].node_id == "A"
        assert len(instances) == 1
        assert instances[0].status == "running"
        assert instances[0].session_id == sessions[0].id
    # Reservation was released by the real service finally block.
    assert node_scheduler._NODE_RESERVATIONS.get("A", 0) == 0
    assert node_scheduler._NODE_IDE_RESERVATIONS.get("A", 0) == 0


def test_t05_fence_races_stopped_session_resume(env, monkeypatch):
    """T-05 CURRENT BUG: stopped-session resume checks Fence once, then Fence
    commits while the request is deleting the old sandbox; the resume still
    creates a new container and overwrites terminated with ready."""
    base = create_learning_base(
        env,
        username="t05",
        create_workspace=True,
        session_status="stopped",
        ticket=True,
    )
    entered = threading.Event()
    release = threading.Event()
    delete_calls = []

    def blocking_delete(session_id, node_id="A"):
        delete_calls.append((str(session_id), node_id))
        entered.set()
        if not release.wait(timeout=20):
            raise AssertionError("test never released simulated Agent delete")
        return {"ok": True}

    monkeypatch.setattr(sessions_service, "delete_sandbox", blocking_delete)
    stop_calls = []
    monkeypatch.setattr(
        fence_service,
        "stop_sandbox",
        lambda session_id, node_id="A": stop_calls.append((str(session_id), node_id)) or {"status": "stopped"},
    )

    thread = env.spawn(lambda: _launch(env, base), name="m03-t05-resume")
    try:
        assert entered.wait(timeout=15), "stopped-session resume did not reach delete_sandbox"
        with env.Session() as db:
            row = db.get(models.LabSession, base.session_id)
            assert row.status == "stopped"
            assert db.get(models.NodeFence, "A") is None
        fence_result = _fence(env, base, True, "T-05 fence during stopped resume")
        assert fence_result["fenced"] is True
        assert fence_result["terminatedSessions"] == 1
        with env.Session() as db:
            row = db.get(models.LabSession, base.session_id)
            assert row.status == "terminated"
            assert row.terminal_ticket_hash is None
    finally:
        release.set()
        result = join_thread(thread, timeout=20)

    assert result["status"] == "ready"
    assert result["nodeId"] == "A"
    assert len(delete_calls) == 1
    assert len(env.calls["create"]) == 1, "Agent create was called after Fence committed"
    with env.Session() as db:
        row = db.get(models.LabSession, base.session_id)
        fence = db.get(models.NodeFence, "A")
        instances = (
            db.query(models.SandboxInstance)
            .filter(models.SandboxInstance.session_id == base.session_id)
            .all()
        )
        # CURRENT BUG: restore has overwritten Fence's terminated state and
        # recreated a running container on the fenced node.
        assert fence.fenced is True
        assert row.status == "ready"
        assert row.node_id == "A"
        assert row.generation == 2
        assert row.terminal_ticket_hash is not None
        assert any(instance.generation == 2 and instance.status == "running" for instance in instances)


def test_t05_stopped_session_resume_skips_capacity_and_health(env, monkeypatch):
    """T-05: restore path never calls reserve/choose, so it ignores a full
    node and an unhealthy node (real DB counts prove over-capacity)."""
    base = create_learning_base(
        env,
        username="t05cap",
        create_workspace=True,
        session_status="stopped",
        ticket=True,
    )
    # A second, already-live session fills the configured capacity of node A.
    add_session_for_new_user(env, base, "t05-other", session_status="ready", node_id="A")
    monkeypatch.setattr(node_scheduler.settings, "node_session_capacity", 1)

    reserve_calls = []
    health_calls = []

    def spy_reserve(db, mode):
        reserve_calls.append(mode)
        return node_scheduler.choose_workspace_node(db, mode)

    monkeypatch.setattr(sessions_service, "reserve_workspace_node", spy_reserve)
    monkeypatch.setattr(
        node_scheduler,
        "node_healthy",
        lambda node_id: health_calls.append(node_id) or False,
    )

    # Resume must succeed even though capacity=1 is already full and the
    # health probe is forced to report unhealthy.
    result = _launch(env, base)
    assert result["status"] == "ready"
    assert reserve_calls == [], "restore path did not perform capacity admission"
    assert health_calls == [], "restore path did not perform node health checking"
    with env.Session() as db:
        rows = db.query(models.LabSession).filter(
            models.LabSession.node_id == "A",
            models.LabSession.status.in_(("creating", "ready", "idle")),
        ).all()
        # CURRENT BUG: capacity is configured as 1, yet two live sessions exist.
        assert len(rows) == 2
        assert {row.status for row in rows} == {"ready"}
