import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.worker as worker  # noqa: E402
from app.models import (  # noqa: E402
    AssignmentQuestion,
    GradeRun,
    NodeFence,
    SnapshotBlob,
    Submission,
    WorkspaceSnapshot,
)


class FakeQuery:
    def __init__(self, value=None):
        self.value = value

    def filter(self, *args, **kwargs):
        return self

    def with_for_update(self, *args, **kwargs):
        return self

    def populate_existing(self):
        return self

    def delete(self):
        return 0

    def one_or_none(self):
        return self.value

    def first(self):
        return self.value

    def one(self):
        return self.value

    def scalar(self):
        return self.value if self.value is not None else 0


class FakeDB:
    def __init__(self, run, submission, snapshot, blob, aq, current=None):
        self.run = run
        self.submission = submission
        self.snapshot = snapshot
        self.blob = blob
        self.aq = aq
        self.current = current
        self.commits = 0
        self.node_fence = SimpleNamespace(
            node_id=worker.WORKER_NODE,
            fenced=False,
            generation=0,
        )

    def get(self, model, ident):
        if model is GradeRun:
            if ident == getattr(self.run, "id", None):
                return self.run
            if self.current is not None and ident == self.current.id:
                return self.current
            return None
        if model is Submission:
            return self.submission
        if model is WorkspaceSnapshot:
            return self.snapshot
        if model is SnapshotBlob:
            return self.blob
        if model is AssignmentQuestion:
            return self.aq
        if model is NodeFence:
            return self.node_fence
        return None

    def query(self, *args, **kwargs):
        if args and args[0] is GradeRun:
            return FakeQuery(self.run)
        if args and args[0] is NodeFence:
            return FakeQuery(self.node_fence)
        if args and args[0] is AssignmentQuestion:
            return FakeQuery(self.aq)
        return FakeQuery(None)

    def execute(self, *args, **kwargs):
        # lock_node_fence issues INSERT ... ON CONFLICT before its ORM SELECT;
        # this in-memory fake already exposes the node row via query(NodeFence).
        return None

    def add(self, obj):
        return None

    def commit(self):
        self.commits += 1

    def rollback(self):
        return None

    def close(self):
        return None


def make_case(current_version_id, existing_current_id):
    run = SimpleNamespace(
        id="new-run",
        submission_id="submission",
        lease_token="lease",
        status="running",
        started_at=None,
        finished_at=None,
        lease_expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        node_id=worker.WORKER_NODE,
        node_generation=0,
        max_score=100,
        assignment_question_version_id="aqv-v1",
        question_version_id="qv-v1",
        params_seed="seed-xyz",
        image_digest="",
        score=None,
        by_layer=None,
        error_code=None,
    )
    submission = SimpleNamespace(
        id="submission",
        assignment_question_id="aq",
        snapshot_id="snapshot",
        current_grade_run_id=existing_current_id,
    )
    snapshot = SimpleNamespace(id="snapshot", blob_id="blob")
    blob = SimpleNamespace(id="blob", sha256="a" * 64)
    aq = SimpleNamespace(id="aq", current_version_id=current_version_id)
    current = SimpleNamespace(id=existing_current_id, superseded_by=None) if existing_current_id else None
    db = FakeDB(run, submission, snapshot, blob, aq, current=current)
    return db, run, submission, current


def _run_process(db, monkeypatch):
    monkeypatch.setattr(worker, "SessionLocal", lambda: db)
    events = []

    def fake_add_event(db, run_id, event_type, student, teacher=None):
        events.append({"type": event_type, "student": student, "teacher": teacher})
        return len(events)

    monkeypatch.setattr(worker, "add_event", fake_add_event)
    captured = {}

    def fake_grade_run(payload, node_id="A"):
        captured.update(payload)
        return {
            "result": {
                "status": "done",
                "tests": [
                    {
                        "test_id": "build",
                        "kind": "validation",
                        "layer": "L1",
                        "status": "pass",
                        "points": 10,
                        "max_points": 10,
                        "message": "",
                        "detail": {"kind": "build"},
                    }
                ],
            },
            "image_digest": "b" * 64,
        }

    monkeypatch.setattr(worker, "grade_run", fake_grade_run)
    worker.process_run("new-run", "lease")
    return captured, events


def test_worker_commits_current_when_run_matches_current_version(monkeypatch):
    db, run, submission, current = make_case("aqv-v1", "old-current")
    captured, events = _run_process(db, monkeypatch)
    assert run.status == "done"
    assert submission.current_grade_run_id == "new-run"
    assert current.superseded_by == "new-run"
    assert run.image_digest == "b" * 64
    assert captured["params_seed"] == "seed-xyz"
    event_types = [event["type"] for event in events]
    assert "progress" in event_types
    assert "test" in event_types
    assert "done" in event_types
    assert next(event for event in events if event["type"] == "test")["teacher"]["testId"] == "build"


def test_worker_does_not_roll_back_current_for_older_version(monkeypatch):
    db, run, submission, current = make_case("aqv-v2", "old-current")
    _run_process(db, monkeypatch)
    assert run.status == "done"
    assert submission.current_grade_run_id == "old-current"
    assert current.superseded_by is None


def test_worker_forwards_expected_image_digest(monkeypatch):
    db, run, submission, current = make_case("aqv-v1", "old-current")
    run.image_digest = "c" * 64
    captured, _events = _run_process(db, monkeypatch)
    assert captured["params_seed"] == "seed-xyz"
    assert captured["expected_image_digest"] == "c" * 64
    assert run.image_digest == "b" * 64


class ReapQuery:
    def filter(self, *args, **kwargs):
        return self

    def delete(self, synchronize_session=False):
        return 4


class ReapDB:
    def __init__(self):
        self.commits = 0
        self.closed = False

    def query(self, model):
        return ReapQuery()

    def commit(self):
        self.commits += 1

    def rollback(self):
        return None

    def close(self):
        self.closed = True


def test_worker_reaps_expired_grade_events(monkeypatch):
    db = ReapDB()
    monkeypatch.setattr(worker, "SessionLocal", lambda: db)
    assert worker.reap_grade_events() == 4
    assert db.commits == 1
    assert db.closed is True
