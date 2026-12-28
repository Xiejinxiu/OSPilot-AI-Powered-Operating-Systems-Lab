import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import Response

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.modules.auth.router as auth_router  # noqa: E402
import app.modules.auth.schemas as auth_schemas  # noqa: E402
from app.main import app  # noqa: E402


def test_http_error_uses_problem_json():
    client = TestClient(app)
    response = client.post("/api/v1/auth/login", json={"username": "teacher", "password": "x"})
    assert response.status_code == 403
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["type"] == "about:blank"
    assert body["title"] == "Forbidden"
    assert body["status"] == 403
    assert body["detail"] == "trusted origin required"
    assert body["instance"] == "/api/v1/auth/login"
    assert body["code"] == "forbidden"
    assert body["requestId"] == response.headers["x-request-id"]


def test_validation_error_is_400_problem_json_without_echoing_input():
    client = TestClient(app)
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": "http://testserver"},
        json={"username": "teacher"},
    )
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "validation_error"
    assert body["detail"] == "request validation failed"
    assert "teacher" not in str(body)
    assert "input" not in body


def test_unknown_route_uses_problem_json():
    client = TestClient(app)
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "not_found"
    assert body["instance"] == "/api/v1/does-not-exist"


class _LoginQuery:
    def __init__(self, user):
        self.user = user

    def filter(self, *args, **kwargs):
        return self

    def with_for_update(self):
        return self

    def first(self):
        return self.user


class _LoginDB:
    def __init__(self, user):
        self.user = user

    def query(self, model):
        return _LoginQuery(self.user)


def test_locked_login_returns_retry_after():
    user = SimpleNamespace(
        locked_until=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "http",
            "path": "/api/v1/auth/login",
            "raw_path": b"/api/v1/auth/login",
            "query_string": b"",
            "headers": [(b"origin", b"http://testserver")],
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 1),
            "http_version": "1.1",
            "root_path": "",
        }
    )
    with pytest.raises(HTTPException) as exc:
        auth_router.login(
            auth_schemas.LoginRequest(username="teacher", password="x"),
            request,
            Response(),
            _LoginDB(user),
        )
    assert exc.value.status_code == 429
    assert int(exc.value.headers["Retry-After"]) >= 1
