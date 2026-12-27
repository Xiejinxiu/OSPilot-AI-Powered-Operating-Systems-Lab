import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import Response

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.modules.auth.router as auth_router  # noqa: E402
import app.modules.sessions.router as sessions_router  # noqa: E402
import app.modules.sessions.service as sessions_service  # noqa: E402
import app.security as security  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuthSession, LabSession, RefreshToken, User  # noqa: E402


def test_cookie_login_rejects_missing_origin():
    client = TestClient(app)
    response = client.post("/api/v1/auth/login", json={"username": "teacher", "password": "x"})
    assert response.status_code == 403


def test_logout_rejects_missing_origin():
    client = TestClient(app)
    response = client.post("/api/v1/auth/logout")
    assert response.status_code == 403


def test_logout_rejects_cross_site_origin():
    client = TestClient(app)
    response = client.post("/api/v1/auth/logout", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


def test_logout_accepts_same_origin():
    client = TestClient(app)
    response = client.post("/api/v1/auth/logout", headers={"Origin": "http://testserver"})
    assert response.status_code == 200


class _FakeQuery:
    def __init__(self, row):
        self.row = row

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self.row


class _FakeDB:
    def __init__(self, session=None, user=None, auth_session=None):
        self.session = session
        self.user = user
        self.auth_session = auth_session
        self.commits = 0
        self.added = []

    def get(self, model, ident, **kwargs):
        if model is LabSession:
            return self.session
        if model is User:
            return self.user
        return None

    def query(self, model):
        if model is AuthSession:
            return _FakeQuery(self.auth_session)
        return _FakeQuery(None)

    def commit(self):
        self.commits += 1

    def add(self, obj):
        self.added.append(obj)

def _terminal_request(token: str, session_id):
    return Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "http",
            "path": "/api/v1/internal/terminal-auth",
            "raw_path": b"/api/v1/internal/terminal-auth",
            "query_string": b"",
            "headers": [
                (b"cookie", f"{sessions_router.settings.terminal_cookie_name}={token}".encode()),
                (b"x-original-uri", f"/terminal/{session_id}/".encode()),
            ],
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 1),
            "http_version": "1.1",
            "root_path": "",
        }
    )


def _session_and_user(epoch):
    now = datetime.now(timezone.utc)
    session_id = uuid.uuid4()
    user_id = uuid.uuid4()
    session = SimpleNamespace(
        id=session_id,
        user_id=user_id,
        status="ready",
        mode="terminal",
        generation=1,
        node_id="A",
        updated_at=now,
    )
    user = SimpleNamespace(id=user_id, is_active=True, session_epoch=epoch, updated_at=now)
    return session, user


def test_terminal_cookie_is_rejected_after_session_epoch_changes():
    session, user = _session_and_user(epoch=2)
    auth_session = SimpleNamespace(
        jti="terminal-jti",
        user_id=user.id,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    token = security.create_terminal_cookie(
        str(session.id),
        str(user.id),
        session.generation,
        session_epoch=1,
        auth_jti="terminal-jti",
    )
    response = sessions_router.terminal_auth(
        _terminal_request(token, session.id), _FakeDB(session, user, auth_session=auth_session)
    )
    assert response.status_code == 401


def test_terminal_cookie_is_accepted_with_current_epoch():
    session, user = _session_and_user(epoch=2)
    auth_session = SimpleNamespace(
        jti="terminal-jti",
        user_id=user.id,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    token = security.create_terminal_cookie(
        str(session.id),
        str(user.id),
        session.generation,
        session_epoch=2,
        auth_jti="terminal-jti",
    )
    response = sessions_router.terminal_auth(
        _terminal_request(token, session.id), _FakeDB(session, user, auth_session=auth_session)
    )
    assert response.status_code == 204
    # A 204 must not carry a body; JSONResponse(content=None) used to emit "null"
    # and trigger an ASGI Content-Length error in the real server.
    assert response.body == b""
    assert response.headers["x-agent-upstream"] == sessions_router.settings.agent_upstream_a
    assert response.headers["x-auth-session-jti"] == "terminal-jti"


class _SessionQuery:
    def __init__(self, db, model):
        self.db = db
        self.model = model

    def filter(self, *args, **kwargs):
        return self

    def with_for_update(self):
        return self

    def populate_existing(self):
        return self

    def first(self):
        return self.db.rows.get(self.model)

    def update(self, values, synchronize_session=False):
        self.db.updates.append((self.model, values))
        return 1


class _LogoutDB(_FakeDB):
    def __init__(self, user=None, auth_session=None, refresh_token=None):
        super().__init__(user=user, auth_session=auth_session)
        self.rows = {AuthSession: auth_session, RefreshToken: refresh_token}
        self.queries = []
        self.updates = []

    def query(self, model):
        self.queries.append(model)
        return _SessionQuery(self, model)


def _logout_request(path: str, token: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [
                (b"origin", b"http://testserver"),
                (b"authorization", f"Bearer {token}".encode()),
            ],
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 1),
            "http_version": "1.1",
            "root_path": "",
        }
    )


def test_logout_with_bearer_only_revokes_current_refresh_chain(monkeypatch):
    revoked_refresh = []
    revoked_sessions = []
    revoked_chains = []
    monkeypatch.setattr(
        auth_router, "revoke_all_refresh_tokens", lambda db, user_id: revoked_refresh.append(user_id)
    )
    monkeypatch.setattr(
        auth_router, "revoke_all_auth_sessions", lambda db, user_id: revoked_sessions.append(user_id)
    )
    monkeypatch.setattr(
        auth_router,
        "revoke_auth_sessions_for_refresh",
        lambda db, refresh_id: revoked_chains.append(refresh_id),
    )
    user = SimpleNamespace(
        id=uuid.uuid4(),
        is_active=True,
        session_epoch=3,
        updated_at=datetime.now(timezone.utc),
    )
    refresh_id = uuid.uuid4()
    refresh_token = SimpleNamespace(
        id=refresh_id,
        user_id=user.id,
        revoked_at=None,
        replaced_by_id=None,
        expires_at=datetime.now(timezone.utc),
    )
    auth_session = SimpleNamespace(
        id=uuid.uuid4(),
        jti="current-jti",
        user_id=user.id,
        refresh_token_id=refresh_id,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc),
    )
    token = security.create_access_token(str(user.id), ["student"], jti="current-jti")
    db = _LogoutDB(user=user, auth_session=auth_session, refresh_token=refresh_token)
    response = auth_router.logout(_logout_request("/api/v1/auth/logout", token), Response(), db)
    assert response == {"ok": True}
    # Current-session logout must not touch other tabs/devices or the epoch.
    assert user.session_epoch == 3
    assert db.commits == 1
    assert revoked_refresh == []
    assert revoked_sessions == []
    assert revoked_chains == [refresh_id]
    assert refresh_token.revoked_at is not None
    assert AuthSession in db.queries
    assert RefreshToken in db.queries
    assert db.updates == []
    assert len(db.added) == 1


def test_logout_all_with_bearer_revokes_account_sessions_and_bumps_epoch(monkeypatch):
    revoked_refresh = []
    revoked_sessions = []
    terminated = []
    monkeypatch.setattr(
        auth_router, "revoke_all_refresh_tokens", lambda db, user_id: revoked_refresh.append(user_id)
    )
    monkeypatch.setattr(
        auth_router, "revoke_all_auth_sessions", lambda db, user_id: revoked_sessions.append(user_id)
    )
    monkeypatch.setattr(
        auth_router, "terminate_user_sessions", lambda db, user_id: terminated.append(user_id) or 0
    )
    user = SimpleNamespace(
        id=uuid.uuid4(),
        is_active=True,
        session_epoch=3,
        updated_at=datetime.now(timezone.utc),
    )
    token = security.create_access_token(str(user.id), ["student"], jti="current-jti")
    auth_session = SimpleNamespace(
        jti="current-jti",
        user_id=user.id,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc),
    )
    db = _FakeDB(user=user, auth_session=auth_session)
    response = auth_router.logout_all(_logout_request("/api/v1/auth/logout-all", token), Response(), db)
    assert response == {"ok": True}
    assert user.session_epoch == 4
    assert db.commits == 1
    assert revoked_refresh == [user.id]
    assert revoked_sessions == [user.id]
    assert terminated == [user.id]


def test_terminal_ticket_is_bound_to_user_epoch():
    user = SimpleNamespace(id=uuid.uuid4(), session_epoch=7)
    session = SimpleNamespace(
        user_id=user.id,
        terminal_ticket_hash=None,
        terminal_ticket_expires_at=None,
        terminal_ticket_consumed_at=None,
        updated_at=None,
    )
    db = _FakeDB(user=user)
    ticket = sessions_service.issue_terminal_ticket(db, session, "auth-jti-1")
    assert ticket.startswith("7.auth-jti-1.")
    assert session.terminal_ticket_hash == security.hash_token(ticket)


def test_enter_terminal_rejects_ticket_from_previous_epoch():
    user = SimpleNamespace(id=uuid.uuid4(), session_epoch=1, is_active=True)
    old_ticket = "0.old-jti.ticket"
    session = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=user.id,
        terminal_ticket_hash=security.hash_token(old_ticket),
        terminal_ticket_expires_at=None,
        terminal_ticket_consumed_at=None,
        status="ready",
        mode="terminal",
        generation=1,
        updated_at=None,
    )
    db = _FakeDB(session=session, user=user)
    with pytest.raises(HTTPException) as exc:
        sessions_router.enter_terminal(session.id, old_ticket, db)
    assert exc.value.status_code == 401
