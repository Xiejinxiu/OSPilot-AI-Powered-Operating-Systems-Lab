"""M01 Phase 1: real PostgreSQL 16 concurrency and race reproduction tests.

The tests drive the real FastAPI routes against a real PostgreSQL 16 database.
They assert the security invariants the M01 acceptance criteria require, not
the current implementation's incidental behaviour.  Expected failures on the
unmodified code base are reported by ``M01_PHASE1`` audit tooling and are the
deliverable of Phase 1.

Concurrency control:

* one request is paused *before COMMIT* via ``X-PG-Test-Commit-Gate`` (see
  ``conftest.py``); it keeps every row lock it acquired;
* the competing request runs on its own SQLAlchemy Session in its own thread;
* ``wait_for_lock_wait`` confirms via ``pg_stat_activity`` and ``pg_locks``
  that the second request is actually blocked on a PostgreSQL lock before the
  first request is allowed to commit.

No sleep is used to guess ordering.
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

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
from app.config import get_settings  # noqa: E402
from app.main import app  # noqa: E402
from app.security import (  # noqa: E402
    create_terminal_cookie,
    decode_jwt,
    hash_password,
    hash_token,
)
from pg_support import GATE_HEADER, join_thread, wait_for_lock_wait  # noqa: E402

pytestmark = pytest.mark.postgres

SETTINGS = get_settings()
ORIGIN = "http://testserver"
PASSWORD = "password123"
NEW_PASSWORD = "NewPassword456"


# ---------------------------------------------------------------------------
# HTTP helpers (one fresh TestClient per call so concurrent requests never
# share a cookie jar)
# ---------------------------------------------------------------------------


def http(
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: dict | None = None,
    gate=None,
    follow_redirects: bool = True,
):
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
            follow_redirects=follow_redirects,
        )
    finally:
        client.close()


def login(username: str, password: str = PASSWORD, gate=None):
    return http(
        "POST",
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN},
        json_body={"username": username, "password": password},
        gate=gate,
    )


def refresh_call(raw_refresh: str, gate=None):
    return http(
        "POST",
        "/api/v1/auth/refresh",
        headers={
            "Origin": ORIGIN,
            "Cookie": f"{SETTINGS.refresh_cookie_name}={raw_refresh}",
        },
        gate=gate,
    )


def logout_call(raw_refresh: str | None = None, access: str | None = None, *, all_devices=False, gate=None):
    headers = {"Origin": ORIGIN}
    if raw_refresh:
        headers["Cookie"] = f"{SETTINGS.refresh_cookie_name}={raw_refresh}"
    if access:
        headers["Authorization"] = f"Bearer {access}"
    return http(
        "POST",
        "/api/v1/auth/logout-all" if all_devices else "/api/v1/auth/logout",
        headers=headers,
        gate=gate,
    )


def me(access: str):
    return http("GET", "/api/v1/me", headers={"Authorization": f"Bearer {access}"})


def change_password(access: str, old_password: str, new_password: str, gate=None):
    return http(
        "POST",
        "/api/v1/auth/change-password",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {access}"},
        json_body={"oldPassword": old_password, "newPassword": new_password},
        gate=gate,
    )


def reset_password(admin_access: str, target_id: uuid.UUID, gate=None):
    return http(
        "POST",
        f"/api/v1/users/{target_id}/reset-password",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {admin_access}"},
        gate=gate,
    )


def admin_patch_user(admin_access: str, target_id: uuid.UUID, payload: dict, gate=None):
    return http(
        "PATCH",
        f"/api/v1/admin/users/{target_id}",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {admin_access}"},
        json_body=payload,
        gate=gate,
    )


def create_session(access: str, aq_id: uuid.UUID, gate=None):
    return http(
        "POST",
        f"/api/v1/assignment-questions/{aq_id}/sessions",
        headers={"Origin": ORIGIN, "Authorization": f"Bearer {access}"},
        json_body={},
        gate=gate,
    )


def terminal_auth(
    session_id: uuid.UUID,
    user_id: uuid.UUID,
    jti: str,
    epoch: int,
    generation: int = 1,
):
    cookie = create_terminal_cookie(
        str(session_id),
        str(user_id),
        generation,
        int(epoch),
        auth_jti=jti,
    )
    return http(
        "GET",
        "/api/v1/internal/terminal-auth",
        headers={
            "Cookie": f"{SETTINGS.terminal_cookie_name}={cookie}",
            "X-Original-URI": f"/terminal/{session_id}/",
        },
    )


def enter_terminal(terminal_url: str):
    return http("GET", terminal_url, follow_redirects=False)


def refresh_cookie(response) -> str:
    value = response.cookies.get(SETTINGS.refresh_cookie_name)
    assert value, f"login/refresh response did not set {SETTINGS.refresh_cookie_name}: {response.headers}"
    return value


# ---------------------------------------------------------------------------
# Data helpers (real PostgreSQL foreign keys are enforced)
# ---------------------------------------------------------------------------


def ensure_role(env, code: str) -> None:
    with env.Session() as db:
        if db.query(models.Role).filter(models.Role.code == code).first() is None:
            db.add(models.Role(code=code, name=code))
            db.commit()


def make_user(
    env,
    username: str,
    roles=("student",),
    *,
    password: str = PASSWORD,
    must_change: bool = False,
    active: bool = True,
) -> uuid.UUID:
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


def make_course_tree(env, user_id: uuid.UUID) -> SimpleNamespace:
    """Create the FK chain needed to launch a lab session (no LabSession yet)."""

    suffix = uuid.uuid4().hex[:10]
    with env.Session() as db:
        course = models.Course(
            code=f"C-{suffix}",
            title="PG Concurrency Course",
            term="2026-2027-1",
            status="active",
        )
        db.add(course)
        db.flush()
        db.add(models.Enrollment(course_id=course.id, user_id=user_id, role="student"))
        assignment = models.Assignment(
            course_id=course.id,
            title="PG Concurrency Assignment",
            status="published",
        )
        db.add(assignment)
        db.flush()
        category = models.QuestionCategory(code=f"cat-{suffix}", name="PG Test Category")
        db.add(category)
        db.flush()
        question = models.Question(
            slug=f"q-{suffix}",
            title="PG Test Question",
            category_id=category.id,
            status="published",
        )
        db.add(question)
        db.flush()
        question_version = models.QuestionVersion(
            question_id=question.id,
            version=1,
            title="v1",
            content_hash="hash",
            rubric={},
            env_profile="cpp-toolchain",
            package_path="",
            status="published",
        )
        db.add(question_version)
        db.flush()
        aq = models.AssignmentQuestion(
            assignment_id=assignment.id,
            ordinal=0,
            status="active",
        )
        db.add(aq)
        db.flush()
        aqv = models.AssignmentQuestionVersion(
            assignment_question_id=aq.id,
            version=1,
            question_version_id=question_version.id,
            max_score=100,
            rubric_version="r1",
            status="published",
        )
        db.add(aqv)
        db.flush()
        aq.current_version_id = aqv.id
        db.commit()
        return SimpleNamespace(
            course_id=course.id,
            assignment_id=assignment.id,
            aq_id=aq.id,
            aqv_id=aqv.id,
            question_version_id=question_version.id,
        )


def make_lab_session(env, user_id: uuid.UUID, status: str = "ready") -> SimpleNamespace:
    tree = make_course_tree(env, user_id)
    with env.Session() as db:
        workspace = models.Workspace(
            user_id=user_id,
            course_id=tree.course_id,
            node_id="A",
            assignment_question_id=tree.aq_id,
            quota_bytes=1024 * 1024,
        )
        db.add(workspace)
        db.flush()
        lab = models.LabSession(
            user_id=user_id,
            course_id=tree.course_id,
            assignment_id=tree.assignment_id,
            assignment_question_id=tree.aq_id,
            assignment_question_version_id=tree.aqv_id,
            question_version_id=tree.question_version_id,
            workspace_id=workspace.id,
            generation=1,
            params_seed="seed",
            mode="terminal",
            gdb_enabled=False,
            status=status,
            node_id="A",
        )
        db.add(lab)
        db.flush()
        db.add(
            models.SandboxInstance(
                session_id=lab.id,
                generation=1,
                node_id="A",
                container_id=f"container-{lab.id.hex[:8]}",
                status="running",
                health={},
            )
        )
        db.commit()
        return SimpleNamespace(
            session_id=lab.id,
            course_id=tree.course_id,
            assignment_id=tree.assignment_id,
            aq_id=tree.aq_id,
        )


# ---------------------------------------------------------------------------
# State readers / assertions
# ---------------------------------------------------------------------------


def get_user(env, user_id: uuid.UUID) -> SimpleNamespace:
    with env.Session() as db:
        user = db.get(models.User, user_id)
        return SimpleNamespace(
            is_active=user.is_active,
            epoch=int(user.session_epoch or 0),
            must_change=bool(user.must_change_password),
            failed_login_count=int(user.failed_login_count or 0),
            locked_until=user.locked_until,
            password_hash=user.password_hash,
        )


def all_refresh_rows(env, user_id: uuid.UUID) -> list[SimpleNamespace]:
    with env.Session() as db:
        rows = (
            db.query(models.RefreshToken)
            .filter(models.RefreshToken.user_id == user_id)
            .order_by(models.RefreshToken.created_at.asc())
            .all()
        )
        return [
            SimpleNamespace(
                id=row.id,
                token_hash=row.token_hash,
                parent_id=row.parent_id,
                replaced_by_id=row.replaced_by_id,
                revoked_at=row.revoked_at,
                expires_at=row.expires_at,
            )
            for row in rows
        ]


def token_row(env, raw: str) -> SimpleNamespace | None:
    with env.Session() as db:
        row = (
            db.query(models.RefreshToken)
            .filter(models.RefreshToken.token_hash == hash_token(raw))
            .one_or_none()
        )
        if row is None:
            return None
        return SimpleNamespace(
            id=row.id,
            user_id=row.user_id,
            parent_id=row.parent_id,
            replaced_by_id=row.replaced_by_id,
            revoked_at=row.revoked_at,
            expires_at=row.expires_at,
        )


def all_auth_rows(env, user_id: uuid.UUID) -> list[SimpleNamespace]:
    with env.Session() as db:
        rows = (
            db.query(models.AuthSession)
            .filter(models.AuthSession.user_id == user_id)
            .order_by(models.AuthSession.created_at.asc())
            .all()
        )
        return [
            SimpleNamespace(
                jti=row.jti,
                user_id=row.user_id,
                refresh_token_id=row.refresh_token_id,
                revoked_at=row.revoked_at,
                expires_at=row.expires_at,
            )
            for row in rows
        ]


def auth_row(env, jti: str) -> SimpleNamespace | None:
    with env.Session() as db:
        row = (
            db.query(models.AuthSession)
            .filter(models.AuthSession.jti == jti)
            .one_or_none()
        )
        if row is None:
            return None
        return SimpleNamespace(
            jti=row.jti,
            user_id=row.user_id,
            refresh_token_id=row.refresh_token_id,
            revoked_at=row.revoked_at,
            expires_at=row.expires_at,
        )


def active_counts(env, user_id: uuid.UUID) -> tuple[int, int]:
    with env.Session() as db:
        refresh_count = (
            db.query(models.RefreshToken)
            .filter(
                models.RefreshToken.user_id == user_id,
                models.RefreshToken.revoked_at.is_(None),
            )
            .count()
        )
        session_count = (
            db.query(models.AuthSession)
            .filter(
                models.AuthSession.user_id == user_id,
                models.AuthSession.revoked_at.is_(None),
            )
            .count()
        )
        return int(refresh_count), int(session_count)


def lab_status(env, session_id: uuid.UUID) -> str | None:
    with env.Session() as db:
        session = db.get(models.LabSession, session_id)
        return session.status if session is not None else None


def active_lab_sessions(env, user_id: uuid.UUID) -> list[tuple[str, str]]:
    with env.Session() as db:
        rows = (
            db.query(models.LabSession)
            .filter(
                models.LabSession.user_id == user_id,
                models.LabSession.status.in_(("creating", "ready", "idle")),
            )
            .all()
        )
        return [(str(row.id), row.status) for row in rows]


def audit_count(env, action: str) -> int:
    with env.Session() as db:
        return int(db.query(models.AuditLog).filter(models.AuditLog.action == action).count())


def check(failures: list[str], condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def assert_invariants(failures: list[str]) -> None:
    assert not failures, "Invariant violation (race reproduced):\n- " + "\n- ".join(failures)


def assert_common_dead(
    env,
    user_id: uuid.UUID,
    failures: list[str],
    *,
    expected_epoch_min: int = 1,
) -> None:
    active_refresh, active_auth = active_counts(env, user_id)
    check(failures, active_refresh == 0, f"{active_refresh} active refresh token(s) remain")
    check(failures, active_auth == 0, f"{active_auth} active AuthSession(s) remain")
    user = get_user(env, user_id)
    check(
        failures,
        user.epoch >= expected_epoch_min,
        f"session_epoch is {user.epoch}, expected >= {expected_epoch_min}",
    )


# ---------------------------------------------------------------------------
# 1. Two concurrent refreshes of the same R1
# ---------------------------------------------------------------------------


def test_two_concurrent_refreshes_of_same_r1_make_one_successor(pg_env):
    env = pg_env
    user_id = make_user(env, "student1")
    first = login("student1")
    assert first.status_code == 200, first.text
    access1 = first.json()["accessToken"]
    refresh1 = refresh_cookie(first)
    jti1 = decode_jwt(access1)["jti"]
    lab = make_lab_session(env, user_id)

    r1_before = token_row(env, refresh1)
    assert r1_before is not None and r1_before.revoked_at is None

    gate = env.new_gate()
    t1 = env.spawn(lambda: refresh_call(refresh1, gate=gate), "refresh-1")
    gate.wait_reached()
    t2 = env.spawn(lambda: refresh_call(refresh1), "refresh-2")
    waiting, ungranted = wait_for_lock_wait(env.engine)
    assert waiting and ungranted >= 1
    gate.release.set()
    resp1 = join_thread(t1)
    resp2 = join_thread(t2)
    assert resp1.status_code == 200, resp1.text
    assert resp2.status_code == 200, resp2.text

    access2 = resp1.json()["accessToken"]
    refresh2 = refresh_cookie(resp1)
    access2_other = resp2.json()["accessToken"]
    refresh2_other = refresh_cookie(resp2)
    jti2 = decode_jwt(access2)["jti"]

    failures: list[str] = []
    check(failures, refresh2 != refresh1, "rotation returned the same refresh token")
    check(failures, refresh2 == refresh2_other, "concurrent refresh returned a different successor cookie")
    check(
        failures,
        decode_jwt(access2_other)["jti"] == jti2,
        "concurrent refresh returned a different AuthSession jti",
    )
    rows = all_refresh_rows(env, user_id)
    check(failures, len(rows) == 2, f"expected R1+R2 in rotation chain, found {len(rows)} rows")
    r1_now = token_row(env, refresh1)
    r2_now = token_row(env, refresh2)
    check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked by rotation")
    check(
        failures,
        r1_now is not None and r1_now.replaced_by_id == r2_now.id,
        "R1.replaced_by_id does not point at the single successor R2",
    )
    check(failures, r2_now.parent_id == r1_now.id, "R2.parent_id does not point at R1")
    check(failures, r2_now.revoked_at is None, "R2 was unexpectedly revoked")
    check(
        failures,
        sum(1 for row in rows if row.parent_id == r1_now.id) == 1,
        "more than one successor was created for R1",
    )

    sessions = all_auth_rows(env, user_id)
    check(failures, len(sessions) == 2, f"expected S1+S2 AuthSessions, found {len(sessions)}")
    s1 = auth_row(env, jti1)
    s2 = auth_row(env, jti2)
    check(failures, s1 is not None and s1.revoked_at is not None, "S1 was not revoked by rotation")
    check(failures, s2 is not None and s2.revoked_at is None, "S2 is missing or revoked")
    check(failures, s2 is not None and s2.refresh_token_id == r2_now.id, "S2 is not bound to R2")

    user = get_user(env, user_id)
    check(failures, user.epoch == 0, f"refresh changed session_epoch to {user.epoch}")
    check(failures, me(access1).status_code == 401, "old access token A1 still accesses /me")
    check(failures, me(access2).status_code == 200, "new access token A2 does not access /me")
    check(
        failures,
        terminal_auth(lab.session_id, user_id, jti2, user.epoch).status_code == 204,
        "S2 does not authorize terminal-auth with the current epoch",
    )

    # Grace replay after both requests: must return the same successor and the
    # same AuthSession (no extra AuthSession row).
    replay = refresh_call(refresh1)
    check(failures, replay.status_code == 200, f"grace replay returned {replay.status_code}")
    if replay.status_code == 200:
        check(failures, refresh_cookie(replay) == refresh2, "grace replay returned another successor cookie")
        check(
            failures,
            decode_jwt(replay.json()["accessToken"])["jti"] == jti2,
            "grace replay created a different AuthSession jti",
        )
    check(failures, len(all_auth_rows(env, user_id)) == 2, "grace replay created a new AuthSession row")
    assert_invariants(failures)


# ---------------------------------------------------------------------------
# 2. Two concurrent failed logins
# ---------------------------------------------------------------------------


def test_two_concurrent_failed_logins_count_exactly(pg_env):
    env = pg_env
    user_id = make_user(env, "student1")
    baseline = login("student1")
    assert baseline.status_code == 200, baseline.text
    baseline_access = baseline.json()["accessToken"]
    baseline_refresh = refresh_cookie(baseline)
    baseline_jti = decode_jwt(baseline_access)["jti"]
    lab = make_lab_session(env, user_id)

    gate = env.new_gate()
    t1 = env.spawn(lambda: login("student1", "wrong-password", gate=gate), "failed-login-1")
    gate.wait_reached()
    t2 = env.spawn(lambda: login("student1", "wrong-password"), "failed-login-2")
    waiting, ungranted = wait_for_lock_wait(env.engine)
    assert waiting and ungranted >= 1
    gate.release.set()
    resp1 = join_thread(t1)
    resp2 = join_thread(t2)
    assert resp1.status_code == 401, resp1.text
    assert resp2.status_code == 401, resp2.text

    failures: list[str] = []
    user = get_user(env, user_id)
    check(
        failures,
        user.failed_login_count == 2,
        f"failed_login_count is {user.failed_login_count}, expected 2 (lost update?)",
    )
    check(failures, user.locked_until is None, "account was locked below the threshold")
    check(failures, audit_count(env, "auth.login_failed") == 2, "expected two auth.login_failed audit rows")
    check(failures, user.epoch == 0, f"failed logins changed session_epoch to {user.epoch}")
    rows = all_refresh_rows(env, user_id)
    check(failures, len(rows) == 1, f"failed logins created refresh rows: {len(rows)}")
    refresh_row = token_row(env, baseline_refresh)
    check(failures, refresh_row is not None and refresh_row.revoked_at is None, "failed logins revoked the existing refresh token")
    check(failures, me(baseline_access).status_code == 200, "failed logins invalidated the existing access token")
    check(
        failures,
        terminal_auth(lab.session_id, user_id, baseline_jti, user.epoch).status_code == 204,
        "failed logins invalidated the existing terminal authorization",
    )
    assert_invariants(failures)


# ---------------------------------------------------------------------------
# 3. login vs reset-password
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["login", "reset"])
def test_login_vs_admin_reset_password(pg_env, first):
    env = pg_env
    make_user(env, "admin1", roles=("admin",))
    user_id = make_user(env, "student1")
    baseline = login("student1")
    assert baseline.status_code == 200, baseline.text
    baseline_access = baseline.json()["accessToken"]
    baseline_refresh = refresh_cookie(baseline)
    baseline_jti = decode_jwt(baseline_access)["jti"]
    lab = make_lab_session(env, user_id)
    admin_login = login("admin1")
    assert admin_login.status_code == 200, admin_login.text
    admin_access = admin_login.json()["accessToken"]

    gate = env.new_gate()
    if first == "login":
        t1 = env.spawn(lambda: login("student1", PASSWORD, gate=gate), "login")
        gate.wait_reached()
        t2 = env.spawn(lambda: reset_password(admin_access, user_id), "reset")
    else:
        t1 = env.spawn(lambda: reset_password(admin_access, user_id, gate=gate), "reset")
        gate.wait_reached()
        t2 = env.spawn(lambda: login("student1", PASSWORD), "login")
    waiting, ungranted = wait_for_lock_wait(env.engine)
    assert waiting and ungranted >= 1
    gate.release.set()
    resp_a = join_thread(t1)
    resp_b = join_thread(t2)
    if first == "login":
        login_resp, reset_resp = resp_a, resp_b
        assert login_resp.status_code == 200, login_resp.text
    else:
        reset_resp, login_resp = resp_a, resp_b
        assert login_resp.status_code == 401, login_resp.text
    assert reset_resp.status_code == 200, reset_resp.text
    temporary_password = reset_resp.json()["temporaryPassword"]

    failures: list[str] = []
    user = get_user(env, user_id)
    check(failures, user.must_change is True, "must_change_password was not set by reset")
    # reset-first: the racing login with the old password runs after the
    # reset committed and therefore counts as one new failed attempt.
    expected_failures = 0 if first == "login" else 1
    check(
        failures,
        user.failed_login_count == expected_failures,
        f"failed_login_count is {user.failed_login_count}, expected {expected_failures}",
    )
    check(failures, user.locked_until is None, "reset did not clear locked_until")
    assert_common_dead(env, user_id, failures)
    baseline_row = token_row(env, baseline_refresh)
    check(failures, baseline_row is not None and baseline_row.revoked_at is not None, "baseline refresh was not revoked")
    if first == "login":
        racing_access = login_resp.json()["accessToken"]
        racing_refresh = refresh_cookie(login_resp)
        racing_jti = decode_jwt(racing_access)["jti"]
        racing_row = token_row(env, racing_refresh)
        check(failures, racing_row is not None and racing_row.revoked_at is not None, "racing login refresh survived reset")
        racing_session = auth_row(env, racing_jti)
        check(failures, racing_session is not None and racing_session.revoked_at is not None, "racing login AuthSession survived reset")
        check(failures, me(racing_access).status_code == 401, "racing login access token still works after reset")
        check(
            failures,
            terminal_auth(lab.session_id, user_id, racing_jti, user.epoch).status_code == 401,
            "racing login AuthSession still authorizes terminal after reset",
        )
    check(failures, me(baseline_access).status_code == 401, "baseline access token still works after reset")
    check(failures, refresh_call(baseline_refresh).status_code == 401, "baseline refresh token still works after reset")
    check(
        failures,
        terminal_auth(lab.session_id, user_id, baseline_jti, 0).status_code == 401,
        "baseline terminal authorization still works after reset",
    )
    check(failures, login("student1", PASSWORD).status_code == 401, "old password still logs in after reset")
    temp_login = login("student1", temporary_password)
    check(failures, temp_login.status_code == 200, f"temporary password login failed: {temp_login.text}")
    if temp_login.status_code == 200:
        check(
            failures,
            temp_login.json()["user"]["mustChangePassword"] is True,
            "temporary-password login did not require password change",
        )
    assert_invariants(failures)


# ---------------------------------------------------------------------------
# 4. Two concurrent logout-all requests
# ---------------------------------------------------------------------------


def test_two_concurrent_logout_all_are_idempotent(pg_env):
    env = pg_env
    user_id = make_user(env, "student1")
    first = login("student1")
    assert first.status_code == 200, first.text
    access = first.json()["accessToken"]
    refresh = refresh_cookie(first)
    jti = decode_jwt(access)["jti"]
    lab = make_lab_session(env, user_id)

    gate = env.new_gate()
    t1 = env.spawn(lambda: logout_call(refresh, access, all_devices=True, gate=gate), "logout-all-1")
    gate.wait_reached()
    t2 = env.spawn(lambda: logout_call(refresh, access, all_devices=True), "logout-all-2")
    waiting, ungranted = wait_for_lock_wait(env.engine)
    assert waiting and ungranted >= 1
    gate.release.set()
    resp1 = join_thread(t1)
    resp2 = join_thread(t2)
    assert resp1.status_code == 200, resp1.text
    assert resp2.status_code == 200, resp2.text

    failures: list[str] = []
    user = get_user(env, user_id)
    check(failures, user.epoch == 1, f"session_epoch is {user.epoch}, expected exactly 1")
    check(failures, audit_count(env, "auth.logout_all") == 1, "logout-all audit was written more than once")
    assert_common_dead(env, user_id, failures)
    refresh_row = token_row(env, refresh)
    check(failures, refresh_row is not None and refresh_row.revoked_at is not None, "refresh token was not revoked")
    check(failures, refresh_row is not None and refresh_row.replaced_by_id is None, "logout-all rotated the refresh token")
    check(failures, lab_status(env, lab.session_id) == "terminated", f"LabSession status is {lab_status(env, lab.session_id)!r}")
    check(
        failures,
        (str(lab.session_id), "A") in env.calls["stop"],
        "logout-all did not request the container stop",
    )
    check(failures, me(access).status_code == 401, "access token still works after logout-all")
    check(failures, refresh_call(refresh).status_code == 401, "refresh token still works after logout-all")
    check(
        failures,
        terminal_auth(lab.session_id, user_id, jti, 0).status_code == 401,
        "terminal authorization still works after logout-all",
    )
    assert_invariants(failures)


# ---------------------------------------------------------------------------
# 5. refresh vs logout (current session)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["refresh", "logout"])
def test_refresh_vs_current_session_logout(pg_env, first):
    env = pg_env
    user_id = make_user(env, "student1")
    first_login = login("student1")
    assert first_login.status_code == 200, first_login.text
    access1 = first_login.json()["accessToken"]
    refresh1 = refresh_cookie(first_login)
    jti1 = decode_jwt(access1)["jti"]
    lab = make_lab_session(env, user_id)

    gate = env.new_gate()
    if first == "refresh":
        t1 = env.spawn(lambda: refresh_call(refresh1, gate=gate), "refresh")
        gate.wait_reached()
        t2 = env.spawn(lambda: logout_call(refresh1, access1), "logout")
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        refresh_resp = join_thread(t1)
        logout_resp = join_thread(t2)
        assert refresh_resp.status_code == 200, refresh_resp.text
        assert logout_resp.status_code == 200, logout_resp.text

        access2 = refresh_resp.json()["accessToken"]
        refresh2 = refresh_cookie(refresh_resp)
        jti2 = decode_jwt(access2)["jti"]
        # Snapshot before the post-race API probes below: a revoked-token
        # refresh probe enters the strict-replay branch and stops containers.
        lab_after_race = lab_status(env, lab.session_id)
        failures: list[str] = []
        r1_now = token_row(env, refresh1)
        r2_now = token_row(env, refresh2)
        check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked")
        check(failures, r2_now is not None, "successor R2 row is missing")
        if r1_now is not None and r2_now is not None:
            check(failures, r1_now.replaced_by_id == r2_now.id, "rotation chain R1 -> R2 is broken")
            check(failures, r2_now.parent_id == r1_now.id, "rotation chain R2.parent_id is broken")
            check(
                failures,
                r2_now.revoked_at is not None,
                "R2 is still valid: logout only revoked the already-rotated R1",
            )
        s1 = auth_row(env, jti1)
        s2 = auth_row(env, jti2)
        check(failures, s1 is not None and s1.revoked_at is not None, "S1 was not revoked")
        check(failures, s2 is not None and s2.revoked_at is not None, "S2 is still valid after logout")
        active_refresh, active_auth = active_counts(env, user_id)
        check(failures, active_refresh == 0, f"{active_refresh} active refresh token(s) remain after logout")
        check(failures, active_auth == 0, f"{active_auth} active AuthSession(s) remain after logout")
        user = get_user(env, user_id)
        check(failures, user.epoch == 0, f"current-session logout changed session_epoch to {user.epoch}")
        check(failures, me(access2).status_code == 401, "access token A2 still accesses /me after logout")
        check(
            failures,
            terminal_auth(lab.session_id, user_id, jti2, user.epoch).status_code == 401,
            "terminal authorization for S2 still succeeds after logout",
        )
        surviving_refresh = refresh_call(refresh2)
        check(
            failures,
            surviving_refresh.status_code == 401,
            f"refresh with R2 still succeeds after logout ({surviving_refresh.status_code})",
        )
        check(failures, lab_after_race == "ready", "current-session logout stopped the shared container")
        assert_invariants(failures)
    else:
        t1 = env.spawn(lambda: logout_call(refresh1, access1, gate=gate), "logout")
        gate.wait_reached()
        t2 = env.spawn(lambda: refresh_call(refresh1), "refresh")
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        logout_resp = join_thread(t1)
        refresh_resp = join_thread(t2)
        assert logout_resp.status_code == 200, logout_resp.text
        assert refresh_resp.status_code == 401, refresh_resp.text

        failures = []
        assert_common_dead(env, user_id, failures)
        r1_now = token_row(env, refresh1)
        check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked")
        check(failures, r1_now is not None and r1_now.replaced_by_id is None, "logout created a rotation successor")
        check(failures, len(all_refresh_rows(env, user_id)) == 1, "logout-first interleaving created another refresh row")
        check(failures, me(access1).status_code == 401, "access token still works after logout")
        check(failures, refresh_call(refresh1).status_code == 401, "refresh token still works after logout")
        check(
            failures,
            terminal_auth(lab.session_id, user_id, jti1, 0).status_code == 401,
            "terminal authorization still works after logout",
        )
        assert_invariants(failures)


# ---------------------------------------------------------------------------
# 6. refresh vs logout-all
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["refresh", "logout-all"])
def test_refresh_vs_logout_all(pg_env, first):
    env = pg_env
    user_id = make_user(env, "student1")
    first_login = login("student1")
    assert first_login.status_code == 200, first_login.text
    access1 = first_login.json()["accessToken"]
    refresh1 = refresh_cookie(first_login)
    jti1 = decode_jwt(access1)["jti"]
    lab = make_lab_session(env, user_id)

    gate = env.new_gate()
    if first == "refresh":
        t1 = env.spawn(lambda: refresh_call(refresh1, gate=gate), "refresh")
        gate.wait_reached()
        t2 = env.spawn(lambda: logout_call(refresh1, access1, all_devices=True), "logout-all")
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        refresh_resp = join_thread(t1)
        logout_resp = join_thread(t2)
        assert refresh_resp.status_code == 200, refresh_resp.text
        assert logout_resp.status_code == 200, logout_resp.text

        access2 = refresh_resp.json()["accessToken"]
        refresh2 = refresh_cookie(refresh_resp)
        jti2 = decode_jwt(access2)["jti"]
        failures: list[str] = []
        r1_now = token_row(env, refresh1)
        r2_now = token_row(env, refresh2)
        check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked")
        check(failures, r2_now is not None, "successor R2 row is missing")
        if r1_now is not None and r2_now is not None:
            check(failures, r1_now.replaced_by_id == r2_now.id, "rotation chain R1 -> R2 is broken")
            check(failures, r2_now.parent_id == r1_now.id, "rotation chain R2.parent_id is broken")
            check(
                failures,
                r2_now.revoked_at is not None,
                "R2 is still valid: logout-all did not revoke the rotated successor",
            )
        s2 = auth_row(env, jti2)
        check(failures, s2 is not None and s2.revoked_at is not None, "S2 is still valid after logout-all")
        assert_common_dead(env, user_id, failures)
        user = get_user(env, user_id)
        check(failures, me(access2).status_code == 401, "access token A2 still accesses /me after logout-all")
        check(
            failures,
            terminal_auth(lab.session_id, user_id, jti2, user.epoch).status_code == 401,
            "terminal authorization for S2 still succeeds after logout-all",
        )
        surviving_refresh = refresh_call(refresh2)
        check(
            failures,
            surviving_refresh.status_code == 401,
            f"refresh with R2 still succeeds after logout-all ({surviving_refresh.status_code})",
        )
        check(failures, lab_status(env, lab.session_id) == "terminated", "logout-all did not stop the container")
        assert_invariants(failures)
    else:
        t1 = env.spawn(lambda: logout_call(refresh1, access1, all_devices=True, gate=gate), "logout-all")
        gate.wait_reached()
        t2 = env.spawn(lambda: refresh_call(refresh1), "refresh")
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        logout_resp = join_thread(t1)
        refresh_resp = join_thread(t2)
        assert logout_resp.status_code == 200, logout_resp.text
        assert refresh_resp.status_code == 401, refresh_resp.text

        failures = []
        assert_common_dead(env, user_id, failures)
        r1_now = token_row(env, refresh1)
        check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked")
        check(failures, r1_now is not None and r1_now.replaced_by_id is None, "logout-all created a rotation successor")
        check(failures, len(all_refresh_rows(env, user_id)) == 1, "logout-all-first interleaving created another refresh row")
        check(failures, me(access1).status_code == 401, "access token still works after logout-all")
        check(failures, refresh_call(refresh1).status_code == 401, "refresh token still works after logout-all")
        check(
            failures,
            terminal_auth(lab.session_id, user_id, jti1, 0).status_code == 401,
            "terminal authorization still works after logout-all",
        )
        assert_invariants(failures)


# ---------------------------------------------------------------------------
# 7. refresh vs change-password
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["refresh", "change-password"])
def test_refresh_vs_change_password(pg_env, first):
    env = pg_env
    user_id = make_user(env, "student1")
    first_login = login("student1")
    assert first_login.status_code == 200, first_login.text
    access1 = first_login.json()["accessToken"]
    refresh1 = refresh_cookie(first_login)
    jti1 = decode_jwt(access1)["jti"]
    lab = make_lab_session(env, user_id)

    gate = env.new_gate()
    if first == "refresh":
        t1 = env.spawn(lambda: refresh_call(refresh1, gate=gate), "refresh")
        gate.wait_reached()
        t2 = env.spawn(lambda: change_password(access1, PASSWORD, NEW_PASSWORD), "change-password")
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        refresh_resp = join_thread(t1)
        change_resp = join_thread(t2)
        assert refresh_resp.status_code == 200, refresh_resp.text
        assert change_resp.status_code in {200, 401}, change_resp.text

        access2 = refresh_resp.json()["accessToken"]
        refresh2 = refresh_cookie(refresh_resp)
        jti2 = decode_jwt(access2)["jti"]
        failures: list[str] = []
        r1_now = token_row(env, refresh1)
        r2_now = token_row(env, refresh2)
        check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked")
        check(failures, r2_now is not None, "successor R2 row is missing")
        if r1_now is not None and r2_now is not None:
            check(failures, r1_now.replaced_by_id == r2_now.id, "rotation chain R1 -> R2 is broken")
            check(failures, r2_now.parent_id == r1_now.id, "rotation chain R2.parent_id is broken")
        s2 = auth_row(env, jti2)
        user = get_user(env, user_id)
        if change_resp.status_code == 200:
            # The password change completed: every refresh/access session must
            # be dead, including the one minted by the racing refresh.
            assert change_resp.json()["reloginRequired"] is True
            check(
                failures,
                r2_now is not None and r2_now.revoked_at is not None,
                "R2 is still valid: change-password did not revoke the concurrently rotated successor",
            )
            check(failures, s2 is not None and s2.revoked_at is not None, "S2 is still valid after change-password")
            assert_common_dead(env, user_id, failures)
            check(failures, user.must_change is False, "change-password left must_change_password set")
            check(failures, me(access2).status_code == 401, "access token A2 still accesses /me after change-password")
            check(
                failures,
                terminal_auth(lab.session_id, user_id, jti2, user.epoch).status_code == 401,
                "terminal authorization for S2 still succeeds after change-password",
            )
            surviving_refresh = refresh_call(refresh2)
            check(
                failures,
                surviving_refresh.status_code == 401,
                f"refresh with R2 still succeeds after change-password ({surviving_refresh.status_code})",
            )
            check(failures, login("student1", PASSWORD).status_code == 401, "old password still logs in after change-password")
            relogin = login("student1", NEW_PASSWORD)
            check(failures, relogin.status_code == 200, f"new password login failed: {relogin.text}")
        else:
            # The racing refresh rotated the AuthSession that authenticated the
            # password change.  Rejecting the stale request is safe as long as
            # the password did not change and the refreshed session stays
            # coherent (or is itself revoked).  It must never be the case that
            # the response is 200 while R2 remains usable.
            check(
                failures,
                change_resp.json().get("detail") == "access session revoked",
                f"unexpected 401 detail: {change_resp.text}",
            )
            check(
                failures,
                r2_now is not None and r2_now.revoked_at is None,
                "R2 was revoked although the password change was rejected",
            )
            check(
                failures,
                s2 is not None and s2.revoked_at is None,
                "S2 was revoked although the password change was rejected",
            )
            active_refresh, active_auth = active_counts(env, user_id)
            check(
                failures,
                (active_refresh, active_auth) == (1, 1),
                f"expected the refreshed session to survive, got active counts {(active_refresh, active_auth)}",
            )
            check(failures, user.epoch == 0, f"rejected change-password changed session_epoch to {user.epoch}")
            check(failures, user.must_change is False, "rejected change-password changed must_change_password")
            check(failures, me(access2).status_code == 200, "valid refreshed access token A2 was rejected")
            check(
                failures,
                terminal_auth(lab.session_id, user_id, jti2, user.epoch).status_code == 204,
                "terminal authorization for the valid refreshed session S2 was rejected",
            )
            check(
                failures,
                login("student1", NEW_PASSWORD).status_code == 401,
                "new password took effect although change-password returned 401",
            )
            old_password_login = login("student1", PASSWORD)
            check(
                failures,
                old_password_login.status_code == 200,
                f"old password no longer works after rejected change-password: {old_password_login.text}",
            )
            still_valid = refresh_call(refresh2)
            check(
                failures,
                still_valid.status_code == 200,
                f"R2 can no longer refresh after rejected change-password ({still_valid.status_code})",
            )
        assert_invariants(failures)
    else:
        t1 = env.spawn(lambda: change_password(access1, PASSWORD, NEW_PASSWORD, gate=gate), "change-password")
        gate.wait_reached()
        t2 = env.spawn(lambda: refresh_call(refresh1), "refresh")
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        change_resp = join_thread(t1)
        refresh_resp = join_thread(t2)
        assert change_resp.status_code == 200, change_resp.text
        assert refresh_resp.status_code == 401, refresh_resp.text

        failures = []
        assert_common_dead(env, user_id, failures)
        r1_now = token_row(env, refresh1)
        check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked")
        check(failures, r1_now is not None and r1_now.replaced_by_id is None, "change-password created a rotation successor")
        check(failures, len(all_refresh_rows(env, user_id)) == 1, "change-password-first interleaving created another refresh row")
        check(failures, me(access1).status_code == 401, "access token still works after change-password")
        check(failures, refresh_call(refresh1).status_code == 401, "refresh token still works after change-password")
        check(
            failures,
            terminal_auth(lab.session_id, user_id, jti1, 0).status_code == 401,
            "terminal authorization still works after change-password",
        )
        check(failures, login("student1", PASSWORD).status_code == 401, "old password still logs in after change-password")
        relogin = login("student1", NEW_PASSWORD)
        check(failures, relogin.status_code == 200, f"new password login failed: {relogin.text}")
        assert_invariants(failures)


# ---------------------------------------------------------------------------
# 8. refresh vs reset-password
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["refresh", "reset"])
def test_refresh_vs_admin_reset_password(pg_env, first):
    env = pg_env
    make_user(env, "admin1", roles=("admin",))
    user_id = make_user(env, "student1")
    first_login = login("student1")
    assert first_login.status_code == 200, first_login.text
    access1 = first_login.json()["accessToken"]
    refresh1 = refresh_cookie(first_login)
    jti1 = decode_jwt(access1)["jti"]
    lab = make_lab_session(env, user_id)
    admin_login = login("admin1")
    assert admin_login.status_code == 200, admin_login.text
    admin_access = admin_login.json()["accessToken"]

    gate = env.new_gate()
    if first == "refresh":
        t1 = env.spawn(lambda: refresh_call(refresh1, gate=gate), "refresh")
        gate.wait_reached()
        t2 = env.spawn(lambda: reset_password(admin_access, user_id), "reset")
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        refresh_resp = join_thread(t1)
        reset_resp = join_thread(t2)
        assert refresh_resp.status_code == 200, refresh_resp.text
        assert reset_resp.status_code == 200, reset_resp.text
        temporary_password = reset_resp.json()["temporaryPassword"]

        access2 = refresh_resp.json()["accessToken"]
        refresh2 = refresh_cookie(refresh_resp)
        jti2 = decode_jwt(access2)["jti"]
        failures: list[str] = []
        r1_now = token_row(env, refresh1)
        r2_now = token_row(env, refresh2)
        check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked")
        check(failures, r2_now is not None, "successor R2 row is missing")
        if r1_now is not None and r2_now is not None:
            check(failures, r1_now.replaced_by_id == r2_now.id, "rotation chain R1 -> R2 is broken")
            check(failures, r2_now.parent_id == r1_now.id, "rotation chain R2.parent_id is broken")
            check(
                failures,
                r2_now.revoked_at is not None,
                "R2 is still valid: reset-password did not revoke the concurrently rotated successor",
            )
        s2 = auth_row(env, jti2)
        check(failures, s2 is not None and s2.revoked_at is not None, "S2 is still valid after reset-password")
        assert_common_dead(env, user_id, failures)
        user = get_user(env, user_id)
        check(failures, user.must_change is True, "reset-password did not set must_change_password")
        check(failures, me(access2).status_code == 401, "access token A2 still accesses /me after reset-password")
        check(
            failures,
            terminal_auth(lab.session_id, user_id, jti2, user.epoch).status_code == 401,
            "terminal authorization for S2 still succeeds after reset-password",
        )
        surviving_refresh = refresh_call(refresh2)
        check(
            failures,
            surviving_refresh.status_code == 401,
            f"refresh with R2 still succeeds after reset-password ({surviving_refresh.status_code})",
        )
        check(failures, login("student1", PASSWORD).status_code == 401, "old password still logs in after reset-password")
        relogin = login("student1", temporary_password)
        check(failures, relogin.status_code == 200, f"temporary password login failed: {relogin.text}")
        if relogin.status_code == 200:
            check(
                failures,
                relogin.json()["user"]["mustChangePassword"] is True,
                "temporary-password login did not require password change",
            )
        assert_invariants(failures)
    else:
        t1 = env.spawn(lambda: reset_password(admin_access, user_id, gate=gate), "reset")
        gate.wait_reached()
        t2 = env.spawn(lambda: refresh_call(refresh1), "refresh")
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        reset_resp = join_thread(t1)
        refresh_resp = join_thread(t2)
        assert reset_resp.status_code == 200, reset_resp.text
        assert refresh_resp.status_code == 401, refresh_resp.text
        temporary_password = reset_resp.json()["temporaryPassword"]

        failures = []
        assert_common_dead(env, user_id, failures)
        r1_now = token_row(env, refresh1)
        check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked")
        check(failures, r1_now is not None and r1_now.replaced_by_id is None, "reset-password created a rotation successor")
        check(failures, len(all_refresh_rows(env, user_id)) == 1, "reset-password-first interleaving created another refresh row")
        user = get_user(env, user_id)
        check(failures, user.must_change is True, "reset-password did not set must_change_password")
        check(failures, me(access1).status_code == 401, "access token still works after reset-password")
        check(failures, refresh_call(refresh1).status_code == 401, "refresh token still works after reset-password")
        check(
            failures,
            terminal_auth(lab.session_id, user_id, jti1, 0).status_code == 401,
            "terminal authorization still works after reset-password",
        )
        check(failures, login("student1", PASSWORD).status_code == 401, "old password still logs in after reset-password")
        relogin = login("student1", temporary_password)
        check(failures, relogin.status_code == 200, f"temporary password login failed: {relogin.text}")
        assert_invariants(failures)


# ---------------------------------------------------------------------------
# 9. refresh vs user deactivation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["refresh", "deactivate"])
def test_refresh_vs_admin_deactivate_user(pg_env, first):
    env = pg_env
    make_user(env, "admin1", roles=("admin",))
    user_id = make_user(env, "student1")
    first_login = login("student1")
    assert first_login.status_code == 200, first_login.text
    access1 = first_login.json()["accessToken"]
    refresh1 = refresh_cookie(first_login)
    jti1 = decode_jwt(access1)["jti"]
    lab = make_lab_session(env, user_id)
    admin_login = login("admin1")
    assert admin_login.status_code == 200, admin_login.text
    admin_access = admin_login.json()["accessToken"]

    gate = env.new_gate()
    if first == "refresh":
        t1 = env.spawn(lambda: refresh_call(refresh1, gate=gate), "refresh")
        gate.wait_reached()
        t2 = env.spawn(
            lambda: admin_patch_user(admin_access, user_id, {"isActive": False}),
            "deactivate",
        )
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        refresh_resp = join_thread(t1)
        deactivate_resp = join_thread(t2)
        assert refresh_resp.status_code == 200, refresh_resp.text
        assert deactivate_resp.status_code == 200, deactivate_resp.text

        access2 = refresh_resp.json()["accessToken"]
        refresh2 = refresh_cookie(refresh_resp)
        jti2 = decode_jwt(access2)["jti"]
        failures: list[str] = []
        r1_now = token_row(env, refresh1)
        r2_now = token_row(env, refresh2)
        check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked")
        check(failures, r2_now is not None, "successor R2 row is missing")
        if r1_now is not None and r2_now is not None:
            check(failures, r1_now.replaced_by_id == r2_now.id, "rotation chain R1 -> R2 is broken")
            check(failures, r2_now.parent_id == r1_now.id, "rotation chain R2.parent_id is broken")
            check(
                failures,
                r2_now.revoked_at is not None,
                "R2 is still valid: deactivation did not revoke the concurrently rotated successor",
            )
        s2 = auth_row(env, jti2)
        check(failures, s2 is not None and s2.revoked_at is not None, "S2 is still valid after deactivation")
        assert_common_dead(env, user_id, failures)
        user = get_user(env, user_id)
        check(failures, user.is_active is False, "target user is still active")
        check(failures, me(access2).status_code == 401, "deactivated user still accesses /me with A2")
        check(
            failures,
            terminal_auth(lab.session_id, user_id, jti2, user.epoch).status_code == 401,
            "deactivated user's S2 still authorizes terminal-auth",
        )
        # Reactivation must not bring a pre-deactivation refresh token back to life.
        reactivate = admin_patch_user(admin_access, user_id, {"isActive": True})
        assert reactivate.status_code == 200, reactivate.text
        resurrected = refresh_call(refresh2)
        check(
            failures,
            resurrected.status_code == 401,
            f"R2 resurrected a session after deactivate -> reactivate ({resurrected.status_code})",
        )
        assert_invariants(failures)
    else:
        t1 = env.spawn(
            lambda: admin_patch_user(admin_access, user_id, {"isActive": False}, gate=gate),
            "deactivate",
        )
        gate.wait_reached()
        t2 = env.spawn(lambda: refresh_call(refresh1), "refresh")
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        deactivate_resp = join_thread(t1)
        refresh_resp = join_thread(t2)
        assert deactivate_resp.status_code == 200, deactivate_resp.text
        assert refresh_resp.status_code == 401, refresh_resp.text

        failures = []
        assert_common_dead(env, user_id, failures)
        r1_now = token_row(env, refresh1)
        check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked")
        check(failures, r1_now is not None and r1_now.replaced_by_id is None, "deactivation created a rotation successor")
        check(failures, len(all_refresh_rows(env, user_id)) == 1, "deactivate-first interleaving created another refresh row")
        user = get_user(env, user_id)
        check(failures, user.is_active is False, "target user is still active")
        check(failures, me(access1).status_code == 401, "access token still works after deactivation")
        check(failures, refresh_call(refresh1).status_code == 401, "refresh token still works after deactivation")
        check(
            failures,
            terminal_auth(lab.session_id, user_id, jti1, 0).status_code == 401,
            "terminal authorization still works after deactivation",
        )
        reactivate = admin_patch_user(admin_access, user_id, {"isActive": True})
        assert reactivate.status_code == 200, reactivate.text
        check(failures, refresh_call(refresh1).status_code == 401, "old refresh token works after reactivation")
        assert_invariants(failures)


# ---------------------------------------------------------------------------
# 10. refresh vs admin role change
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["refresh", "role-change"])
def test_refresh_vs_admin_role_change(pg_env, first):
    env = pg_env
    make_user(env, "admin1", roles=("admin",))
    user_id = make_user(env, "student1", roles=("student",))
    ensure_role(env, "teacher")
    first_login = login("student1")
    assert first_login.status_code == 200, first_login.text
    access1 = first_login.json()["accessToken"]
    refresh1 = refresh_cookie(first_login)
    jti1 = decode_jwt(access1)["jti"]
    lab = make_lab_session(env, user_id)
    admin_login = login("admin1")
    assert admin_login.status_code == 200, admin_login.text
    admin_access = admin_login.json()["accessToken"]

    gate = env.new_gate()
    if first == "refresh":
        t1 = env.spawn(lambda: refresh_call(refresh1, gate=gate), "refresh")
        gate.wait_reached()
        t2 = env.spawn(
            lambda: admin_patch_user(admin_access, user_id, {"roles": ["teacher"]}),
            "role-change",
        )
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        refresh_resp = join_thread(t1)
        role_resp = join_thread(t2)
        assert refresh_resp.status_code == 200, refresh_resp.text
        assert role_resp.status_code == 200, role_resp.text

        access2 = refresh_resp.json()["accessToken"]
        refresh2 = refresh_cookie(refresh_resp)
        jti2 = decode_jwt(access2)["jti"]
        failures: list[str] = []
        r1_now = token_row(env, refresh1)
        r2_now = token_row(env, refresh2)
        check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked")
        check(failures, r2_now is not None, "successor R2 row is missing")
        if r1_now is not None and r2_now is not None:
            check(failures, r1_now.replaced_by_id == r2_now.id, "rotation chain R1 -> R2 is broken")
            check(failures, r2_now.parent_id == r1_now.id, "rotation chain R2.parent_id is broken")
            check(
                failures,
                r2_now.revoked_at is not None,
                "R2 is still valid: role change did not revoke the concurrently rotated successor",
            )
        s2 = auth_row(env, jti2)
        check(failures, s2 is not None and s2.revoked_at is not None, "S2 is still valid after role change")
        assert_common_dead(env, user_id, failures)
        user = get_user(env, user_id)
        check(failures, me(access2).status_code == 401, "access token A2 still accesses /me after role change")
        check(
            failures,
            terminal_auth(lab.session_id, user_id, jti2, user.epoch).status_code == 401,
            "terminal authorization for S2 still succeeds after role change",
        )
        surviving_refresh = refresh_call(refresh2)
        check(
            failures,
            surviving_refresh.status_code == 401,
            f"refresh with R2 still succeeds after role change ({surviving_refresh.status_code})",
        )
        assert_invariants(failures)
    else:
        t1 = env.spawn(
            lambda: admin_patch_user(admin_access, user_id, {"roles": ["teacher"]}, gate=gate),
            "role-change",
        )
        gate.wait_reached()
        t2 = env.spawn(lambda: refresh_call(refresh1), "refresh")
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        role_resp = join_thread(t1)
        refresh_resp = join_thread(t2)
        assert role_resp.status_code == 200, role_resp.text
        assert refresh_resp.status_code == 401, refresh_resp.text

        failures = []
        assert_common_dead(env, user_id, failures)
        r1_now = token_row(env, refresh1)
        check(failures, r1_now is not None and r1_now.revoked_at is not None, "R1 was not revoked")
        check(failures, r1_now is not None and r1_now.replaced_by_id is None, "role change created a rotation successor")
        check(failures, len(all_refresh_rows(env, user_id)) == 1, "role-change-first interleaving created another refresh row")
        check(failures, me(access1).status_code == 401, "access token still works after role change")
        check(failures, refresh_call(refresh1).status_code == 401, "refresh token still works after role change")
        check(
            failures,
            terminal_auth(lab.session_id, user_id, jti1, 0).status_code == 401,
            "terminal authorization still works after role change",
        )
        assert_invariants(failures)


# ---------------------------------------------------------------------------
# 11. terminal launch vs logout-all
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["launch", "logout-all"])
def test_terminal_launch_vs_logout_all(pg_env, first):
    env = pg_env
    user_id = make_user(env, "student1")
    tree = make_course_tree(env, user_id)
    first_login = login("student1")
    assert first_login.status_code == 200, first_login.text
    access1 = first_login.json()["accessToken"]
    refresh1 = refresh_cookie(first_login)
    jti1 = decode_jwt(access1)["jti"]

    gate = env.new_gate()
    if first == "launch":
        t1 = env.spawn(lambda: create_session(access1, tree.aq_id, gate=gate), "launch")
        gate.wait_reached()
        t2 = env.spawn(lambda: logout_call(refresh1, access1, all_devices=True), "logout-all")
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        launch_resp = join_thread(t1)
        logout_resp = join_thread(t2)
    else:
        t1 = env.spawn(
            lambda: logout_call(refresh1, access1, all_devices=True, gate=gate),
            "logout-all",
        )
        gate.wait_reached()
        # The launch runs while logout-all is paused before COMMIT.
        t2 = env.spawn(lambda: create_session(access1, tree.aq_id), "launch")
        # With the user-level lock, launch now waits for logout-all's user row
        # lock instead of running past the revocation.  Confirm the wait and
        # only then let logout-all commit.
        waiting, ungranted = wait_for_lock_wait(env.engine)
        assert waiting and ungranted >= 1
        gate.release.set()
        launch_resp = join_thread(t2)
        logout_resp = join_thread(t1)

    # When logout-all wins the race, rejecting the racing launch is an equally
    # valid (and safer) outcome than letting it commit and cleaning it up.
    assert launch_resp.status_code in {200, 401, 403, 409}, launch_resp.text
    assert logout_resp.status_code == 200, logout_resp.text
    launch_succeeded = launch_resp.status_code == 200
    launch_body = launch_resp.json() if launch_succeeded else None
    session_id = None
    if launch_succeeded:
        assert "terminalUrl" in launch_body, launch_body
        session_id = uuid.UUID(launch_body["id"])

    # Snapshot the DB state immediately after the two racing requests.  Do not
    # call another revoked-token refresh first: its strict-replay branch would
    # call terminate_user_sessions and mask the leak caused by the race.
    user = get_user(env, user_id)
    active_refresh, active_auth = active_counts(env, user_id)
    refresh_row = token_row(env, refresh1)
    remaining = active_lab_sessions(env, user_id)
    stop_calls_snapshot = list(env.calls["stop"])

    # Now exercise the public APIs that must reject the revoked credentials.
    me_status = me(access1).status_code
    refresh_status = refresh_call(refresh1).status_code
    terminal_status = None
    enter = None
    if session_id is not None:
        terminal_status = terminal_auth(session_id, user_id, jti1, 0).status_code
        enter = enter_terminal(launch_body["terminalUrl"])

    failures: list[str] = []
    check(failures, active_refresh == 0, f"{active_refresh} active refresh token(s) remain after logout-all")
    check(failures, active_auth == 0, f"{active_auth} active AuthSession(s) remain after logout-all")
    check(failures, user.epoch >= 1, f"session_epoch is {user.epoch}, expected >= 1")
    check(failures, refresh_row is not None and refresh_row.revoked_at is not None, "R1 was not revoked")
    check(failures, refresh_row is not None and refresh_row.replaced_by_id is None, "logout-all/launch rotated the refresh token")
    check(failures, me_status == 401, "access token still accesses /me after logout-all")
    check(failures, refresh_status == 401, "refresh token still works after logout-all")
    if session_id is not None:
        check(
            failures,
            terminal_status == 401,
            "terminal authorization for the revoked auth session still succeeds",
        )
        check(
            failures,
            enter.status_code == 401,
            f"terminal ticket issued by the racing launch is still accepted ({enter.status_code})",
        )
    if os.environ.get("PG_TEST_DEBUG") == "1":
        print(
            "launch-race debug:",
            {
                "first": first,
                "launch": launch_body,
                "epoch": user.epoch,
                "remaining": remaining,
                "stop_calls": stop_calls_snapshot,
            },
        )
    check(
        failures,
        remaining == [],
        f"active LabSession(s) remain after logout-all: {remaining}",
    )
    if session_id is not None:
        check(
            failures,
            any(stop_id == str(session_id) for stop_id, _node in stop_calls_snapshot),
            "the container of the racing launch was never stopped",
        )
    assert_invariants(failures)
