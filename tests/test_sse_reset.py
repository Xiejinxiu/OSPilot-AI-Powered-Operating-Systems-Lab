import asyncio
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.modules.grading.router as grading_router  # noqa: E402


class Query:
    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def all(self):
        return []


class EventSession:
    def __init__(self, run):
        self.run = run

    def query(self, model):
        return Query()

    def get(self, model, ident):
        return self.run

    def close(self):
        return None


class InitialDB:
    def __init__(self, submission):
        self.submission = submission

    def get(self, model, ident):
        return self.submission


class Request:
    async def is_disconnected(self):
        return False


def test_old_last_event_id_emits_reset_for_new_run(monkeypatch):
    user = SimpleNamespace(id=uuid.uuid4())
    submission = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=user.id,
        course_id=uuid.uuid4(),
    )
    run = SimpleNamespace(id=uuid.uuid4(), status="done", score=100, max_score=100, error_code=None)
    monkeypatch.setattr(grading_router, "current_role_set", lambda db, user_id: {"student"})
    monkeypatch.setattr(grading_router, "get_latest_run", lambda db, s: run)
    monkeypatch.setattr(grading_router, "SessionLocal", lambda: EventSession(run))

    async def collect():
        response = await grading_router.submission_events(
            submission.id,
            Request(),
            last_event_id="old-run-id:9",
            user=user,
            db=InitialDB(submission),
        )
        chunks = []
        async for chunk in response.body_iterator:
            chunks.append(chunk)
        return "".join(chunks)

    body = asyncio.run(collect())
    assert "event: reset" in body
    assert f"id: {run.id}:0" in body
    assert '"reason": "run_changed"' in body
    assert "event: done" in body


def test_terminal_run_without_events_gets_synthetic_final_event(monkeypatch):
    user = SimpleNamespace(id=uuid.uuid4())
    submission = SimpleNamespace(id=uuid.uuid4(), user_id=user.id, course_id=uuid.uuid4())
    run = SimpleNamespace(id=uuid.uuid4(), status="done", score=87, max_score=100, error_code=None)
    monkeypatch.setattr(grading_router, "current_role_set", lambda db, user_id: {"student"})
    monkeypatch.setattr(grading_router, "get_latest_run", lambda db, s: run)
    monkeypatch.setattr(grading_router, "SessionLocal", lambda: EventSession(run))

    async def collect():
        response = await grading_router.submission_events(
            submission.id,
            Request(),
            last_event_id=None,
            user=user,
            db=InitialDB(submission),
        )
        return "".join([chunk async for chunk in response.body_iterator])

    body = asyncio.run(collect())
    assert "event: done" in body
    assert '"score": 87' in body
    assert '"synthetic": true' in body


def test_expired_cursor_emits_reset_before_synthetic_done(monkeypatch):
    user = SimpleNamespace(id=uuid.uuid4())
    submission = SimpleNamespace(id=uuid.uuid4(), user_id=user.id, course_id=uuid.uuid4())
    run = SimpleNamespace(id=uuid.uuid4(), status="done", score=87, max_score=100, error_code=None)
    monkeypatch.setattr(grading_router, "current_role_set", lambda db, user_id: {"student"})
    monkeypatch.setattr(grading_router, "get_latest_run", lambda db, s: run)
    monkeypatch.setattr(grading_router, "SessionLocal", lambda: EventSession(run))

    async def collect():
        response = await grading_router.submission_events(
            submission.id,
            Request(),
            last_event_id=f"{run.id}:5",
            user=user,
            db=InitialDB(submission),
        )
        return "".join([chunk async for chunk in response.body_iterator])

    body = asyncio.run(collect())
    assert '"reason": "events_expired"' in body
    assert "event: done" in body


class ClosingRequest:
    def __init__(self):
        self.calls = 0

    async def is_disconnected(self):
        self.calls += 1
        return self.calls >= 2


def test_stream_awaits_disconnect_check(monkeypatch):
    user = SimpleNamespace(id=uuid.uuid4())
    submission = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=user.id,
        course_id=uuid.uuid4(),
    )
    run = SimpleNamespace(id=uuid.uuid4(), status="running", score=None, max_score=100, error_code=None)
    request = ClosingRequest()
    monkeypatch.setattr(grading_router, "current_role_set", lambda db, user_id: {"student"})
    monkeypatch.setattr(grading_router, "get_latest_run", lambda db, s: run)
    monkeypatch.setattr(grading_router, "SessionLocal", lambda: EventSession(run))
    real_sleep = asyncio.sleep
    monkeypatch.setattr(grading_router.asyncio, "sleep", lambda *args: real_sleep(0))

    async def collect():
        response = await grading_router.submission_events(
            submission.id,
            request,
            last_event_id=None,
            user=user,
            db=InitialDB(submission),
        )
        async for _ in response.body_iterator:
            pass

    asyncio.run(collect())
    assert request.calls == 2
