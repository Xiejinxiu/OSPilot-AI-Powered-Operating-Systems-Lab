import inspect
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.modules.sessions.fence_service as fence_service  # noqa: E402
import app.services.node_scheduler as node_scheduler  # noqa: E402
import app.services.regrade_service as regrade_service  # noqa: E402
from app.models import GradeRun, LabSession, SandboxInstance  # noqa: E402


class FakeQuery:
    def __init__(self, rows, log):
        self.rows = list(rows)
        self.log = log

    def filter(self, *args, **kwargs):
        self.log.append("filter")
        return self

    def order_by(self, *args, **kwargs):
        self.log.append("order_by")
        return self

    def with_for_update(self, *args, **kwargs):
        self.log.append("with_for_update")
        return self

    def populate_existing(self):
        self.log.append("populate_existing")
        return self

    def all(self):
        self.log.append("all")
        return self.rows


class FakeDB:
    def __init__(self, mapping=None):
        self.mapping = mapping or {}
        self.log = []
        self.commits = 0
        self.rollbacks = 0

    def query(self, model):
        return FakeQuery(self.mapping.get(model, []), self.log)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def _now():
    return datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)


def test_m06_fence_command_terminates_sessions_and_instances_without_commit(monkeypatch):
    now = _now()
    ok_session = SimpleNamespace(
        id=uuid.uuid4(),
        status="ready",
        updated_at=None,
        terminal_ticket_hash="hash",
        terminal_ticket_expires_at="expires",
        terminal_ticket_consumed_at="consumed",
    )
    failed_session = SimpleNamespace(
        id=uuid.uuid4(),
        status="idle",
        updated_at=None,
        terminal_ticket_hash="hash2",
        terminal_ticket_expires_at="expires2",
        terminal_ticket_consumed_at="consumed2",
    )
    instance = SimpleNamespace(status="running", updated_at=None)
    calls = []

    def fake_stop(session_id, node_id="A"):
        calls.append((session_id, node_id))
        if session_id == str(failed_session.id):
            raise RuntimeError("agent unavailable")
        return {"status": "stopped"}

    monkeypatch.setattr(fence_service, "stop_sandbox", fake_stop)
    db = FakeDB({LabSession: [ok_session, failed_session], SandboxInstance: [instance]})

    terminated, stopped = fence_service.terminate_sessions_for_node_fence(db, "A", now)

    assert (terminated, stopped) == (2, 1)
    assert calls == [(str(ok_session.id), "A"), (str(failed_session.id), "A")]
    for session in (ok_session, failed_session):
        assert session.status == "terminated"
        assert session.updated_at == now
        assert session.terminal_ticket_hash is None
        assert session.terminal_ticket_expires_at is None
        assert session.terminal_ticket_consumed_at is None
    assert instance.status == "stopped"
    assert instance.updated_at == now
    assert db.commits == 0
    assert db.rollbacks == 0


def test_m06_fence_command_missing_objects_is_noop():
    db = FakeDB({LabSession: [], SandboxInstance: []})

    assert fence_service.terminate_sessions_for_node_fence(db, "B", _now()) == (0, 0)
    assert db.commits == 0
    assert db.rollbacks == 0


def test_m09_fence_cancel_command_locks_ordered_runs_and_clears_leases_without_commit():
    now = _now()
    runs = [
        SimpleNamespace(
            id=uuid.uuid4(),
            status="queued",
            error_code=None,
            finished_at=None,
            lease_token="lease-q",
            lease_expires_at="expires-q",
        ),
        SimpleNamespace(
            id=uuid.uuid4(),
            status="preparing",
            error_code=None,
            finished_at=None,
            lease_token="lease-p",
            lease_expires_at="expires-p",
        ),
        SimpleNamespace(
            id=uuid.uuid4(),
            status="running",
            error_code=None,
            finished_at=now,
            lease_token="lease-r",
            lease_expires_at="expires-r",
        ),
    ]
    db = FakeDB({GradeRun: runs})

    cancelled = regrade_service.cancel_unfinished_runs_for_node_fence(db, "A", now)

    assert cancelled == 3
    for run in runs:
        assert run.status == "cancelled"
        assert run.error_code == "node_fenced"
        assert run.finished_at == now
        assert run.lease_token is None
        assert run.lease_expires_at is None
    assert db.log.index("filter") < db.log.index("order_by")
    assert db.log.index("order_by") < db.log.index("with_for_update")
    assert db.log.index("with_for_update") < db.log.index("populate_existing")
    assert db.log.index("populate_existing") < db.log.index("all")
    assert db.commits == 0
    assert db.rollbacks == 0


class DispatchDB:
    def __init__(self):
        self.commits = 0

    def commit(self):
        self.commits += 1


def test_m12_set_node_fence_dispatches_to_m06_and_m09_and_uses_returned_counts(monkeypatch):
    now = _now()
    row = SimpleNamespace(
        generation=0,
        fenced=False,
        reason="",
        updated_by=None,
        updated_at=None,
    )
    calls = []
    audited = {}

    monkeypatch.setattr(node_scheduler, "lock_node_fence", lambda db, node_id: row)
    monkeypatch.setattr(node_scheduler, "now_utc", lambda: now)
    monkeypatch.setattr(
        node_scheduler,
        "terminate_sessions_for_node_fence",
        lambda db, node_id, ts: calls.append(("sessions", node_id, ts)) or (2, 1),
    )
    monkeypatch.setattr(
        node_scheduler,
        "cancel_unfinished_runs_for_node_fence",
        lambda db, node_id, ts: calls.append(("runs", node_id, ts)) or 3,
    )

    def fake_audit(db, actor_id, action, resource_type, resource_id, course_id=None, **kwargs):
        audited.update(
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            after=kwargs.get("after"),
        )

    monkeypatch.setattr(node_scheduler, "audit", fake_audit)
    user = SimpleNamespace(id=uuid.uuid4())
    db = DispatchDB()

    result = node_scheduler.set_node_fence(db, "A", True, "reason", user)

    assert calls == [("sessions", "A", now), ("runs", "A", now)]
    assert result == {
        "nodeId": "A",
        "fenced": True,
        "generation": 1,
        "terminatedSessions": 2,
        "cancelledRuns": 3,
    }
    assert audited["action"] == "node.fence"
    assert audited["after"]["terminatedSessions"] == 2
    assert audited["after"]["stoppedContainers"] == 1
    assert audited["after"]["cancelledRuns"] == 3
    assert db.commits == 1


def test_m12_unfence_does_not_dispatch_state_commands(monkeypatch):
    now = _now()
    row = SimpleNamespace(generation=2, fenced=True, reason="", updated_by=None, updated_at=None)
    calls = []
    audited = {}

    monkeypatch.setattr(node_scheduler, "lock_node_fence", lambda db, node_id: row)
    monkeypatch.setattr(node_scheduler, "now_utc", lambda: now)
    monkeypatch.setattr(
        node_scheduler,
        "terminate_sessions_for_node_fence",
        lambda *args, **kwargs: calls.append("sessions"),
    )
    monkeypatch.setattr(
        node_scheduler,
        "cancel_unfinished_runs_for_node_fence",
        lambda *args, **kwargs: calls.append("runs"),
    )

    def fake_audit(db, actor_id, action, resource_type, resource_id, course_id=None, **kwargs):
        audited.update(action=action, after=kwargs.get("after"))

    monkeypatch.setattr(node_scheduler, "audit", fake_audit)
    db = DispatchDB()

    result = node_scheduler.set_node_fence(db, "A", False, "reason", SimpleNamespace(id=uuid.uuid4()))

    assert calls == []
    assert result == {
        "nodeId": "A",
        "fenced": False,
        "generation": 2,
        "terminatedSessions": 0,
        "cancelledRuns": 0,
    }
    assert audited["action"] == "node.unfence"
    assert audited["after"]["stoppedContainers"] == 0
    assert db.commits == 1


def test_m12_fence_has_no_direct_state_writes_and_m06_fence_has_no_reverse_imports():
    assert not hasattr(node_scheduler, "stop_sandbox")
    assert not hasattr(node_scheduler, "GradeRun")
    assert not hasattr(node_scheduler, "SandboxInstance")
    assert not hasattr(node_scheduler, "clear_terminal_ticket")
    assert not hasattr(node_scheduler, "ACTIVE_SESSION_STATES")
    assert node_scheduler.terminate_sessions_for_node_fence is fence_service.terminate_sessions_for_node_fence
    assert node_scheduler.cancel_unfinished_runs_for_node_fence is regrade_service.cancel_unfinished_runs_for_node_fence
    assert not hasattr(fence_service, "node_scheduler")
    assert not hasattr(fence_service, "sessions_service")

    source = inspect.getsource(node_scheduler.set_node_fence)
    assert "session.status =" not in source
    assert "run.status =" not in source
    assert "instance.status =" not in source
    assert "db.query(LabSession)" not in source
    assert "db.query(GradeRun)" not in source
    assert "db.query(SandboxInstance)" not in source
    assert "stop_sandbox" not in source
