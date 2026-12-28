"""End-to-end authentication flows against a real SQLAlchemy database.

The rest of the auth tests use hand-written fake DB objects.  These tests run
the actual FastAPI routes and SQLAlchemy models against an in-memory SQLite
database, so login/refresh/logout/password-change flows exercise real queries
and transactions without needing PostgreSQL.
"""
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))


@compiles(JSONB, "sqlite")
def _compile_jsonb(element, compiler, **kw):
    return "JSON"


@compiles(PGUUID, "sqlite")
def _compile_uuid(element, compiler, **kw):
    return "CHAR(36)"


from app import models  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import Base  # noqa: E402
from app.main import app  # noqa: E402
from app.security import (  # noqa: E402
    DUMMY_PASSWORD_HASH,
    create_terminal_cookie,
    decode_jwt,
    get_db,
    hash_password,
    hash_token,
)
import app.modules.auth.router as auth_router  # noqa: E402
import app.modules.sessions.service as sessions_service  # noqa: E402

ORIGIN = "http://testserver"
PASSWORD = "password123"
SETTINGS = get_settings()

TABLES = [
    models.Role.__table__,
    models.User.__table__,
    models.UserRole.__table__,
    models.RefreshToken.__table__,
    models.AuthSession.__table__,
    models.Course.__table__,
    models.Enrollment.__table__,
    models.AuditLog.__table__,
    models.LabSession.__table__,
    models.SandboxInstance.__table__,
    models.IdempotencyRecord.__table__,
]


@pytest.fixture()
def auth_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine, tables=TABLES)
    session_factory = sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False, future=True
    )

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    try:
        yield SimpleNamespace(engine=engine, Session=session_factory, client=client)
    finally:
        app.dependency_overrides.pop(get_db, None)
        client.close()
        engine.dispose()


def ensure_roles(env, codes):
    with env.Session() as db:
        for code in codes:
            if db.query(models.Role).filter(models.Role.code == code).first() is None:
                db.add(models.Role(code=code, name=code))
        db.commit()


def make_user(
    env,
    username,
    roles=("student",),
    *,
    password=PASSWORD,
    must_change=False,
    active=True,
):
    with env.Session() as db:
        role_rows = []
        for code in roles:
            role = db.query(models.Role).filter(models.Role.code == code).first()
            if role is None:
                role = models.Role(code=code, name=code)
                db.add(role)
                db.flush()
            role_rows.append(role)
        user = models.User(
            username=username,
            display_name=username,
            password_hash=hash_password(password),
            must_change_password=must_change,
            is_active=active,
        )
        db.add(user)
        db.flush()
        for role in role_rows:
            db.add(models.UserRole(user_id=user.id, role_id=role.id))
        db.commit()
        return user.id


def login(env, username, password=PASSWORD):
    return env.client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
        headers={"Origin": ORIGIN},
    )


def refresh(env):
    return env.client.post("/api/v1/auth/refresh", headers={"Origin": ORIGIN})


def get_me(env, token):
    return env.client.get(
        "/api/v1/me",
        headers={"Authorization": f"Bearer {token}"},
    )


def refresh_cookie(env):
    return env.client.cookies.get(SETTINGS.refresh_cookie_name)


def set_refresh_cookie(env, value):
    env.client.cookies.clear()
    env.client.cookies.set(
        SETTINGS.refresh_cookie_name,
        value,
        domain="testserver.local",
        path="/api/v1/auth",
    )


def age_refresh_token(env, raw, seconds):
    with env.Session() as db:
        row = (
            db.query(models.RefreshToken)
            .filter(models.RefreshToken.token_hash == hash_token(raw))
            .one()
        )
        row.revoked_at = datetime.now(timezone.utc) - timedelta(seconds=seconds)
        db.commit()


def test_login_refresh_rotation_grace_and_reuse(auth_env):
    user_id = make_user(auth_env, "student1")
    first = login(auth_env, "student1")
    assert first.status_code == 200
    assert first.json()["tokenType"] == "bearer"
    assert first.json()["user"]["roles"] == ["student"]
    access0 = first.json()["accessToken"]
    refresh0 = refresh_cookie(auth_env)
    assert refresh0
    assert get_me(auth_env, access0).status_code == 200

    rotated = refresh(auth_env)
    assert rotated.status_code == 200
    access1 = rotated.json()["accessToken"]
    refresh1 = refresh_cookie(auth_env)
    assert refresh1 and refresh1 != refresh0
    assert get_me(auth_env, access0).status_code == 401
    assert get_me(auth_env, access1).status_code == 200

    # A parallel/duplicated refresh arriving just after rotation must resolve
    # to the same successor instead of revoking the fresh session.  Repeated
    # grace replays reuse the existing access session (no new AuthSession rows).
    with auth_env.Session() as db:
        session_count = (
            db.query(models.AuthSession)
            .filter(models.AuthSession.user_id == user_id)
            .count()
        )
    access2 = access1
    for _ in range(3):
        set_refresh_cookie(auth_env, refresh0)
        concurrent = refresh(auth_env)
        assert concurrent.status_code == 200
        assert refresh_cookie(auth_env) == refresh1
        access2 = concurrent.json()["accessToken"]
        assert decode_jwt(access2)["jti"] == decode_jwt(access1)["jti"]
        assert get_me(auth_env, access1).status_code == 200
        assert get_me(auth_env, access2).status_code == 200
    with auth_env.Session() as db:
        assert (
            db.query(models.AuthSession)
            .filter(models.AuthSession.user_id == user_id)
            .count()
            == session_count
        )

    # Outside the grace window the same token is genuine reuse: everything is
    # revoked, including the successor and access sessions minted just now.
    age_refresh_token(auth_env, refresh0, SETTINGS.refresh_reuse_grace_seconds + 5)
    set_refresh_cookie(auth_env, refresh0)
    reused = refresh(auth_env)
    assert reused.status_code == 401
    assert reused.json()["detail"] == "refresh token reused"
    assert get_me(auth_env, access1).status_code == 401
    assert get_me(auth_env, access2).status_code == 401

    set_refresh_cookie(auth_env, refresh1)
    revoked_successor = refresh(auth_env)
    assert revoked_successor.status_code == 401
    with auth_env.Session() as db:
        actions = {row.action for row in db.query(models.AuditLog).all()}
        assert {
            "auth.login",
            "auth.refresh_concurrent",
            "auth.refresh_reused",
        }.issubset(actions)


def test_grace_window_does_not_follow_a_chain_beyond_the_direct_successor(auth_env):
    make_user(auth_env, "student1")
    login(auth_env, "student1")
    refresh0 = refresh_cookie(auth_env)
    first_rotation = refresh(auth_env)
    assert first_rotation.status_code == 200
    second_rotation = refresh(auth_env)
    assert second_rotation.status_code == 200
    current_access = second_rotation.json()["accessToken"]
    assert get_me(auth_env, current_access).status_code == 200

    # R0 is still inside its 15-second window, but its direct successor R1 has
    # itself been rotated to R2.  That is no longer an idempotent concurrent
    # refresh; it must be handled as replay.
    set_refresh_cookie(auth_env, refresh0)
    reused = refresh(auth_env)
    assert reused.status_code == 401
    assert reused.json()["detail"] == "refresh token reused"
    assert get_me(auth_env, current_access).status_code == 401


def test_refresh_cookie_attributes(auth_env):
    make_user(auth_env, "student1")
    response = login(auth_env, "student1")
    assert response.status_code == 200
    cookie_header = response.headers.get("set-cookie", "")
    assert f"{SETTINGS.refresh_cookie_name}=" in cookie_header
    assert "Path=/api/v1/auth" in cookie_header
    if SETTINGS.cookie_secure:
        assert "Secure" in cookie_header
    assert "httponly" in cookie_header.lower()
    assert "samesite=lax" in cookie_header.lower()


def test_logout_with_valid_bearer_revokes_and_revoked_bearer_is_ignored(auth_env):
    make_user(auth_env, "student1")
    first = login(auth_env, "student1")
    old_access = first.json()["accessToken"]

    # No refresh cookie: logout must rely on the access session and validate it.
    auth_env.client.cookies.clear()
    response = auth_env.client.post(
        "/api/v1/auth/logout",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {old_access}"},
    )
    assert response.status_code == 200
    assert get_me(auth_env, old_access).status_code == 401

    second = login(auth_env, "student1")
    current_access = second.json()["accessToken"]
    auth_env.client.cookies.clear()
    # The already revoked token must not be able to trigger account-wide logout.
    attacker = auth_env.client.post(
        "/api/v1/auth/logout",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {old_access}"},
    )
    assert attacker.status_code == 200
    assert get_me(auth_env, current_access).status_code == 200


def test_bearer_only_logout_revokes_current_refresh_chain(auth_env):
    user_id = make_user(auth_env, "student1")
    first = login(auth_env, "student1")
    access_a = first.json()["accessToken"]
    refresh_a = refresh_cookie(auth_env)
    second = login(auth_env, "student1")
    access_b = second.json()["accessToken"]
    refresh_b = refresh_cookie(auth_env)
    assert refresh_a and refresh_b and refresh_a != refresh_b

    auth_env.client.cookies.clear()
    response = auth_env.client.post(
        "/api/v1/auth/logout",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {access_a}"},
    )
    assert response.status_code == 200
    assert get_me(auth_env, access_a).status_code == 401
    assert get_me(auth_env, access_b).status_code == 200
    with auth_env.Session() as db:
        token_a = (
            db.query(models.RefreshToken)
            .filter(models.RefreshToken.token_hash == hash_token(refresh_a))
            .one()
        )
        token_b = (
            db.query(models.RefreshToken)
            .filter(models.RefreshToken.token_hash == hash_token(refresh_b))
            .one()
        )
        assert token_a.revoked_at is not None
        assert token_b.revoked_at is None

    set_refresh_cookie(auth_env, refresh_b)
    still_valid = refresh(auth_env)
    assert still_valid.status_code == 200


def test_logout_rejects_cookie_and_bearer_from_different_users(auth_env):
    make_user(auth_env, "alice")
    make_user(auth_env, "bob")
    alice_login = login(auth_env, "alice")
    alice_access = alice_login.json()["accessToken"]
    alice_refresh = refresh_cookie(auth_env)
    bob_login = login(auth_env, "bob")
    bob_access = bob_login.json()["accessToken"]

    set_refresh_cookie(auth_env, alice_refresh)
    current_logout = auth_env.client.post(
        "/api/v1/auth/logout",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {bob_access}"},
    )
    assert current_logout.status_code == 401
    assert current_logout.json()["detail"] == "credential mismatch"
    assert get_me(auth_env, alice_access).status_code == 200
    assert get_me(auth_env, bob_access).status_code == 200

    logout_all = auth_env.client.post(
        "/api/v1/auth/logout-all",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {bob_access}"},
    )
    assert logout_all.status_code == 401
    assert logout_all.json()["detail"] == "credential mismatch"
    assert get_me(auth_env, alice_access).status_code == 200
    assert get_me(auth_env, bob_access).status_code == 200


def test_logout_with_rotated_refresh_cookie_revokes_successor_chain(auth_env):
    make_user(auth_env, "student1")
    login(auth_env, "student1")
    old_refresh = refresh_cookie(auth_env)
    rotated = refresh(auth_env)
    assert rotated.status_code == 200
    current_access = rotated.json()["accessToken"]
    current_refresh = refresh_cookie(auth_env)

    # A second device/login is a separate refresh chain and must stay active.
    second_login = login(auth_env, "student1")
    assert second_login.status_code == 200
    other_access = second_login.json()["accessToken"]
    other_refresh = refresh_cookie(auth_env)
    assert other_refresh not in {old_refresh, current_refresh}

    # Logout carrying the rotated predecessor must revoke the current successor
    # of that chain (the race where refresh commits while logout is waiting).
    set_refresh_cookie(auth_env, old_refresh)
    response = auth_env.client.post("/api/v1/auth/logout", headers={"Origin": ORIGIN})
    assert response.status_code == 200
    assert get_me(auth_env, current_access).status_code == 401
    assert get_me(auth_env, other_access).status_code == 200

    with auth_env.Session() as db:
        def row(raw):
            return (
                db.query(models.RefreshToken)
                .filter(models.RefreshToken.token_hash == hash_token(raw))
                .one()
            )

        assert row(old_refresh).revoked_at is not None
        assert row(current_refresh).revoked_at is not None
        assert row(other_refresh).revoked_at is None

    # The other device's chain remains independently refreshable.
    set_refresh_cookie(auth_env, other_refresh)
    still_valid = refresh(auth_env)
    assert still_valid.status_code == 200


def test_logout_all_with_revoked_chain_cookie_has_no_side_effect(auth_env):
    user_id = make_user(auth_env, "student1")
    login(auth_env, "student1")
    old_refresh = refresh_cookie(auth_env)
    rotated = refresh(auth_env)
    assert rotated.status_code == 200
    rotated_refresh = refresh_cookie(auth_env)

    # A second device's chain must survive a logout-all attempt made with a
    # credential whose own chain was already revoked (not a rotation successor
    # in an active race).
    second_login = login(auth_env, "student1")
    assert second_login.status_code == 200
    other_access = second_login.json()["accessToken"]
    other_refresh = refresh_cookie(auth_env)

    set_refresh_cookie(auth_env, rotated_refresh)
    logged_out = auth_env.client.post("/api/v1/auth/logout", headers={"Origin": ORIGIN})
    assert logged_out.status_code == 200
    assert get_me(auth_env, other_access).status_code == 200

    # Both old_refresh and rotated_refresh now belong to a revoked chain.
    set_refresh_cookie(auth_env, old_refresh)
    logout_all = auth_env.client.post("/api/v1/auth/logout-all", headers={"Origin": ORIGIN})
    assert logout_all.status_code == 200
    assert get_me(auth_env, other_access).status_code == 200
    with auth_env.Session() as db:
        assert db.get(models.User, user_id).session_epoch == 0
        other_row = (
            db.query(models.RefreshToken)
            .filter(models.RefreshToken.token_hash == hash_token(other_refresh))
            .one()
        )
        assert other_row.revoked_at is None

    set_refresh_cookie(auth_env, other_refresh)
    assert refresh(auth_env).status_code == 200


def test_logout_is_current_session_and_logout_all_is_account_wide(auth_env, monkeypatch):
    user_id = make_user(auth_env, "student1")
    first = login(auth_env, "student1")
    access_a = first.json()["accessToken"]
    refresh_a = refresh_cookie(auth_env)
    second = login(auth_env, "student1")
    access_b = second.json()["accessToken"]
    refresh_b = refresh_cookie(auth_env)
    assert refresh_a and refresh_b and refresh_a != refresh_b

    session_id = uuid.uuid4()
    with auth_env.Session() as db:
        db.add(
            models.LabSession(
                id=session_id,
                user_id=user_id,
                course_id=uuid.uuid4(),
                assignment_id=uuid.uuid4(),
                assignment_question_id=uuid.uuid4(),
                assignment_question_version_id=uuid.uuid4(),
                question_version_id=uuid.uuid4(),
                workspace_id=uuid.uuid4(),
                generation=1,
                params_seed="seed",
                mode="terminal",
                gdb_enabled=False,
                status="ready",
                node_id="A",
            )
        )
        db.add(
            models.SandboxInstance(
                session_id=session_id,
                generation=1,
                node_id="A",
                container_id="container-1",
                status="running",
            )
        )
        db.commit()

    stopped = []
    disconnected = []
    monkeypatch.setattr(
        sessions_service,
        "stop_sandbox",
        lambda sandbox_id, node_id="A": stopped.append((sandbox_id, node_id)),
    )
    monkeypatch.setattr(
        sessions_service,
        "disconnect_sandbox",
        lambda sandbox_id, node_id="A", auth_jti=None: disconnected.append(
            (sandbox_id, node_id, auth_jti)
        )
        or {"closed": 1},
    )
    jti_a = decode_jwt(access_a)["jti"]
    jti_b = decode_jwt(access_b)["jti"]

    # Frontend logout sends both the cookie and Bearer token.  Only that
    # browser AuthSession is revoked and only its proxied sockets are closed;
    # the second login, the shared container and the terminal epoch stay alive.
    set_refresh_cookie(auth_env, refresh_a)
    current_logout = auth_env.client.post(
        "/api/v1/auth/logout",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {access_a}"},
    )
    assert current_logout.status_code == 200
    assert get_me(auth_env, access_a).status_code == 401
    assert get_me(auth_env, access_b).status_code == 200
    assert stopped == []
    assert (str(session_id), "A", jti_a) in disconnected
    assert all(call[2] != jti_b for call in disconnected)
    with auth_env.Session() as db:
        assert db.get(models.User, user_id).session_epoch == 0
        assert db.get(models.LabSession, session_id).status == "ready"

    disconnected.clear()
    # Logout-all revokes every refresh/access session, stops containers and
    # bumps the terminal epoch, even though the other session is the caller.
    set_refresh_cookie(auth_env, refresh_b)
    logout_all = auth_env.client.post(
        "/api/v1/auth/logout-all",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {access_b}"},
    )
    assert logout_all.status_code == 200
    assert get_me(auth_env, access_b).status_code == 401
    assert stopped == [(str(session_id), "A")]
    assert disconnected == [(str(session_id), "A", None)]
    with auth_env.Session() as db:
        assert db.get(models.User, user_id).session_epoch == 1
        assert (
            db.query(models.RefreshToken)
            .filter(models.RefreshToken.user_id == user_id)
            .filter(models.RefreshToken.revoked_at.is_(None))
            .count()
            == 0
        )
        assert (
            db.query(models.AuthSession)
            .filter(models.AuthSession.user_id == user_id)
            .filter(models.AuthSession.revoked_at.is_(None))
            .count()
            == 0
        )
        assert db.get(models.LabSession, session_id).status == "terminated"
        instance = (
            db.query(models.SandboxInstance)
            .filter(models.SandboxInstance.session_id == session_id)
            .one()
        )
        assert instance.status == "stopped"
        actions = {row.action for row in db.query(models.AuditLog).all()}
        assert {"auth.logout", "auth.logout_all"}.issubset(actions)


def test_terminal_authorization_is_bound_to_current_auth_session(auth_env, monkeypatch):
    user_id = make_user(auth_env, "student1")
    access_a = login(auth_env, "student1").json()["accessToken"]
    access_b = login(auth_env, "student1").json()["accessToken"]
    jti_a = decode_jwt(access_a)["jti"]
    jti_b = decode_jwt(access_b)["jti"]
    assert jti_a != jti_b
    session_id = uuid.uuid4()
    with auth_env.Session() as db:
        db.add(
            models.LabSession(
                id=session_id,
                user_id=user_id,
                course_id=uuid.uuid4(),
                assignment_id=uuid.uuid4(),
                assignment_question_id=uuid.uuid4(),
                assignment_question_version_id=uuid.uuid4(),
                question_version_id=uuid.uuid4(),
                workspace_id=uuid.uuid4(),
                generation=1,
                params_seed="seed",
                mode="terminal",
                gdb_enabled=False,
                status="ready",
                node_id="A",
            )
        )
        db.commit()
    cookie_a = create_terminal_cookie(
        str(session_id), str(user_id), 1, 0, auth_jti=jti_a
    )
    cookie_b = create_terminal_cookie(
        str(session_id), str(user_id), 1, 0, auth_jti=jti_b
    )

    def terminal_auth(cookie):
        return auth_env.client.get(
            "/api/v1/internal/terminal-auth",
            headers={
                "Cookie": f"{SETTINGS.terminal_cookie_name}={cookie}",
                "X-Original-URI": f"/terminal/{session_id}/",
            },
        )

    assert terminal_auth(cookie_a).status_code == 204
    assert terminal_auth(cookie_b).status_code == 204

    with auth_env.Session() as db:
        lab = db.get(models.LabSession, session_id)
        ticket_a = sessions_service.issue_terminal_ticket(db, lab, jti_a)
        db.commit()

    disconnected = []
    monkeypatch.setattr(
        sessions_service,
        "disconnect_sandbox",
        lambda sandbox_id, node_id="A", auth_jti=None: disconnected.append(
            (sandbox_id, node_id, auth_jti)
        )
        or {"closed": 1},
    )
    auth_env.client.cookies.clear()
    logout_a = auth_env.client.post(
        "/api/v1/auth/logout",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {access_a}"},
    )
    assert logout_a.status_code == 200
    # The same lab container stays ready, but AuthSession A's terminal cookie
    # and ticket no longer work.  AuthSession B (another device) still does.
    assert terminal_auth(cookie_a).status_code == 401
    assert terminal_auth(cookie_b).status_code == 204
    assert get_me(auth_env, access_b).status_code == 200
    assert (str(session_id), "A", jti_a) in disconnected
    enter = auth_env.client.get(
        f"/api/v1/terminal/enter?sessionId={session_id}&ticket={ticket_a}",
        follow_redirects=False,
    )
    assert enter.status_code == 401


def test_initial_password_is_advisory_and_self_change_password_flow(auth_env):
    make_user(auth_env, "student1", must_change=True)
    first = login(auth_env, "student1")
    assert first.status_code == 200
    assert first.json()["user"]["mustChangePassword"] is True
    access0 = first.json()["accessToken"]
    refresh0 = refresh_cookie(auth_env)

    # Initial-password accounts are reminded in the UI but never blocked.
    allowed = auth_env.client.get(
        "/api/v1/courses", headers={"Authorization": f"Bearer {access0}"}
    )
    assert allowed.status_code == 200
    assert get_me(auth_env, access0).status_code == 200

    wrong_old = auth_env.client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {access0}"},
        json={"oldPassword": "wrong-password", "newPassword": "NewPassword456"},
    )
    assert wrong_old.status_code == 400

    too_short = auth_env.client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {access0}"},
        json={"oldPassword": PASSWORD, "newPassword": "short"},
    )
    assert too_short.status_code == 400

    unchanged = auth_env.client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {access0}"},
        json={"oldPassword": PASSWORD, "newPassword": PASSWORD},
    )
    assert unchanged.status_code == 400

    blank = auth_env.client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {access0}"},
        json={"oldPassword": PASSWORD, "newPassword": " " * 8},
    )
    assert blank.status_code == 400

    changed = auth_env.client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {access0}"},
        json={"oldPassword": PASSWORD, "newPassword": "NewPassword456"},
    )
    assert changed.status_code == 200
    assert changed.json()["reloginRequired"] is True
    assert get_me(auth_env, access0).status_code == 401

    set_refresh_cookie(auth_env, refresh0)
    assert refresh(auth_env).status_code == 401
    assert login(auth_env, "student1", PASSWORD).status_code == 401
    relogin = login(auth_env, "student1", "NewPassword456")
    assert relogin.status_code == 200
    assert relogin.json()["user"]["mustChangePassword"] is False
    assert get_me(auth_env, relogin.json()["accessToken"]).status_code == 200


def test_admin_password_reset_flow_and_sensitive_responses_are_not_cached(auth_env):
    make_user(auth_env, "admin1", roles=("admin",))
    target_id = make_user(auth_env, "student1")
    target_login = login(auth_env, "student1")
    target_access = target_login.json()["accessToken"]
    target_refresh = refresh_cookie(auth_env)

    admin_login = login(auth_env, "admin1")
    admin_access = admin_login.json()["accessToken"]
    headers = {
        "Origin": ORIGIN,
        "Authorization": f"Bearer {admin_access}",
        "Idempotency-Key": "reset-password-key",
    }
    first = auth_env.client.post(
        f"/api/v1/users/{target_id}/reset-password", headers=headers
    )
    assert first.status_code == 200
    first_password = first.json()["temporaryPassword"]
    assert first.json()["mustChangePassword"] is True
    assert len(first_password) >= 12

    # Same key must re-execute (no cached response), producing a new password.
    second = auth_env.client.post(
        f"/api/v1/users/{target_id}/reset-password", headers=headers
    )
    assert second.status_code == 200
    assert second.json()["temporaryPassword"] != first_password

    with auth_env.Session() as db:
        assert db.query(models.IdempotencyRecord).count() == 0
        assert (
            db.query(models.AuditLog)
            .filter(models.AuditLog.action == "user.password_reset")
            .count()
            == 2
        )

    assert get_me(auth_env, target_access).status_code == 401
    set_refresh_cookie(auth_env, target_refresh)
    assert refresh(auth_env).status_code == 401
    assert login(auth_env, "student1", PASSWORD).status_code == 401
    temporary_login = login(auth_env, "student1", second.json()["temporaryPassword"])
    assert temporary_login.status_code == 200
    assert temporary_login.json()["user"]["mustChangePassword"] is True


def test_admin_created_users_and_roster_imports_are_not_idempotency_cached(auth_env):
    ensure_roles(auth_env, ["admin", "student"])
    make_user(auth_env, "admin1", roles=("admin",))
    admin_login = login(auth_env, "admin1")
    admin_access = admin_login.json()["accessToken"]
    auth_headers = {
        "Origin": ORIGIN,
        "Authorization": f"Bearer {admin_access}",
    }

    create_headers = {
        **auth_headers,
        "Idempotency-Key": "create-user-key",
    }
    created = auth_env.client.post(
        "/api/v1/admin/users",
        headers=create_headers,
        json={"username": "newstudent", "displayName": "New Student", "roles": ["student"]},
    )
    assert created.status_code == 201
    assert created.json()["temporaryPassword"]
    duplicate = auth_env.client.post(
        "/api/v1/admin/users",
        headers=create_headers,
        json={"username": "newstudent", "displayName": "New Student", "roles": ["student"]},
    )
    assert duplicate.status_code == 409

    course = auth_env.client.post(
        "/api/v1/courses",
        headers=auth_headers,
        json={"code": "OS-TEST", "title": "Auth Test", "term": "2026-2027-1"},
    )
    assert course.status_code == 200
    course_id = course.json()["id"]
    roster_headers = {
        **auth_headers,
        "Idempotency-Key": "roster-import-key",
    }
    first_import = auth_env.client.post(
        f"/api/v1/courses/{course_id}/roster/import",
        headers=roster_headers,
        files={"file": ("roster.csv", b"student_no,name\nS001,Alice\n", "text/csv")},
    )
    assert first_import.status_code == 200
    assert len(first_import.json()["created"]) == 1
    second_import = auth_env.client.post(
        f"/api/v1/courses/{course_id}/roster/import",
        headers=roster_headers,
        files={"file": ("roster.csv", b"student_no,name\nS001,Alice\n", "text/csv")},
    )
    assert second_import.status_code == 200
    assert second_import.json()["created"] == []
    assert second_import.json()["existing"] == 1

    with auth_env.Session() as db:
        assert db.query(models.IdempotencyRecord).count() == 0


def test_refresh_reuse_terminates_sandbox_sessions(auth_env, monkeypatch):
    user_id = make_user(auth_env, "student1")
    login(auth_env, "student1")
    first_refresh = refresh_cookie(auth_env)
    rotated = refresh(auth_env)
    assert rotated.status_code == 200

    session_id = uuid.uuid4()
    with auth_env.Session() as db:
        db.add(
            models.LabSession(
                id=session_id,
                user_id=user_id,
                course_id=uuid.uuid4(),
                assignment_id=uuid.uuid4(),
                assignment_question_id=uuid.uuid4(),
                assignment_question_version_id=uuid.uuid4(),
                question_version_id=uuid.uuid4(),
                workspace_id=uuid.uuid4(),
                generation=1,
                params_seed="seed",
                mode="terminal",
                gdb_enabled=False,
                status="ready",
                node_id="A",
            )
        )
        db.add(
            models.SandboxInstance(
                session_id=session_id,
                generation=1,
                node_id="A",
                container_id="container-1",
                status="running",
            )
        )
        db.commit()

    stopped = []
    disconnected = []
    monkeypatch.setattr(
        sessions_service,
        "stop_sandbox",
        lambda sandbox_id, node_id="A": stopped.append((sandbox_id, node_id)),
    )
    monkeypatch.setattr(
        sessions_service,
        "disconnect_sandbox",
        lambda sandbox_id, node_id="A", auth_jti=None: disconnected.append(
            (sandbox_id, node_id, auth_jti)
        )
        or {"closed": 0},
    )
    age_refresh_token(auth_env, first_refresh, SETTINGS.refresh_reuse_grace_seconds + 5)
    set_refresh_cookie(auth_env, first_refresh)
    reused = refresh(auth_env)
    assert reused.status_code == 401

    assert stopped == [(str(session_id), "A")]
    assert disconnected == [(str(session_id), "A", None)]
    with auth_env.Session() as db:
        assert db.get(models.LabSession, session_id).status == "terminated"
        instance = (
            db.query(models.SandboxInstance)
            .filter(models.SandboxInstance.session_id == session_id)
            .one()
        )
        assert instance.status == "stopped"


def test_unknown_username_uses_dummy_argon2_verification(auth_env, monkeypatch):
    calls = []

    def fake_verify(password, password_hash):
        calls.append(password_hash)
        return False

    monkeypatch.setattr(auth_router, "verify_password", fake_verify)
    response = login(auth_env, "does-not-exist")
    assert response.status_code == 401
    assert calls == [DUMMY_PASSWORD_HASH]


def test_termination_failure_does_not_claim_sandbox_stopped(auth_env, monkeypatch):
    user_id = make_user(auth_env, "student1")
    login_response = login(auth_env, "student1")
    access = login_response.json()["accessToken"]
    session_id = uuid.uuid4()
    with auth_env.Session() as db:
        db.add(
            models.LabSession(
                id=session_id,
                user_id=user_id,
                course_id=uuid.uuid4(),
                assignment_id=uuid.uuid4(),
                assignment_question_id=uuid.uuid4(),
                assignment_question_version_id=uuid.uuid4(),
                question_version_id=uuid.uuid4(),
                workspace_id=uuid.uuid4(),
                generation=1,
                params_seed="seed",
                mode="terminal",
                gdb_enabled=False,
                status="ready",
                node_id="A",
            )
        )
        db.add(
            models.SandboxInstance(
                session_id=session_id,
                generation=1,
                node_id="A",
                container_id="container-1",
                status="running",
            )
        )
        db.commit()

    disconnected = []

    def fail_stop(sandbox_id, node_id="A"):
        raise RuntimeError("docker unavailable")

    monkeypatch.setattr(sessions_service, "stop_sandbox", fail_stop)
    monkeypatch.setattr(
        sessions_service,
        "disconnect_sandbox",
        lambda sandbox_id, node_id="A", auth_jti=None: disconnected.append(
            (sandbox_id, node_id, auth_jti)
        )
        or {"closed": 1},
    )
    response = auth_env.client.post(
        "/api/v1/auth/logout-all",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {access}"},
    )
    assert response.status_code == 200
    # Sockets are still closed explicitly; the DB does not lie about the
    # container being terminated, so the worker reaper can retry it later.
    assert disconnected == [(str(session_id), "A", None)]
    with auth_env.Session() as db:
        assert db.get(models.LabSession, session_id).status == "ready"
        instance = (
            db.query(models.SandboxInstance)
            .filter(models.SandboxInstance.session_id == session_id)
            .one()
        )
        assert instance.status == "running"
        assert db.get(models.User, user_id).session_epoch == 1


def test_login_lockout_clears_after_admin_reset(auth_env):
    make_user(auth_env, "admin1", roles=("admin",))
    target_id = make_user(auth_env, "student1")

    for _ in range(SETTINGS.login_max_failures):
        failed = login(auth_env, "student1", "wrong-password")
        assert failed.status_code == 401
    locked = login(auth_env, "student1")
    assert locked.status_code == 429
    assert int(locked.headers["retry-after"]) >= 1

    admin_login = login(auth_env, "admin1")
    assert admin_login.status_code == 200
    reset = auth_env.client.post(
        f"/api/v1/users/{target_id}/reset-password",
        headers={
            "Origin": ORIGIN,
            "Authorization": f"Bearer {admin_login.json()['accessToken']}",
        },
    )
    assert reset.status_code == 200
    unlocked = login(auth_env, "student1", reset.json()["temporaryPassword"])
    assert unlocked.status_code == 200
    assert unlocked.json()["user"]["mustChangePassword"] is True
