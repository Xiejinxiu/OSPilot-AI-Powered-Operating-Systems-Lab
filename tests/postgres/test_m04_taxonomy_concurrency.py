"""M04 PostgreSQL concurrency: reciprocal category reparenting must not form a cycle.

This test requires a real PostgreSQL 16 server (``TEST_DATABASE_URL``).  Each
HTTP request receives its own SQLAlchemy Session and therefore its own pooled
PostgreSQL connection.  A CommitGate parks the first request before COMMIT so
the second request is forced to read/decide against the same stale tree.
"""
from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[2]
API_DIR = ROOT / "services" / "api"
PG_DIR = Path(__file__).resolve().parent
for _path in (API_DIR, PG_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

os.environ.setdefault("JWT_SECRET", "test-jwt-secret-" + "x" * 48)
os.environ.setdefault("AGENT_TOKEN", "test-agent-token-" + "y" * 48)

import app.models as models  # noqa: E402
from app.main import app  # noqa: E402
from app.security import hash_password  # noqa: E402
from pg_support import GATE_HEADER, join_thread  # noqa: E402

pytestmark = pytest.mark.postgres

ORIGIN = "http://testserver"
PASSWORD = "password123"


def http(method: str, path: str, *, headers=None, json_body=None, gate=None):
    request_headers = dict(headers or {})
    if gate is not None:
        request_headers[GATE_HEADER] = gate.name
    client = TestClient(app)
    try:
        return client.request(
            method,
            path,
            headers=request_headers,
            json=json_body,
            follow_redirects=True,
        )
    finally:
        client.close()


def login(username: str):
    response = http(
        "POST",
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN},
        json_body={"username": username, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    return response.json()["accessToken"]


def auth_headers(token: str):
    return {"Origin": ORIGIN, "Authorization": f"Bearer {token}"}


def create_admin(env, username: str = "m04-admin"):
    with env.Session() as db:
        role = db.query(models.Role).filter(models.Role.code == "admin").first()
        if role is None:
            role = models.Role(code="admin", name="admin")
            db.add(role)
            db.flush()
        user = models.User(
            username=username,
            display_name=username,
            password_hash=hash_password(PASSWORD),
            must_change_password=False,
            is_active=True,
        )
        db.add(user)
        db.flush()
        db.add(models.UserRole(user_id=user.id, role_id=role.id))
        db.commit()


def create_root_categories(env):
    with env.Session() as db:
        a = models.QuestionCategory(code="m04-root-a", name="M04 Root A", sort_order=10)
        b = models.QuestionCategory(code="m04-root-b", name="M04 Root B", sort_order=20)
        db.add_all([a, b])
        db.commit()
        return a.id, b.id


def patch_category(token: str, category_id: uuid.UUID, parent_id: uuid.UUID, *, gate=None):
    return http(
        "PATCH",
        f"/api/v1/admin/question-categories/{category_id}",
        headers=auth_headers(token),
        json_body={"parentId": str(parent_id)},
        gate=gate,
    )


def wait_for_blocked_or_finished(thread, env, timeout: float = 15.0) -> str:
    """Return once the second request either blocks on PG or has already finished."""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not thread.is_alive():
            return "finished"
        with env.engine.connect() as conn:
            waiting = conn.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() "
                    "AND pid <> pg_backend_pid() "
                    "AND wait_event_type = 'Lock'"
                )
            ).scalar_one()
            ungranted = conn.execute(
                text(
                    "SELECT count(*) FROM pg_locks l "
                    "JOIN pg_stat_activity a ON a.pid = l.pid "
                    "WHERE NOT l.granted AND a.datname = current_database() "
                    "AND l.pid <> pg_backend_pid()"
                )
            ).scalar_one()
        if int(waiting) > 0 and int(ungranted) > 0:
            return "blocked"
    raise AssertionError("competing request neither finished nor waited on a PostgreSQL lock")


def category_parents(env, a_id: uuid.UUID, b_id: uuid.UUID):
    with env.Session() as db:
        a = db.get(models.QuestionCategory, a_id)
        b = db.get(models.QuestionCategory, b_id)
        assert a is not None and b is not None
        return a.parent_id, b.parent_id


def parent_chain_has_cycle(env, start_id: uuid.UUID) -> bool:
    seen: set[uuid.UUID] = set()
    current = start_id
    with env.Session() as db:
        while current is not None:
            if current in seen:
                return True
            seen.add(current)
            row = db.get(models.QuestionCategory, current)
            current = row.parent_id if row is not None else None
    return False


def active_transaction_backend_pids(env) -> set[int]:
    with env.engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT pid FROM pg_stat_activity "
                "WHERE datname = current_database() "
                "AND pid <> pg_backend_pid() "
                "AND xact_start IS NOT NULL"
            )
        ).all()
    return {int(row[0]) for row in rows}


def test_concurrent_reciprocal_reparent_cannot_form_cycle(pg_env):
    env = pg_env
    create_admin(env)
    token = login("m04-admin")
    a_id, b_id = create_root_categories(env)
    gate = env.new_gate()

    first = env.spawn(
        lambda: patch_category(token, a_id, b_id, gate=gate),
        "m04-reparent-a-under-b",
    )
    gate.wait_reached()
    second = env.spawn(
        lambda: patch_category(token, b_id, a_id),
        "m04-reparent-b-under-a",
    )
    outcome = wait_for_blocked_or_finished(second, env)
    active_pids = active_transaction_backend_pids(env)
    gate.release.set()
    first_response = join_thread(first)
    second_response = join_thread(second)

    a_parent, b_parent = category_parents(env, a_id, b_id)
    detail = (
        f"outcome={outcome} first={first_response.status_code}:{first_response.text} "
        f"second={second_response.status_code}:{second_response.text} "
        f"a.parent={a_parent} b.parent={b_parent}"
    )
    assert not (a_parent == b_id and b_parent == a_id), f"category cycle persisted: {detail}"
    assert len(active_pids) >= 2, f"expected two independent PG transactions, got pids={active_pids}; {detail}"
    assert first_response.status_code == 200, detail
    assert second_response.status_code in {400, 409}, detail
    assert outcome == "blocked", f"second request was not serialized behind the first: {detail}"
    assert a_parent == b_id and b_parent is None, detail
    assert not parent_chain_has_cycle(env, a_id), detail
    assert not parent_chain_has_cycle(env, b_id), detail
