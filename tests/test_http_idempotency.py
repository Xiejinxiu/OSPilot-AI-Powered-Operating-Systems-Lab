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
