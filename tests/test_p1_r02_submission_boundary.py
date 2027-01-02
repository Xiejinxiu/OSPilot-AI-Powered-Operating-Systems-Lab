import inspect
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.modules.sessions.service as sessions_service  # noqa: E402
import app.modules.submissions.router as submissions_router  # noqa: E402
from app.models import Workspace  # noqa: E402


class FakeQuery:
    def __init__(self, workspace, log):
        self.workspace = workspace
        self.log = log

    def filter(self, *args, **kwargs):
        self.log.append("filter")
        return self

    def with_for_update(self, *args, **kwargs):
        self.log.append("with_for_update")
        return self

    def populate_existing(self):
        self.log.append("populate_existing")
        return self

    def first(self):
        self.log.append("first")
        return self.workspace


class FakeDB:
    def __init__(self, workspace):
        self.workspace = workspace
        self.log = []
        self.commits = 0
        self.rollbacks = 0

    def query(self, model):
        assert model is Workspace
        return FakeQuery(self.workspace, self.log)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def test_m06_usage_command_locks_and_refreshes_before_updating():
    workspace = SimpleNamespace(used_bytes=100)
    db = FakeDB(workspace)

    sessions_service.record_workspace_snapshot_usage(db, uuid.uuid4(), 64)

    assert workspace.used_bytes == 100
    assert "with_for_update" in db.log
    assert "populate_existing" in db.log
    assert db.log.index("with_for_update") < db.log.index("populate_existing")
    assert db.log.index("populate_existing") < db.log.index("first")
    assert db.commits == 0
    assert db.rollbacks == 0


def test_m06_usage_command_raises_high_water_mark_without_commit():
    workspace = SimpleNamespace(used_bytes=100)
    db = FakeDB(workspace)

    sessions_service.record_workspace_snapshot_usage(db, uuid.uuid4(), 250)

    assert workspace.used_bytes == 250
    assert db.commits == 0
    assert db.rollbacks == 0


def test_m06_usage_command_handles_null_usage_without_commit():
    workspace = SimpleNamespace(used_bytes=None)
    db = FakeDB(workspace)

    sessions_service.record_workspace_snapshot_usage(db, uuid.uuid4(), 80)

    assert workspace.used_bytes == 80
    assert db.commits == 0


def test_m06_usage_command_missing_workspace_is_noop():
    db = FakeDB(None)

    sessions_service.record_workspace_snapshot_usage(db, uuid.uuid4(), 250)

    assert db.commits == 0
    assert db.rollbacks == 0


def test_m08_uses_m06_usage_command_and_has_no_direct_workspace_write():
    assert (
        submissions_router.record_workspace_snapshot_usage
        is sessions_service.record_workspace_snapshot_usage
    )
    assert hasattr(submissions_router, "WorkspaceSnapshot")
    # The router may lock Workspace to serialize throttle checks, but usage
    # writes still go exclusively through M06's command.
    assert hasattr(submissions_router, "Workspace")
    assert "record_workspace_snapshot_usage(db, session.workspace_id, blob.size)" in (
        inspect.getsource(submissions_router)
    )
    assert "used_bytes" not in inspect.getsource(submissions_router)
    assert "with_for_update" in inspect.getsource(submissions_router)
