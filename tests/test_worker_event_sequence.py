import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.worker as worker  # noqa: E402


class _FakeQuery:
    def __init__(self, db):
        self.db = db

    def filter(self, *args, **kwargs):
        return self

    def scalar(self):
        return self.db.visible_max


class _FakeSession:
    """Session double that only exposes events after flush()."""

    def __init__(self):
        self.visible_max = 0
        self.pending = []
        self.flushed = []
        self.locks = []

    def execute(self, statement, params=None):
        key = (params or {}).get("key")
        if key:
            self.locks.append(key)

    def query(self, *args, **kwargs):
        return _FakeQuery(self)

    def add(self, event):
        self.pending.append(event)

    def flush(self):
        if not self.pending:
            return
        self.visible_max = max(self.visible_max, max(event.seq for event in self.pending))
        self.flushed.extend(self.pending)
        self.pending.clear()


def test_add_event_allocates_unique_sequences_before_commit():
    db = _FakeSession()
    run_id = uuid.uuid4()

    first = worker.add_event(db, run_id, "stage", {"runId": str(run_id), "stage": "running"})
    second = worker.add_event(db, run_id, "progress", {"runId": str(run_id), "done": 0})

    assert (first, second) == (1, 2)
    assert [event.seq for event in db.flushed] == [1, 2]
    assert [event.student_payload["seq"] for event in db.flushed] == [1, 2]
    assert len(db.locks) == 2
    assert all(str(run_id) in key for key in db.locks)
