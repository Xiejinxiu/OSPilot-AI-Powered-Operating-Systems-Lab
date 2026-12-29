from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.models as m  # noqa: E402
import app.modules.courses.router as courses_router  # noqa: E402
from app.security import hash_password, verify_password  # noqa: E402

pytestmark = pytest.mark.postgres
ORIGIN = "http://testserver"
PASSWORD = "password123"


def _ensure_role(env, code: str):
    with env.Session() as db:
        role = db.query(m.Role).filter(m.Role.code == code).first()
        if role is None:
            role = m.Role(code=code, name=code)
            db.add(role)
            db.commit()
        return role.id


def _create_roles_and_admin(env):
    role_ids = {code: _ensure_role(env, code) for code in ("student", "teacher", "admin")}
    with env.Session() as db:
        admin = m.User(
            username="roster-admin",
            display_name="Roster Admin",
            password_hash=hash_password(PASSWORD),
            must_change_password=False,
            is_active=True,
        )
        db.add(admin)
        db.flush()
        db.add(m.UserRole(user_id=admin.id, role_id=role_ids["admin"]))
        db.commit()
        admin_id = admin.id
    return role_ids, admin_id


def _create_course(env, code="R01-001", status="active"):
    with env.Session() as db:
        course = m.Course(code=code, title="R01 Course", term="2025-2026-1", status=status)
        db.add(course)
        db.commit()
        return course.id


def _login(client, username):
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN},
        json={"username": username, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    return response.json()["accessToken"]


def _headers(token):
    return {"Origin": ORIGIN, "Authorization": f"Bearer {token}"}


def _import_roster(client, course_id, token, csv_text, mode="safe"):
    return client.post(
        f"/api/v1/courses/{course_id}/roster/import",
        headers=_headers(token),
        data={"mode": mode},
        files={"file": ("roster.csv", csv_text.encode("utf-8"), "text/csv")},
    )


def _student_row(env, username):
    with env.Session() as db:
        user = db.query(m.User).filter(m.User.username == username).one_or_none()
        if user is None:
            return None, [], []
        roles = [
            code
            for (code,) in db.query(m.Role.code)
            .join(m.UserRole, m.UserRole.role_id == m.Role.id)
            .filter(m.UserRole.user_id == user.id)
            .all()
        ]
        enrollments = [
            (row.course_id, row.role)
            for row in db.query(m.Enrollment).filter(m.Enrollment.user_id == user.id).all()
        ]
        return user, sorted(roles), enrollments


def test_roster_import_provisions_accounts_through_m01_commands_real_postgres(pg_env, monkeypatch):
    role_ids, _ = _create_roles_and_admin(pg_env)
    course_id = _create_course(pg_env)
    client = TestClient(pg_env.app)
    try:
        token = _login(client, "roster-admin")
        calls = []
        original = courses_router.provision_roster_student_account

        def spy(db, *, username, display_name):
            calls.append((username, display_name))
            return original(db, username=username, display_name=display_name)

        monkeypatch.setattr(courses_router, "provision_roster_student_account", spy)
        response = _import_roster(
            client,
            course_id,
            token,
            "student_no,name\nS1001,Student One\nS1002,Student Two\n",
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert calls == [("S1001", "Student One"), ("S1002", "Student Two")]
        assert body["createdCount"] == 2
        assert body["enrolled"] == 2
        assert body["existing"] == 0
        created = {row["username"]: row["initialPassword"] for row in body["created"]}
        assert set(created) == {"S1001", "S1002"}

        for username in ("S1001", "S1002"):
            user, roles, enrollments = _student_row(pg_env, username)
            assert user is not None
            assert user.must_change_password is True
            assert verify_password(created[username], user.password_hash)
            assert roles == ["student"]
            assert enrollments == [(course_id, "student")]
    finally:
        client.close()


def test_roster_import_update_profile_uses_m01_display_name_command_real_postgres(pg_env, monkeypatch):
    role_ids, _ = _create_roles_and_admin(pg_env)
    course_id = _create_course(pg_env)
    with pg_env.Session() as db:
        student = m.User(
            username="S2001",
            display_name="Old Name",
            password_hash="not-used",
            must_change_password=False,
            is_active=True,
        )
        db.add(student)
        db.flush()
        db.add(m.UserRole(user_id=student.id, role_id=role_ids["student"]))
        db.add(m.Enrollment(course_id=course_id, user_id=student.id, role="student"))
        db.commit()

    client = TestClient(pg_env.app)
    try:
        token = _login(client, "roster-admin")
        calls = []
        original = courses_router.update_account_display_name

        def spy(db, user, *, display_name):
            calls.append((user.username, display_name))
            return original(db, user, display_name=display_name)

        monkeypatch.setattr(courses_router, "update_account_display_name", spy)
        response = _import_roster(
            client,
            course_id,
            token,
            "student_no,name\nS2001,New Name\n",
            mode="update_profile",
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert calls == [("S2001", "New Name")]
        assert body["createdCount"] == 0
        assert body["updated"] == 1
        assert body["existing"] == 1
        assert body["enrolled"] == 0

        user, roles, enrollments = _student_row(pg_env, "S2001")
        assert user.display_name == "New Name"
        assert roles == ["student"]
        assert enrollments == [(course_id, "student")]
    finally:
        client.close()


def test_roster_import_rolls_back_m01_account_when_later_step_fails_real_postgres(pg_env, monkeypatch):
    _ensure_role(pg_env, "admin")
    _ensure_role(pg_env, "student")
    _ensure_role(pg_env, "teacher")
    with pg_env.Session() as db:
        admin = m.User(
            username="rollback-admin",
            display_name="Rollback Admin",
            password_hash=hash_password(PASSWORD),
            must_change_password=False,
            is_active=True,
        )
        db.add(admin)
        db.flush()
        admin_role = db.query(m.Role).filter(m.Role.code == "admin").one()
        db.add(m.UserRole(user_id=admin.id, role_id=admin_role.id))
        db.commit()
    course_id = _create_course(pg_env, code="R01-ROLLBACK")

    def boom(*args, **kwargs):
        raise RuntimeError("forced audit failure")

    monkeypatch.setattr(courses_router, "audit", boom)
    client = TestClient(pg_env.app, raise_server_exceptions=False)
    try:
        token = _login(client, "rollback-admin")
        response = _import_roster(
            client,
            course_id,
            token,
            "student_no,name\nS3001,Rollback Student\n",
        )
        assert response.status_code == 500, response.text

        user, roles, enrollments = _student_row(pg_env, "S3001")
        assert user is None
        assert roles == []
        assert enrollments == []
    finally:
        client.close()
