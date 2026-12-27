"""M02 acceptance flows: users, roles, courses, roster and visibility.

These tests exercise the real FastAPI routes and SQLAlchemy session against an
in-memory SQLite database.  They deliberately cover the boundaries that the
older fake-DB permission tests cannot see: duplicate writes, CSV parsing and
the actual enrollments behind ``/me`` and ``/courses``.
"""
import sys
import uuid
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
from app.db import Base  # noqa: E402
from app.main import app  # noqa: E402
from app.security import get_db, hash_password  # noqa: E402

ORIGIN = "http://testserver"
PASSWORD = "password123"
DEFAULT_TERM = "2026-2027-1"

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
def m02_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine, tables=TABLES)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)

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


def make_user(env, username, roles=("student",), *, password=PASSWORD, active=True):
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
            must_change_password=False,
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


def bearer(token):
    return {"Origin": ORIGIN, "Authorization": f"Bearer {token}"}


def create_course(env, token, code, title, term="2026-2027-1"):
    return env.client.post(
        "/api/v1/courses",
        headers={**bearer(token), "Content-Type": "application/json"},
        json={"code": code, "title": title, "term": term},
    )


def enroll(env, course_id, user_id, role="student"):
    with env.Session() as db:
        db.add(
            models.Enrollment(
                course_id=uuid.UUID(course_id),
                user_id=user_id,
                role=role,
            )
        )
        db.commit()


def test_admin_user_lifecycle_role_list_and_permissions(m02_env):
    env = m02_env
    ensure_roles(env, ["student", "teacher", "admin"])
    admin_id = make_user(env, "admin1", roles=("admin",))
    teacher_id = make_user(env, "teacher1", roles=("teacher",))
    admin_token = login(env, "admin1").json()["accessToken"]
    admin_headers = bearer(admin_token)
    teacher_token = login(env, "teacher1").json()["accessToken"]
    teacher_headers = bearer(teacher_token)

    roles = env.client.get("/api/v1/admin/roles", headers=admin_headers)
    assert roles.status_code == 200
    assert {row["code"] for row in roles.json()} == {"student", "teacher", "admin"}
    assert all(row["id"] and row["name"] for row in roles.json())

    # Teachers and students cannot read or mutate platform accounts/roles.
    assert env.client.get("/api/v1/admin/users", headers=teacher_headers).status_code == 403
    assert env.client.get("/api/v1/admin/roles", headers=teacher_headers).status_code == 403
    assert (
        env.client.post(
            "/api/v1/admin/users",
            headers={**teacher_headers, "Content-Type": "application/json"},
            json={"username": "x", "displayName": "X", "roles": ["student"]},
        ).status_code
        == 403
    )
    assert (
        env.client.patch(
            f"/api/v1/admin/users/{teacher_id}",
            headers={**teacher_headers, "Content-Type": "application/json"},
            json={"displayName": "Changed"},
        ).status_code
        == 403
    )
    # Teachers may reset students in their own courses, not platform accounts.
    assert (
        env.client.post(
            f"/api/v1/users/{admin_id}/reset-password",
            headers=teacher_headers,
        ).status_code
        == 403
    )
    reset_teacher = env.client.post(
        f"/api/v1/users/{teacher_id}/reset-password",
        headers=admin_headers,
    )
    assert reset_teacher.status_code == 200
    assert reset_teacher.json()["mustChangePassword"] is True
    assert len(reset_teacher.json()["temporaryPassword"]) >= 12
    assert env.client.get("/api/v1/me", headers=bearer(teacher_token)).status_code == 401
    assert login(env, "teacher1", PASSWORD).status_code == 401
    teacher_relogin = login(env, "teacher1", reset_teacher.json()["temporaryPassword"])
    assert teacher_relogin.status_code == 200
    assert teacher_relogin.json()["user"]["mustChangePassword"] is True

    # Blank values and unknown roles are rejected before any row is written.
    for payload in (
        {"username": "blankname", "displayName": "   ", "roles": ["student"]},
        {"username": "badrole", "displayName": "Bad Role", "roles": ["owner"]},
        {"username": "norole", "displayName": "No Role", "roles": []},
    ):
        response = env.client.post(
            "/api/v1/admin/users",
            headers={**admin_headers, "Content-Type": "application/json"},
            json=payload,
        )
        assert response.status_code in {400, 422}
    with env.Session() as db:
        assert db.query(models.User).filter(models.User.username == "blankname").first() is None

    created = env.client.post(
        "/api/v1/admin/users",
        headers={**admin_headers, "Content-Type": "application/json"},
        json={"username": " newstudent ", "displayName": " New Student ", "roles": ["student"]},
    )
    assert created.status_code == 201
    created_body = created.json()
    assert created_body["username"] == "newstudent"
    assert created_body["displayName"] == "New Student"
    assert created_body["isActive"] is True
    assert created_body["mustChangePassword"] is True
    assert created_body["roles"] == ["student"]
    temporary_password = created_body["temporaryPassword"]
    assert len(temporary_password) >= 12

    duplicate = env.client.post(
        "/api/v1/admin/users",
        headers={**admin_headers, "Content-Type": "application/json"},
        json={"username": " newstudent ", "displayName": "Someone Else", "roles": ["teacher"]},
    )
    assert duplicate.status_code == 409

    listed = env.client.get("/api/v1/admin/users", headers=admin_headers)
    assert listed.status_code == 200
    assert {row["username"] for row in listed.json()} == {"admin1", "teacher1", "newstudent"}

    new_login = login(env, "newstudent", temporary_password)
    assert new_login.status_code == 200
    new_token = new_login.json()["accessToken"]

    target_id = created_body["id"]
    blank_rename = env.client.patch(
        f"/api/v1/admin/users/{target_id}",
        headers={**admin_headers, "Content-Type": "application/json"},
        json={"displayName": "   "},
    )
    assert blank_rename.status_code in {400, 422}

    updated = env.client.patch(
        f"/api/v1/admin/users/{target_id}",
        headers={**admin_headers, "Content-Type": "application/json"},
        json={"displayName": " Renamed Student ", "roles": ["teacher", "student"], "isActive": False},
    )
    assert updated.status_code == 200
    updated_body = updated.json()
    assert updated_body["displayName"] == "Renamed Student"
    assert updated_body["roles"] == ["student", "teacher"]
    assert updated_body["isActive"] is False
    # Deactivation revokes existing access immediately.
    assert env.client.get("/api/v1/me", headers=bearer(new_token)).status_code == 401
    assert login(env, "newstudent", temporary_password).status_code == 401

    reactivated = env.client.patch(
        f"/api/v1/admin/users/{target_id}",
        headers={**admin_headers, "Content-Type": "application/json"},
        json={"displayName": "Renamed Student", "roles": ["student"], "isActive": True},
    )
    assert reactivated.status_code == 200
    assert reactivated.json()["isActive"] is True
    assert reactivated.json()["roles"] == ["student"]
    # The reset/re-enable did not silently change the stored password.
    assert login(env, "newstudent", temporary_password).status_code == 200

    # The last active administrator cannot deactivate or demote themselves.
    assert (
        env.client.patch(
            f"/api/v1/admin/users/{admin_id}",
            headers={**admin_headers, "Content-Type": "application/json"},
            json={"isActive": False},
        ).status_code
        == 400
    )
    assert (
        env.client.patch(
            f"/api/v1/admin/users/{admin_id}",
            headers={**admin_headers, "Content-Type": "application/json"},
            json={"roles": ["teacher"]},
        ).status_code
        == 400
    )


def test_course_create_validation_and_visibility(m02_env):
    env = m02_env
    ensure_roles(env, ["student", "teacher", "admin"])
    make_user(env, "admin1", roles=("admin",))
    teacher_id = make_user(env, "teacher1", roles=("teacher",))
    student1_id = make_user(env, "student1")
    student2_id = make_user(env, "student2")
    admin_token = login(env, "admin1").json()["accessToken"]
    teacher_token = login(env, "teacher1").json()["accessToken"]
    student1_token = login(env, "student1").json()["accessToken"]
    student2_token = login(env, "student2").json()["accessToken"]

    first = create_course(env, admin_token, " OS101 ", " Operating Systems ", "")
    assert first.status_code == 200
    assert first.json()["code"] == "OS101"
    assert first.json()["title"] == "Operating Systems"
    assert first.json()["term"] == DEFAULT_TERM
    first_id = first.json()["id"]
    second = create_course(env, admin_token, "OS102", "Distributed Systems", "2026-2027-2")
    assert second.status_code == 200
    second_id = second.json()["id"]

    duplicate = create_course(env, admin_token, " OS101 ", "Duplicate", DEFAULT_TERM)
    assert duplicate.status_code == 409
    for code, title, term in (
        ("   ", "No Code", DEFAULT_TERM),
        ("OS103", "   ", DEFAULT_TERM),
        ("OS104", "Long Term", "x" * 65),
    ):
        response = create_course(env, admin_token, code, title, term)
        assert response.status_code == 400

    # Course creation stays administrator-only; roster operations are not.
    teacher_create = create_course(env, teacher_token, "OS201", "Teacher Course")
    assert teacher_create.status_code == 403
    assert create_course(env, student1_token, "OS202", "Student Course").status_code == 403

    enroll(env, first_id, teacher_id, "teacher")
    enroll(env, first_id, student1_id, "student")
    enroll(env, second_id, student2_id, "student")

    teacher_courses = env.client.get("/api/v1/courses", headers=bearer(teacher_token))
    assert teacher_courses.status_code == 200
    assert {row["id"] for row in teacher_courses.json()} == {first_id, second_id}
    teacher_course_by_id = {row["id"]: row for row in teacher_courses.json()}
    assert teacher_course_by_id[first_id]["systemRoles"] == ["teacher"]
    assert teacher_course_by_id[first_id]["courseRole"] == "teacher"
    assert teacher_course_by_id[first_id]["canImportRoster"] is True
    assert teacher_course_by_id[second_id]["courseRole"] is None
    assert teacher_course_by_id[second_id]["canImportRoster"] is False
    admin_courses = env.client.get("/api/v1/courses", headers=bearer(admin_token))
    assert {tuple(row["systemRoles"]) for row in admin_courses.json()} == {("admin",)}
    assert {row["courseRole"] for row in admin_courses.json()} == {None}
    assert all(row["canImportRoster"] for row in admin_courses.json())

    student1_courses = env.client.get("/api/v1/courses", headers=bearer(student1_token))
    assert student1_courses.status_code == 200
    assert student1_courses.json() == [
        {
            "id": first_id,
            "code": "OS101",
            "title": "Operating Systems",
            "term": DEFAULT_TERM,
            "status": "active",
            "systemRoles": ["student"],
            "courseRole": "student",
            "role": "student",
            "canImportRoster": False,
        }
    ]
    me = env.client.get("/api/v1/me", headers=bearer(student1_token))
    assert me.status_code == 200
    assert me.json()["courses"] == student1_courses.json()
    assert me.json()["user"]["roles"] == ["student"]

    student2_courses = env.client.get("/api/v1/courses", headers=bearer(student2_token))
    assert [row["id"] for row in student2_courses.json()] == [second_id]

    roster = env.client.get(f"/api/v1/courses/{first_id}/roster", headers=bearer(teacher_token))
    assert roster.status_code == 200
    roster_users = {row["username"] for row in roster.json()}
    assert {"teacher1", "student1"}.issubset(roster_users)
    assert "student2" not in roster_users
    assert (
        env.client.get(f"/api/v1/courses/{uuid.uuid4()}/roster", headers=bearer(teacher_token)).status_code
        == 404
    )
    assert (
        env.client.get(f"/api/v1/courses/{first_id}/roster", headers=bearer(student1_token)).status_code
        == 403
    )


def test_roster_import_is_idempotent_and_links_existing_accounts(m02_env):
    env = m02_env
    ensure_roles(env, ["student", "teacher", "admin"])
    make_user(env, "admin1", roles=("admin",))
    teacher_id = make_user(env, "teacher1", roles=("teacher",))
    existing_id = make_user(env, "S100")
    with env.Session() as db:
        account = db.get(models.User, existing_id)
        account.display_name = "Old Name"
        db.commit()
    admin_token = login(env, "admin1").json()["accessToken"]
    teacher_token = login(env, "teacher1").json()["accessToken"]
    student_token = login(env, "S100").json()["accessToken"]
    course = create_course(env, admin_token, "OS101", "Operating Systems")
    course_id = course.json()["id"]
    enroll(env, course_id, teacher_id, "teacher")

    csv_body = (
        " student_no , name \n"
        "S001,Alice\n"
        "S001,Alice Updated\n"
        "\n"
        "S100,Existing Updated\n"
    ).encode("utf-8-sig")

    def import_roster(token, body=csv_body, target=None):
        return env.client.post(
            f"/api/v1/courses/{target or course_id}/roster/import",
            headers=bearer(token),
            files={"file": ("roster.csv", body, "text/csv")},
        )

    # Students cannot import rosters, and a missing course is not silently empty.
    assert import_roster(student_token).status_code == 403
    assert import_roster(teacher_token, target=str(uuid.uuid4())).status_code == 404

    first = import_roster(teacher_token)
    assert first.status_code == 200
    first_body = first.json()
    assert [row["username"] for row in first_body["created"]] == ["S001"]
    assert first_body["existing"] == 2
    assert first_body["enrolled"] == 2
    initial_password = first_body["created"][0]["initialPassword"]
    assert len(initial_password) >= 8

    with env.Session() as db:
        alice = db.query(models.User).filter(models.User.username == "S001").one()
        assert alice.display_name == "Alice Updated"
        assert alice.must_change_password is True
        assert (
            db.query(models.UserRole)
            .join(models.Role, models.Role.id == models.UserRole.role_id)
            .filter(models.UserRole.user_id == alice.id, models.Role.code == "student")
            .count()
            == 1
        )
        assert (
            db.query(models.Enrollment)
            .filter(models.Enrollment.course_id == uuid.UUID(course_id), models.Enrollment.user_id == alice.id)
            .count()
            == 1
        )
        existing = db.get(models.User, existing_id)
        assert existing.display_name == "Existing Updated"
        assert existing.must_change_password is False

    # The first login with the generated password still forces a password change.
    first_login = login(env, "S001", initial_password)
    assert first_login.status_code == 200
    assert first_login.json()["user"]["mustChangePassword"] is True
    assert (
        env.client.get(
            "/api/v1/courses",
            headers=bearer(first_login.json()["accessToken"]),
        ).status_code
        == 403
    )

    # Re-importing the same CSV creates no accounts, roles or enrollments.
    second = import_roster(teacher_token)
    assert second.status_code == 200
    second_body = second.json()
    assert second_body["created"] == []
    assert second_body["existing"] == 3
    assert second_body["enrolled"] == 0
    with env.Session() as db:
        assert db.query(models.User).filter(models.User.username == "S001").count() == 1
        assert (
            db.query(models.Enrollment)
            .filter(
                models.Enrollment.course_id == uuid.UUID(course_id),
                models.Enrollment.role == "student",
            )
            .count()
            == 2
        )
        assert (
            db.query(models.UserRole)
            .join(models.Role, models.Role.id == models.UserRole.role_id)
            .filter(models.UserRole.user_id == alice.id, models.Role.code == "student")
            .count()
            == 1
        )
        assert db.query(models.AuditLog).filter(models.AuditLog.action == "roster.import").count() == 2

    # Invalid files are rejected instead of partially importing.
    assert import_roster(teacher_token, b"student_no\nS999\n").status_code == 400
    assert import_roster(teacher_token, b"").status_code == 400
    with env.Session() as db:
        assert db.query(models.User).filter(models.User.username == "S999").first() is None


def test_course_teacher_assignment_and_last_teacher_guard(m02_env):
    env = m02_env
    ensure_roles(env, ["student", "teacher", "admin"])
    make_user(env, "admin1", roles=("admin",))
    teacher1_id = make_user(env, "teacher1", roles=("teacher",))
    make_user(env, "teacher2", roles=("teacher",))
    teacher3_id = make_user(env, "teacher3", roles=("teacher",))
    student_id = make_user(env, "student1")
    admin_token = login(env, "admin1").json()["accessToken"]
    teacher1_token = login(env, "teacher1").json()["accessToken"]
    teacher2_token = login(env, "teacher2").json()["accessToken"]
    student_token = login(env, "student1").json()["accessToken"]
    course_response = create_course(env, admin_token, "OS101", "Operating Systems")
    course_id = course_response.json()["id"]
    enroll(env, course_id, student_id, "student")
    enroll(env, course_id, teacher3_id, "student")

    teachers_url = f"/api/v1/courses/{course_id}/teachers"
    # Only accounts with a system teacher role can be assigned as course teachers.
    non_teacher = env.client.post(
        teachers_url,
        headers={**bearer(admin_token), "Content-Type": "application/json"},
        json={"userId": str(student_id)},
    )
    assert non_teacher.status_code == 400
    assert env.client.post(
        teachers_url,
        headers={**bearer(teacher1_token), "Content-Type": "application/json"},
        json={"userId": str(teacher1_id)},
    ).status_code == 403

    added = env.client.post(
        teachers_url,
        headers={**bearer(admin_token), "Content-Type": "application/json"},
        json={"userId": str(teacher1_id)},
    )
    assert added.status_code == 200
    assert added.json()["courseRole"] == "teacher"
    assert added.json()["systemRoles"] == ["teacher"]
    # Adding the same course teacher again is idempotent.
    repeated = env.client.post(
        teachers_url,
        headers={**bearer(admin_token), "Content-Type": "application/json"},
        json={"userId": str(teacher1_id)},
    )
    assert repeated.status_code == 200
    # Teachers retain global read access, including other courses' teacher lists.
    listed = env.client.get(teachers_url, headers=bearer(teacher2_token))
    assert listed.status_code == 200
    assert [row["username"] for row in listed.json()] == ["teacher1"]

    # The assigned teacher can import; an equally global but unassigned teacher cannot.
    csv_body = b"student_no,name\nS900,Unassigned Denied\n"
    denied = env.client.post(
        f"/api/v1/courses/{course_id}/roster/import",
        headers=bearer(teacher2_token),
        files={"file": ("roster.csv", csv_body, "text/csv")},
    )
    assert denied.status_code == 403
    allowed = env.client.post(
        f"/api/v1/courses/{course_id}/roster/import",
        headers=bearer(teacher1_token),
        files={"file": ("roster.csv", csv_body, "text/csv")},
    )
    assert allowed.status_code == 200
    assert env.client.post(
        f"/api/v1/courses/{course_id}/roster/import",
        headers=bearer(student_token),
        files={"file": ("roster.csv", csv_body, "text/csv")},
    ).status_code == 403

    # The last course teacher needs explicit administrator confirmation.
    last_without_confirmation = env.client.delete(
        f"{teachers_url}/{teacher1_id}",
        headers=bearer(admin_token),
    )
    assert last_without_confirmation.status_code == 409
    confirmed = env.client.delete(
        f"{teachers_url}/{teacher1_id}?confirmRemoveLast=true",
        headers=bearer(admin_token),
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["lastTeacher"] is True
    assert env.client.get(teachers_url, headers=bearer(admin_token)).json() == []

    # Removing a course teacher never changes the account's system roles, and
    # a student enrollment cannot be silently converted into a teacher one.
    with env.Session() as db:
        user_roles = {
            row[0]
            for row in db.query(models.Role.code)
            .join(models.UserRole, models.UserRole.role_id == models.Role.id)
            .filter(models.UserRole.user_id == teacher1_id)
            .all()
        }
        assert user_roles == {"teacher"}
    converted = env.client.post(
        teachers_url,
        headers={**bearer(admin_token), "Content-Type": "application/json"},
        json={"userId": str(student_id)},
    )
    assert converted.status_code == 400
    with env.Session() as db:
        assert (
            db.query(models.Enrollment)
            .filter(
                models.Enrollment.course_id == uuid.UUID(course_id),
                models.Enrollment.user_id == student_id,
            )
            .one()
            .role
            == "student"
        )
    # Even a global teacher already enrolled as a student is not silently
    # converted into the course teacher role.
    student_to_teacher = env.client.post(
        teachers_url,
        headers={**bearer(admin_token), "Content-Type": "application/json"},
        json={"userId": str(teacher3_id)},
    )
    assert student_to_teacher.status_code == 409
    with env.Session() as db:
        assert (
            db.query(models.Enrollment)
            .filter(
                models.Enrollment.course_id == uuid.UUID(course_id),
                models.Enrollment.user_id == teacher3_id,
            )
            .one()
            .role
            == "student"
        )
