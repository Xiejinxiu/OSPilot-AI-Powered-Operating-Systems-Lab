"""Fixtures for M01 PostgreSQL concurrency tests.

These tests must run against a real PostgreSQL server (``TEST_DATABASE_URL``).
They never fall back to SQLite.  When the variable is unset or the server is
unreachable a local run skips with an explicit reason.  CI sets
``REQUIRE_POSTGRES_TESTS=1`` so a missing/unreachable server fails the job
instead of silently skipping the concurrency coverage.

Concurrency is controlled deterministically:

* the request's own DB session is created by the ``get_db`` override and tagged
  with a gate name taken from the ``X-PG-Test-Commit-Gate`` request header;
* the patched ``Session.commit`` parks that thread *before* the real COMMIT
  while it still holds its row locks;
* ``pg_stat_activity`` / ``pg_locks`` are polled to confirm the second
  transaction is actually waiting on a lock before the gate is released.

Nothing in ``services/api`` is changed; the gate header is ignored by the
application and the agent-side Docker/WebSocket calls are replaced with
in-process stubs that only record their invocations.
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import Request
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session as SASession
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[2]
API_DIR = ROOT / "services" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))
PG_DIR = Path(__file__).resolve().parent
if str(PG_DIR) not in sys.path:
    sys.path.insert(0, str(PG_DIR))

# Keep direct collection safe even if the parent tests/conftest.py was not
# loaded first.
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-" + "x" * 48)
os.environ.setdefault("AGENT_TOKEN", "test-agent-token-" + "y" * 48)
from pg_support import (  # noqa: E402
    COMMIT_GATES,
    GATE_HEADER,
    CommitGate,
    ThreadTracker,
    require_or_skip,
)


@pytest.fixture(scope="session")
def pg_engine():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        require_or_skip(
            "TEST_DATABASE_URL is not set; M01 PostgreSQL concurrency tests need a "
            "real PostgreSQL 16 server and never fall back to SQLite",
            pytest_module=pytest,
        )
    parsed = make_url(url)
    if not parsed.drivername.startswith("postgresql"):
        pytest.fail(
            f"TEST_DATABASE_URL must point at PostgreSQL, got driver {parsed.drivername!r}"
        )
    database = parsed.database or ""
    if "test" not in database.lower() and os.environ.get("PG_TEST_ALLOW_NON_TEST_DB") != "1":
        pytest.fail(
            "refusing to drop/truncate non-test database "
            f"{database!r}; TEST_DATABASE_URL must name a test database"
        )

    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=20,
        max_overflow=20,
        future=True,
    )
    try:
        with engine.connect() as conn:
            version_num = int(conn.execute(text("SHOW server_version_num")).scalar_one())
            version = conn.execute(text("SHOW server_version")).scalar_one()
    except Exception as exc:  # connection refused, wrong credentials, ...
        engine.dispose()
        require_or_skip(
            f"PostgreSQL at TEST_DATABASE_URL is unreachable: {exc}",
            pytest_module=pytest,
        )
    if version_num < 160000:
        engine.dispose()
        pytest.fail(f"PostgreSQL 16+ is required, server reports {version!r}")

    import app.models  # noqa: F401
    from app.db import Base

    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def _truncate_all(engine) -> None:
    from app.db import Base

    preparer = engine.dialect.identifier_preparer
    tables = ", ".join(preparer.quote(table.name) for table in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture()
def pg_env(pg_engine, monkeypatch):
    """Fresh schema data, real PG sessions, stubbed Agent calls, commit gates."""

    from app.main import app
    from app.security import get_db
    import app.services.node_scheduler as node_scheduler
    import app.modules.sessions.service as sessions_service

    _truncate_all(pg_engine)
    TestSession = sessionmaker(
        bind=pg_engine, autoflush=False, expire_on_commit=False, future=True
    )

    def override_get_db(request: Request):
        db = TestSession()
        gate_name = request.headers.get(GATE_HEADER)
        if gate_name:
            db.info["_pg_test_commit_gate"] = gate_name
        try:
            yield db
        finally:
            db.close()

    original_commit = SASession.commit

    def gated_commit(self, *args, **kwargs):
        gate_name = self.info.pop("_pg_test_commit_gate", None)
        gate = COMMIT_GATES.get(gate_name) if gate_name else None
        if gate is not None:
            gate.park()
        return original_commit(self, *args, **kwargs)

    monkeypatch.setattr(SASession, "commit", gated_commit)

    calls: dict[str, list] = {"stop": [], "disconnect": [], "create": [], "delete": []}

    def fake_stop(sandbox_id, node_id="A"):
        calls["stop"].append((sandbox_id, node_id))
        return {"status": "stopped"}

    def fake_disconnect(sandbox_id, node_id="A", auth_jti=None):
        calls["disconnect"].append((sandbox_id, node_id, auth_jti))
        return {"closed": 0}

    def fake_create(payload, node_id="A"):
        calls["create"].append((dict(payload), node_id))
        return {
            "container_id": f"container-{payload.get('session_id', 'x')[:8]}",
            "host_port": None,
            "status": "running",
            "profile_digest": "test",
        }

    def fake_delete(sandbox_id, node_id="A"):
        calls["delete"].append((sandbox_id, node_id))
        return {"ok": True}

    monkeypatch.setattr(sessions_service, "stop_sandbox", fake_stop)
    monkeypatch.setattr(sessions_service, "disconnect_sandbox", fake_disconnect)
    monkeypatch.setattr(sessions_service, "create_sandbox", fake_create)
    monkeypatch.setattr(sessions_service, "delete_sandbox", fake_delete)
    # Node selection probes the Agent's /healthz before creating a sandbox.
    # Keep that out-of-process dependency stubbed and clear the TTL cache so
    # every test starts from the same state.
    node_scheduler._NODE_HEALTH_CACHE.clear()
    monkeypatch.setattr(node_scheduler, "agent_health", lambda node_id="A": True)

    app.dependency_overrides[get_db] = override_get_db

    gates: list[CommitGate] = []
    tracker = ThreadTracker()

    def new_gate() -> CommitGate:
        gate = CommitGate(f"pg-gate-{uuid.uuid4().hex}")
        COMMIT_GATES[gate.name] = gate
        gates.append(gate)
        return gate

    env = SimpleNamespace(
        engine=pg_engine,
        Session=TestSession,
        app=app,
        calls=calls,
        new_gate=new_gate,
        spawn=lambda fn, name="pg-worker": tracker.spawn(fn, name=name),
        threads=tracker,
        gate_header=GATE_HEADER,
    )
    try:
        yield env
    finally:
        for gate in gates:
            gate.release.set()
        for thread in tracker.threads:
            thread.join(timeout=20)
        alive = [thread.name for thread in tracker.threads if thread.is_alive()]
        app.dependency_overrides.pop(get_db, None)
        for gate in gates:
            COMMIT_GATES.pop(gate.name, None)
        node_scheduler._NODE_HEALTH_CACHE.clear()
        if alive:
            raise AssertionError(f"worker threads still alive after teardown: {alive}")
