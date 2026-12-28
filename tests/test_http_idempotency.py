import sys
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.http_idempotency as http_idempotency  # noqa: E402
from app.http_idempotency import IdempotencyMiddleware  # noqa: E402
from app.models import IdempotencyRecord  # noqa: E402
from app.security import create_access_token  # noqa: E402


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self.rows[0] if self.rows else None


class _FakeDB:
    def __init__(self):
        self.records = []

    def execute(self, *args, **kwargs):
        return None

    def query(self, model):
        if model is IdempotencyRecord:
            return _Query(self.records)
        return _Query([])

    def add(self, obj):
        self.records.append(obj)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def test_idempotency_middleware_replays_and_detects_body_conflict(monkeypatch):
    fake_db = _FakeDB()
    monkeypatch.setattr(http_idempotency, "SessionLocal", lambda: fake_db)

    app = FastAPI()
    app.add_middleware(IdempotencyMiddleware)
    calls = {"count": 0}

    @app.post("/api/v1/items")
    def create_item(payload: dict):
        calls["count"] += 1
        return {"created": calls["count"], "name": payload.get("name")}

    client = TestClient(app)
    user_id = uuid.uuid4()
    token = create_access_token(str(user_id), ["teacher"])
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": "key-1"}

    first = client.post("/api/v1/items", json={"name": "a"}, headers=headers)
    assert first.status_code == 200
    assert first.json()["created"] == 1
    second = client.post("/api/v1/items", json={"name": "a"}, headers=headers)
    assert second.status_code == 200
    assert second.json()["created"] == 1
    assert second.headers.get("x-idempotent-replay") == "true"
    assert calls["count"] == 1

    conflict = client.post("/api/v1/items", json={"name": "b"}, headers=headers)
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "idempotency_conflict"
    assert calls["count"] == 1


def test_sensitive_auth_responses_are_never_cached(monkeypatch):
    fake_db = _FakeDB()
    monkeypatch.setattr(http_idempotency, "SessionLocal", lambda: fake_db)

    app = FastAPI()
    app.add_middleware(IdempotencyMiddleware)
    calls = {"reset": 0, "create": 0, "roster": 0, "generic": 0}

    @app.post("/api/v1/users/{user_id}/reset-password")
    def reset(user_id: str):
        calls["reset"] += 1
        return {"temporaryPassword": f"pw-{calls['reset']}"}

    @app.post("/api/v1/admin/users")
    def create_user():
        calls["create"] += 1
        return {"temporaryPassword": f"pw-{calls['create']}"}

    @app.post("/api/v1/courses/{course_id}/roster/import")
    def roster_import(course_id: str):
        calls["roster"] += 1
        return {"created": [{"initialPassword": f"pw-{calls['roster']}"}]}

    @app.post("/api/v1/items")
    def generic(payload: dict):
        calls["generic"] += 1
        return {"nested": {"temporaryPassword": f"pw-{calls['generic']}"}}

    client = TestClient(app)
    token = create_access_token(str(uuid.uuid4()), ["admin"])
    paths = {
        "reset": f"/api/v1/users/{uuid.uuid4()}/reset-password",
        "create": "/api/v1/admin/users",
        "roster": f"/api/v1/courses/{uuid.uuid4()}/roster/import",
        "generic": "/api/v1/items",
    }
    for label, path in paths.items():
        headers = {
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": f"key-{label}",
        }
        first = client.post(path, json={}, headers=headers)
        second = client.post(path, json={}, headers=headers)
        assert first.status_code == 200
        assert second.status_code == 200
        assert second.headers.get("x-idempotent-replay") is None
        assert calls[label] == 2
    assert fake_db.records == []
