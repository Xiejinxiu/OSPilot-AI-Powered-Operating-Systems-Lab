import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.modules.auth.router as auth_router  # noqa: E402
from app.models import RefreshToken, User  # noqa: E402


class FakeQuery:
    def __init__(self, token):
        self.token = token
        self.locked = False

    def filter(self, *args, **kwargs):
        return self

    def with_for_update(self):
        self.locked = True
        return self

    def populate_existing(self):
        return self

    def first(self):
        return self.token


class FakeDB:
    def __init__(self, token, user):
        self.query_obj = FakeQuery(token)
        self.user = user
        self.commits = 0
        self.added = []

    def query(self, model):
        return self.query_obj

    def get(self, model, ident, **kwargs):
        if model is User:
            return self.user
        return None

    def commit(self):
        self.commits += 1

    def add(self, obj):
        self.added.append(obj)

    def rollback(self):
        return None


def test_refresh_rotation_locks_the_refresh_row(monkeypatch):
    user = SimpleNamespace(
        id=uuid.uuid4(),
        is_active=True,
        session_epoch=0,
        updated_at=datetime.now(timezone.utc),
    )
    token = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=user.id,
        revoked_at=datetime.now(timezone.utc),
        replaced_by_id=None,
        expires_at=datetime.now(timezone.utc),
    )
    db = FakeDB(token, user)
    terminated = []
    monkeypatch.setattr(auth_router, "revoke_all_refresh_tokens", lambda db, user_id: None)
    monkeypatch.setattr(auth_router, "revoke_all_auth_sessions", lambda db, user_id: None)
    bumped = []
    monkeypatch.setattr(auth_router, "bump_session_epoch", lambda user: bumped.append(user))
    monkeypatch.setattr(
        auth_router, "terminate_user_sessions", lambda db, user_id: terminated.append(user_id)
    )
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "http",
            "path": "/api/v1/auth/refresh",
            "raw_path": b"/api/v1/auth/refresh",
            "query_string": b"",
            "headers": [
                (b"origin", b"http://testserver"),
                (b"cookie", f"{auth_router.settings.refresh_cookie_name}=reused-token".encode()),
            ],
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 1),
            "http_version": "1.1",
            "root_path": "",
        }
    )
    with pytest.raises(HTTPException) as exc:
        auth_router.refresh(request, Response(), db)
    assert exc.value.status_code == 401
    assert db.query_obj.locked
    assert db.commits == 1
    assert terminated == [token.user_id]
    assert bumped == [user]
