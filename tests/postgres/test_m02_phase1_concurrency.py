"""M02 Phase 1: identity / system-role / course-teacher consistency on real PostgreSQL.

All concurrency ordering is controlled by CommitGate and PostgreSQL row locks.
The polling helper only waits until a competing request has either finished or
blocked on a PostgreSQL lock; it never sleeps to guess which request wins.
"""
from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, text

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


def login(username: str, password: str = PASSWORD):
    response = http(
        "POST",
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN},
        json_body={"username": username, "password": password},
    )
    assert response.status_code == 200, response.text
    return response.json()["accessToken"]


def auth_headers(access: str):
    return {"Origin": ORIGIN, "Authorization": f"Bearer {access}"}


def ensure_role(env, code: str):
    with env.Session() as db:
        role = db.query(models.Role).filter(models.Role.code == code).first()
        if role is None:
            db.add(models.Role(code=code, name=code))
            db.commit()


@pytest.fixture(autouse=True)
def _standard_roles(pg_env):
    for code in ("student", "teacher", "admin"):
        ensure_role(pg_env, code)
    yield


def make_user(
    env,
    username: str,
    roles=("student",),
    *,
    password: str = PASSWORD,
    active: bool = True,
    must_change: bool = False,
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


def make_course(
    env,
    code: str | None = None,
    *,
    status: str = "active",
    teachers=(),
    students=(),
) -> uuid.UUID:
    with env.Session() as db:
        course = models.Course(
            code=code or f"C-{uuid.uuid4().hex[:10]}",
            title="M02 Phase1 Course",
            term="2026-2027-1",
            status=status,
        )
        db.add(course)
        db.flush()
        for user_id in teachers:
            db.add(models.Enrollment(course_id=course.id, user_id=user_id, role="teacher"))
        for user_id in students:
            db.add(models.Enrollment(course_id=course.id, user_id=user_id, role="student"))
        db.commit()
        return course.id


def patch_user(admin_access: str, target_id: uuid.UUID, payload: dict, gate=None):
    return http(
        "PATCH",
        f"/api/v1/admin/users/{target_id}",
        headers=auth_headers(admin_access),
        json_body=payload,
        gate=gate,
    )


def create_user(admin_access: str, payload: dict, gate=None):
    return http(
        "POST",
        "/api/v1/admin/users",
        headers=auth_headers(admin_access),
        json_body=payload,
        gate=gate,
    )


def add_course_teacher(admin_access: str, course_id: uuid.UUID, user_id: uuid.UUID, gate=None):
    return http(
        "POST",
        f"/api/v1/courses/{course_id}/teachers",
        headers=auth_headers(admin_access),
        json_body={"userId": str(user_id)},
        gate=gate,
    )


def remove_course_teacher(
    admin_access: str,
    course_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    confirm_last: bool = False,
    gate=None,
):
    suffix = "?confirmRemoveLast=true" if confirm_last else ""
    return http(
        "DELETE",
        f"/api/v1/courses/{course_id}/teachers/{user_id}{suffix}",
        headers=auth_headers(admin_access),
        gate=gate,
    )


def user_role_codes(env, user_id: uuid.UUID) -> set[str]:
    with env.Session() as db:
        return {
            row[0]
            for row in db.query(models.Role.code)
            .join(models.UserRole, models.UserRole.role_id == models.Role.id)
            .filter(models.UserRole.user_id == user_id)
            .all()
        }


def enrollment_role(env, course_id: uuid.UUID, user_id: uuid.UUID) -> str | None:
    with env.Session() as db:
        row = (
            db.query(models.Enrollment)
            .filter(models.Enrollment.course_id == course_id, models.Enrollment.user_id == user_id)
            .one_or_none()
        )
        return row.role if row is not None else None


def active_admin_count(env) -> int:
    with env.Session() as db:
        return int(
            db.query(func.count(models.User.id))
            .join(models.UserRole, models.UserRole.user_id == models.User.id)
            .join(models.Role, models.Role.id == models.UserRole.role_id)
            .filter(models.Role.code == "admin", models.User.is_active.is_(True))
            .scalar()
            or 0
        )


def effective_teacher_count(env, course_id: uuid.UUID) -> int:
    with env.Session() as db:
        return int(
            db.query(func.count(func.distinct(models.User.id)))
            .join(models.Enrollment, models.Enrollment.user_id == models.User.id)
            .join(models.UserRole, models.UserRole.user_id == models.User.id)
            .join(models.Role, models.Role.id == models.UserRole.role_id)
            .filter(
                models.Enrollment.course_id == course_id,
                models.Enrollment.role == "teacher",
                models.User.is_active.is_(True),
                models.Role.code == "teacher",
            )
            .scalar()
            or 0
        )


def wait_for_blocked_or_finished(thread, env, timeout: float = 15.0) -> str:
    """Return once the competing request is blocked on a PG lock or has finished."""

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


# ---------------------------------------------------------------------------
# Admin-set concurrency
# ---------------------------------------------------------------------------


def test_two_admins_mutually_deactivating_keep_one_active(pg_env):
    env = pg_env
    admin_a = make_user(env, "admin-a", roles=("admin",))
    admin_b = make_user(env, "admin-b", roles=("admin",))
    token_a = login("admin-a")
    token_b = login("admin-b")
    gate = env.new_gate()

    first = env.spawn(
        lambda: patch_user(token_a, admin_b, {"isActive": False}, gate=gate),
        "deactivate-admin-b",
    )
    gate.wait_reached()
    second = env.spawn(
        lambda: patch_user(token_b, admin_a, {"isActive": False}),
        "deactivate-admin-a",
    )
    wait_for_blocked_or_finished(second, env)
    gate.release.set()
    first_response = join_thread(first)
    second_response = join_thread(second)

    assert first_response.status_code == 200
    assert second_response.status_code in {400, 409}, second_response.text
    assert active_admin_count(env) == 1


def test_two_admins_mutually_demoting_keep_one_active(pg_env):
    env = pg_env
    admin_a = make_user(env, "admin-a", roles=("admin",))
    admin_b = make_user(env, "admin-b", roles=("admin",))
    token_a = login("admin-a")
    token_b = login("admin-b")
    gate = env.new_gate()

    first = env.spawn(
        lambda: patch_user(token_a, admin_b, {"roles": ["student"]}, gate=gate),
        "demote-admin-b",
    )
    gate.wait_reached()
    second = env.spawn(
        lambda: patch_user(token_b, admin_a, {"roles": ["student"]}),
        "demote-admin-a",
    )
    wait_for_blocked_or_finished(second, env)
    gate.release.set()
    first_response = join_thread(first)
    second_response = join_thread(second)

    assert first_response.status_code == 200
    assert second_response.status_code in {400, 409}, second_response.text
    assert active_admin_count(env) == 1
    assert "admin" in user_role_codes(env, admin_a)


def test_creating_admin_serializes_with_last_admin_self_demotion(pg_env):
    env = pg_env
    admin_a = make_user(env, "admin-a", roles=("admin",))
    token_a = login("admin-a")
    gate = env.new_gate()

    first = env.spawn(
        lambda: create_user(
            token_a,
            {"username": "admin-b", "displayName": "Admin B", "roles": ["admin"]},
            gate=gate,
        ),
        "create-admin-b",
    )
    gate.wait_reached()
    second = env.spawn(
        lambda: patch_user(token_a, admin_a, {"roles": ["student"]}),
        "demote-last-admin",
    )
    wait_for_blocked_or_finished(second, env)
    gate.release.set()
    create_response = join_thread(first)
    demote_response = join_thread(second)

    assert create_response.status_code == 201, create_response.text
    assert demote_response.status_code == 200, demote_response.text
    assert active_admin_count(env) == 1
    assert "admin" not in user_role_codes(env, admin_a)


def test_granting_admin_role_serializes_with_last_admin_self_demotion(pg_env):
    env = pg_env
    admin_a = make_user(env, "admin-a", roles=("admin",))
    target = make_user(env, "future-admin", roles=("teacher",))
    token_a = login("admin-a")
    gate = env.new_gate()

    first = env.spawn(
        lambda: patch_user(token_a, target, {"roles": ["teacher", "admin"]}, gate=gate),
        "grant-admin",
    )
    gate.wait_reached()
    second = env.spawn(
        lambda: patch_user(token_a, admin_a, {"roles": ["teacher"]}),
        "demote-last-admin",
    )
    wait_for_blocked_or_finished(second, env)
    gate.release.set()
    grant_response = join_thread(first)
    demote_response = join_thread(second)

    assert grant_response.status_code == 200, grant_response.text
    assert demote_response.status_code == 200, demote_response.text
    assert active_admin_count(env) == 1
    assert "admin" in user_role_codes(env, target)
    assert "admin" not in user_role_codes(env, admin_a)


# ---------------------------------------------------------------------------
# Teacher role / assignment races
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["demote", "assign"])
def test_teacher_demotion_vs_assignment_never_leaves_invalid_teacher_enrollment(pg_env, first):
    env = pg_env
    admin = make_user(env, "admin-a", roles=("admin",))
    teacher = make_user(env, "teacher-1", roles=("teacher",))
    course = make_course(env, teachers=())
    token = login("admin-a")
    gate = env.new_gate()

    if first == "demote":
        t1 = env.spawn(
            lambda: patch_user(token, teacher, {"roles": ["student"]}, gate=gate),
            "demote-teacher",
        )
        gate.wait_reached()
        t2 = env.spawn(
            lambda: add_course_teacher(token, course, teacher),
            "assign-teacher",
        )
    else:
        t1 = env.spawn(
            lambda: add_course_teacher(token, course, teacher, gate=gate),
            "assign-teacher",
        )
        gate.wait_reached()
        t2 = env.spawn(
            lambda: patch_user(token, teacher, {"roles": ["student"]}),
            "demote-teacher",
        )
    wait_for_blocked_or_finished(t2, env)
    gate.release.set()
    r1 = join_thread(t1)
    r2 = join_thread(t2)

    if first == "demote":
        assert r1.status_code == 200, r1.text
        assert r2.status_code in {400, 409}, r2.text
        assert user_role_codes(env, teacher) == {"student"}
        assert enrollment_role(env, course, teacher) is None
    else:
        assert r1.status_code == 200, r1.text
        assert r2.status_code in {400, 409}, r2.text
        assert "teacher" in user_role_codes(env, teacher)
        assert enrollment_role(env, course, teacher) == "teacher"


def test_deactivation_first_rejects_concurrent_teacher_assignment(pg_env):
    env = pg_env
    admin = make_user(env, "admin-a", roles=("admin",))
    teacher = make_user(env, "teacher-1", roles=("teacher",))
    course = make_course(env, teachers=())
    token = login("admin-a")
    gate = env.new_gate()

    first = env.spawn(
        lambda: patch_user(token, teacher, {"isActive": False}, gate=gate),
        "deactivate-teacher",
    )
    gate.wait_reached()
    second = env.spawn(
        lambda: add_course_teacher(token, course, teacher),
        "assign-teacher",
    )
    wait_for_blocked_or_finished(second, env)
    gate.release.set()
    deactivate_response = join_thread(first)
    assign_response = join_thread(second)

    assert deactivate_response.status_code == 200, deactivate_response.text
    assert assign_response.status_code == 400, assign_response.text
    assert enrollment_role(env, course, teacher) is None
    with env.Session() as db:
        assert db.get(models.User, teacher).is_active is False


def test_assignment_first_then_deactivation_retains_enrollment_history(pg_env):
    env = pg_env
    admin = make_user(env, "admin-a", roles=("admin",))
    teacher = make_user(env, "teacher-1", roles=("teacher",))
    course = make_course(env, teachers=())
    token = login("admin-a")
    gate = env.new_gate()

    first = env.spawn(
        lambda: add_course_teacher(token, course, teacher, gate=gate),
        "assign-teacher",
    )
    gate.wait_reached()
    second = env.spawn(
        lambda: patch_user(token, teacher, {"isActive": False}),
        "deactivate-teacher",
    )
    wait_for_blocked_or_finished(second, env)
    gate.release.set()
    assign_response = join_thread(first)
    deactivate_response = join_thread(second)

    assert assign_response.status_code == 200, assign_response.text
    assert deactivate_response.status_code == 200, deactivate_response.text
    assert enrollment_role(env, course, teacher) == "teacher"
    with env.Session() as db:
        assert db.get(models.User, teacher).is_active is False


# ---------------------------------------------------------------------------
# Last course teacher races
# ---------------------------------------------------------------------------


def test_two_admins_removing_two_teachers_keep_one_effective_teacher(pg_env):
    env = pg_env
    admin_a = make_user(env, "admin-a", roles=("admin",))
    make_user(env, "admin-b", roles=("admin",))
    teacher_a = make_user(env, "teacher-a", roles=("teacher",))
    teacher_b = make_user(env, "teacher-b", roles=("teacher",))
    course = make_course(env, teachers=(teacher_a, teacher_b))
    token_a = login("admin-a")
    token_b = login("admin-b")
    gate = env.new_gate()

    first = env.spawn(
        lambda: remove_course_teacher(token_a, course, teacher_a, gate=gate),
        "remove-teacher-a",
    )
    gate.wait_reached()
    second = env.spawn(
        lambda: remove_course_teacher(token_b, course, teacher_b),
        "remove-teacher-b",
    )
    wait_for_blocked_or_finished(second, env)
    gate.release.set()
    first_response = join_thread(first)
    second_response = join_thread(second)

    assert first_response.status_code == 200, first_response.text
    assert second_response.status_code in {409, 400}, second_response.text
    assert effective_teacher_count(env, course) == 1
    assert enrollment_role(env, course, teacher_b) == "teacher"
    assert enrollment_role(env, course, teacher_a) is None


def test_teacher_demotion_serializes_with_last_teacher_removal(pg_env):
    env = pg_env
    admin_a = make_user(env, "admin-a", roles=("admin",))
    make_user(env, "admin-b", roles=("admin",))
    teacher = make_user(env, "teacher-1", roles=("teacher",))
    course = make_course(env, teachers=(teacher,))
    token_a = login("admin-a")
    token_b = login("admin-b")
    gate = env.new_gate()

    first = env.spawn(
        lambda: remove_course_teacher(
            token_a, course, teacher, confirm_last=True, gate=gate
        ),
        "remove-last-teacher",
    )
    gate.wait_reached()
    second = env.spawn(
        lambda: patch_user(token_b, teacher, {"roles": ["student"]}),
        "demote-teacher",
    )
    wait_for_blocked_or_finished(second, env)
    gate.release.set()
    remove_response = join_thread(first)
    demote_response = join_thread(second)

    assert remove_response.status_code == 200, remove_response.text
    assert demote_response.status_code == 200, demote_response.text
    assert user_role_codes(env, teacher) == {"student"}
    assert enrollment_role(env, course, teacher) is None


# ---------------------------------------------------------------------------
# Sequential policy / permission checks
# ---------------------------------------------------------------------------


def test_deactivated_teacher_retains_enrollment_but_loses_permissions(pg_env):
    from app.modules.courses.service import can_manage_roster, is_course_teacher

    env = pg_env
    make_user(env, "admin-a", roles=("admin",))
    teacher = make_user(env, "teacher-1", roles=("teacher",))
    course = make_course(env, teachers=(teacher,))
    admin_token = login("admin-a")
    teacher_token = login("teacher-1")

    deactivated = patch_user(admin_token, teacher, {"isActive": False})
    assert deactivated.status_code == 200, deactivated.text
    assert enrollment_role(env, course, teacher) == "teacher"
    assert user_role_codes(env, teacher) == {"teacher"}
    assert http("GET", "/api/v1/courses", headers=auth_headers(teacher_token)).status_code == 401
    assert (
        http("GET", f"/api/v1/courses/{course}/roster", headers=auth_headers(teacher_token)).status_code
        == 401
    )
    assert (
        http(
            "POST",
            f"/api/v1/courses/{course}/teachers",
            headers=auth_headers(teacher_token),
            json_body={"userId": str(teacher)},
        ).status_code
        == 401
    )
    with env.Session() as db:
        user = db.get(models.User, teacher)
        db_course = db.get(models.Course, course)
        assert can_manage_roster(db, user, db_course) is False
        assert is_course_teacher(db, teacher, course) is False

    reactivated = patch_user(admin_token, teacher, {"isActive": True})
    assert reactivated.status_code == 200, reactivated.text
    assert user_role_codes(env, teacher) == {"teacher"}
    assert enrollment_role(env, course, teacher) == "teacher"
    new_token = login("teacher-1")
    courses = http("GET", "/api/v1/courses", headers=auth_headers(new_token)).json()
    current = next(row for row in courses if row["id"] == str(course))
    assert current["courseRole"] == "teacher"
    assert current["canImportRoster"] is True


def test_teacher_demotion_requires_removing_all_course_teacher_relations(pg_env):
    env = pg_env
    make_user(env, "admin-a", roles=("admin",))
    teacher = make_user(env, "teacher-1", roles=("teacher",))
    course_one = make_course(env, teachers=(teacher,))
    course_two = make_course(env, teachers=(teacher,))
    with env.Session() as db:
        history = models.Assignment(
            course_id=course_one,
            title="History Assignment",
            status="published",
        )
        db.add(history)
        db.commit()
        history_id = history.id
    token = login("admin-a")

    rejected = patch_user(token, teacher, {"roles": ["student"]})
    assert rejected.status_code == 409, rejected.text
    detail = str(rejected.json().get("detail", "")).lower()
    assert "teacher" in detail and "course" in detail
    assert user_role_codes(env, teacher) == {"teacher"}
    assert enrollment_role(env, course_one, teacher) == "teacher"
    assert enrollment_role(env, course_two, teacher) == "teacher"

    first_remove = remove_course_teacher(token, course_one, teacher, confirm_last=True)
    assert first_remove.status_code == 200, first_remove.text
    still_rejected = patch_user(token, teacher, {"roles": ["student"]})
    assert still_rejected.status_code == 409, still_rejected.text
    assert enrollment_role(env, course_two, teacher) == "teacher"

    second_remove = remove_course_teacher(token, course_two, teacher, confirm_last=True)
    assert second_remove.status_code == 200, second_remove.text
    demoted = patch_user(token, teacher, {"roles": ["student"]})
    assert demoted.status_code == 200, demoted.text
    assert user_role_codes(env, teacher) == {"student"}
    assert enrollment_role(env, course_one, teacher) is None
    assert enrollment_role(env, course_two, teacher) is None
    with env.Session() as db:
        assert db.get(models.Course, course_one) is not None
        assert db.get(models.Assignment, history_id) is not None


def test_inactive_teacher_is_not_counted_for_last_teacher_guard(pg_env):
    env = pg_env
    make_user(env, "admin-a", roles=("admin",))
    active_teacher = make_user(env, "teacher-active", roles=("teacher",))
    inactive_teacher = make_user(env, "teacher-inactive", roles=("teacher",))
    course = make_course(env, teachers=(active_teacher, inactive_teacher))
    token = login("admin-a")

    assert patch_user(token, inactive_teacher, {"isActive": False}).status_code == 200
    assert enrollment_role(env, course, inactive_teacher) == "teacher"
    assert effective_teacher_count(env, course) == 1

    guard = remove_course_teacher(token, course, active_teacher)
    assert guard.status_code == 409, guard.text
    assert enrollment_role(env, course, active_teacher) == "teacher"
    assert enrollment_role(env, course, inactive_teacher) == "teacher"

    removed = remove_course_teacher(token, course, active_teacher, confirm_last=True)
    assert removed.status_code == 200, removed.text
    assert enrollment_role(env, course, active_teacher) is None
    assert enrollment_role(env, course, inactive_teacher) == "teacher"
    assert effective_teacher_count(env, course) == 0
