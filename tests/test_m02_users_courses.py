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
from sqlalchemy.exc import IntegrityError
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
import app.modules.courses.router as courses_router  # noqa: E402
import app.modules.courses.roster as roster_module  # noqa: E402
from app.db import Base  # noqa: E402
from app.main import app  # noqa: E402
from app.security import get_db, hash_password  # noqa: E402
from app.shared.db_errors import is_unique_violation  # noqa: E402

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
    models.Assignment.__table__,
    models.AssignmentQuestion.__table__,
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
    assert first.json()["status"] == "draft"
    first_id = first.json()["id"]
    second = create_course(env, admin_token, "OS102", "Distributed Systems", "2026-2027-2")
    assert second.status_code == 200
    assert second.json()["status"] == "draft"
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

    for course_id in (first_id, second_id):
        activated = env.client.post(
            f"/api/v1/courses/{course_id}/activate",
            headers=bearer(admin_token),
        )
        assert activated.status_code == 200
        assert activated.json()["status"] == "active"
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
    assert first_body["createdCount"] == 1
    assert first_body["total"] == 3
    assert first_body["processed"] == 2
    assert first_body["skipped"] == 1
    assert first_body["existing"] == 1
    assert first_body["enrolled"] == 2
    assert first_body["updated"] == 0
    assert first_body["conflicts"] == [
        {"row": 3, "student_no": "S001", "reason": "duplicate_student_no_in_file"}
    ]
    initial_password = first_body["created"][0]["initialPassword"]
    assert len(initial_password) >= 8

    with env.Session() as db:
        alice = db.query(models.User).filter(models.User.username == "S001").one()
        assert alice.display_name == "Alice"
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
        assert existing.display_name == "Old Name"
        assert existing.must_change_password is False

    # The generated initial password is flagged as advisory, not a login wall.
    first_login = login(env, "S001", initial_password)
    assert first_login.status_code == 200
    assert first_login.json()["user"]["mustChangePassword"] is True
    assert (
        env.client.get(
            "/api/v1/courses",
            headers=bearer(first_login.json()["accessToken"]),
        ).status_code
        == 200
    )

    # Re-importing the same CSV creates no accounts, roles or enrollments.
    second = import_roster(teacher_token)
    assert second.status_code == 200
    second_body = second.json()
    assert second_body["created"] == []
    assert second_body["createdCount"] == 0
    assert second_body["total"] == 3
    assert second_body["processed"] == 2
    assert second_body["skipped"] == 1
    assert second_body["existing"] == 2
    assert second_body["enrolled"] == 0
    assert second_body["updated"] == 0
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


def test_roster_import_conflicts_and_safe_update_modes(m02_env):
    env = m02_env
    ensure_roles(env, ["student", "teacher", "admin"])
    make_user(env, "admin1", roles=("admin",))
    teacher_id = make_user(env, "teacher1", roles=("teacher",))
    make_user(env, "teacher3", roles=("teacher",))
    make_user(env, "INACTIVE", active=False)
    existing_id = make_user(env, "S100")
    s300_id = make_user(env, "S300")
    with env.Session() as db:
        db.get(models.User, existing_id).display_name = "Original Name"
        db.commit()
    admin_token = login(env, "admin1").json()["accessToken"]
    teacher_token = login(env, "teacher1").json()["accessToken"]
    course_response = create_course(env, admin_token, "OS101", "Operating Systems")
    course_id = course_response.json()["id"]
    enroll(env, course_id, teacher_id, "teacher")
    enroll(env, course_id, s300_id, "teacher")

    csv_body = (
        "student_no,name\n"
        "S001,Alice\n"
        "admin1,Changed Admin\n"
        "teacher1,Changed Teacher\n"
        "INACTIVE,Changed Inactive\n"
        "S100,Safe Rename\n"
        "S100,Duplicate Again\n"
        "S200,\n"
        ",Missing Number\n"
        "S201,Extra Good\n"
        "S300,Hacked Course Teacher\n"
    ).encode("utf-8")

    def import_roster(token, body=csv_body, mode=None):
        data = {"mode": mode} if mode is not None else None
        return env.client.post(
            f"/api/v1/courses/{course_id}/roster/import",
            headers=bearer(token),
            files={"file": ("roster.csv", body, "text/csv")},
            data=data,
        )

    first = import_roster(teacher_token)
    assert first.status_code == 200
    body = first.json()
    assert body["total"] == 10
    assert body["processed"] == 3
    assert body["skipped"] == 7
    assert body["total"] == body["processed"] + body["skipped"]
    assert body["createdCount"] == 2
    assert [row["username"] for row in body["created"]] == ["S001", "S201"]
    assert body["existing"] == 1
    assert body["enrolled"] == 3
    assert body["updated"] == 0
    reasons = {(item["row"], item["student_no"]): item["reason"] for item in body["conflicts"]}
    assert reasons[(3, "admin1")] == "existing_non_student_account"
    assert reasons[(4, "teacher1")] == "existing_non_student_account"
    assert reasons[(5, "INACTIVE")] == "account_inactive"
    assert reasons[(7, "S100")] == "duplicate_student_no_in_file"
    assert reasons[(8, "S200")] == "missing_name"
    assert reasons[(9, "")] == "missing_student_no"
    assert reasons[(11, "S300")] == "existing_non_student_enrollment"
    admin_conflict = next(item for item in body["conflicts"] if item["student_no"] == "admin1")
    assert admin_conflict["existingRoles"] == ["admin"]

    with env.Session() as db:
        admin = db.query(models.User).filter(models.User.username == "admin1").one()
        teacher = db.query(models.User).filter(models.User.username == "teacher1").one()
        inactive = db.query(models.User).filter(models.User.username == "INACTIVE").one()
        assert admin.display_name == "admin1"
        assert teacher.display_name == "teacher1"
        assert inactive.display_name == "INACTIVE"
        assert inactive.is_active is False
        assert (
            db.query(models.UserRole)
            .join(models.Role, models.Role.id == models.UserRole.role_id)
            .filter(models.UserRole.user_id == teacher.id, models.Role.code == "student")
            .count()
            == 0
        )
        assert (
            db.query(models.Enrollment)
            .filter(
                models.Enrollment.course_id == uuid.UUID(course_id),
                models.Enrollment.user_id.in_([admin.id, inactive.id]),
            )
            .count()
            == 0
        )
        assert (
            db.query(models.Enrollment)
            .filter(
                models.Enrollment.course_id == uuid.UUID(course_id),
                models.Enrollment.user_id == teacher.id,
            )
            .one()
            .role
            == "teacher"
        )
        assert db.get(models.User, existing_id).display_name == "Original Name"
        assert (
            db.query(models.Enrollment)
            .filter(
                models.Enrollment.course_id == uuid.UUID(course_id),
                models.Enrollment.user_id == s300_id,
            )
            .one()
            .role
            == "teacher"
        )

    # Administrators may explicitly choose to update pure-student profiles.
    admin_update = import_roster(
        admin_token,
        b"student_no,name\nS100,Admin Rename\nS001,Alice Admin Rename\nadmin1,Try Rename\n",
        "update_profile",
    )
    assert admin_update.status_code == 200
    update_body = admin_update.json()
    assert update_body["total"] == 3
    assert update_body["processed"] == 2
    assert update_body["skipped"] == 1
    assert update_body["updated"] == 2
    assert update_body["existing"] == 2
    assert update_body["enrolled"] == 0
    with env.Session() as db:
        assert db.get(models.User, existing_id).display_name == "Admin Rename"
        assert db.query(models.User).filter(models.User.username == "S001").one().display_name == "Alice Admin Rename"
        assert db.query(models.User).filter(models.User.username == "admin1").one().display_name == "admin1"

    # Teachers cannot use update_profile, and safe mode never overwrites names.
    denied = import_roster(
        teacher_token,
        b"student_no,name\nS100,Teacher Rename\n",
        "update_profile",
    )
    assert denied.status_code == 403
    safe_again = import_roster(teacher_token, b"student_no,name\nS100,Teacher Safe Rename\n")
    assert safe_again.status_code == 200
    assert safe_again.json()["processed"] == 1
    assert safe_again.json()["updated"] == 0
    assert import_roster(teacher_token, mode="overwrite_all").status_code == 400
    with env.Session() as db:
        assert db.get(models.User, existing_id).display_name == "Admin Rename"


def test_roster_import_unexpected_error_rolls_back_and_classifies_db_errors(m02_env, monkeypatch):
    env = m02_env
    ensure_roles(env, ["student", "teacher", "admin"])
    make_user(env, "admin1", roles=("admin",))
    admin_token = login(env, "admin1").json()["accessToken"]
    course_response = create_course(env, admin_token, "OS101", "Operating Systems")
    course_id = course_response.json()["id"]

    original_audit = roster_module.audit

    def failing_audit(db, actor_id, action, resource_type, resource_id, course_id=None, **kwargs):
        if action == "roster.import":
            raise RuntimeError("audit storage unavailable")
        return original_audit(db, actor_id, action, resource_type, resource_id, course_id, **kwargs)

    monkeypatch.setattr(roster_module, "audit", failing_audit)
    with pytest.raises(RuntimeError):
        env.client.post(
            f"/api/v1/courses/{course_id}/roster/import",
            headers=bearer(admin_token),
            files={"file": ("roster.csv", b"student_no,name\nS999,Rollback User\n", "text/csv")},
        )
    with env.Session() as db:
        assert db.query(models.User).filter(models.User.username == "S999").first() is None
        assert db.query(models.Enrollment).filter(models.Enrollment.course_id == uuid.UUID(course_id)).count() == 0

    unique = IntegrityError("insert", {}, SimpleNamespace(sqlstate="23505"))
    foreign_key = IntegrityError("insert", {}, SimpleNamespace(sqlstate="23503"))
    sqlite_not_null = IntegrityError("insert", {}, SimpleNamespace(sqlite_errorcode=1299))
    assert is_unique_violation(unique) is True
    assert is_unique_violation(foreign_key) is False
    assert is_unique_violation(sqlite_not_null) is False


def test_course_lifecycle_draft_archive_restore_and_student_activity_boundaries(m02_env):
    env = m02_env
    ensure_roles(env, ["student", "teacher", "admin"])
    admin_id = make_user(env, "admin1", roles=("admin",))
    teacher_id = make_user(env, "teacher1", roles=("teacher",))
    student_id = make_user(env, "student1")
    with env.Session() as db:
        db.add(
            models.Course(
                code="LEGACY",
                title="Legacy Active Course",
                term=DEFAULT_TERM,
                status="active",
            )
        )
        db.commit()
    admin_token = login(env, "admin1").json()["accessToken"]
    teacher_token = login(env, "teacher1").json()["accessToken"]
    student_token = login(env, "student1").json()["accessToken"]

    created = create_course(env, admin_token, "OS101", "Operating Systems")
    assert created.status_code == 200
    assert created.json()["status"] == "draft"
    course_id = created.json()["id"]
    enroll(env, course_id, student_id, "student")
    assigned = env.client.post(
        f"/api/v1/courses/{course_id}/teachers",
        headers={**bearer(admin_token), "Content-Type": "application/json"},
        json={"userId": str(teacher_id)},
    )
    assert assigned.status_code == 200

    # Existing active courses are untouched, and a fresh course cannot be
    # created as active by supplying a status field.
    admin_courses = env.client.get("/api/v1/courses", headers=bearer(admin_token)).json()
    by_code = {row["code"]: row for row in admin_courses}
    assert by_code["LEGACY"]["status"] == "active"
    assert by_code["OS101"]["status"] == "draft"
    bypass = env.client.post(
        "/api/v1/courses",
        headers={**bearer(admin_token), "Content-Type": "application/json"},
        json={"code": "BYPASS", "title": "Bypass", "status": "active"},
    )
    if bypass.status_code == 200:
        assert bypass.json()["status"] == "draft"

    for token in (teacher_token, student_token):
        assert env.client.post(
            f"/api/v1/courses/{course_id}/activate", headers=bearer(token)
        ).status_code == 403
        assert env.client.post(
            f"/api/v1/courses/{course_id}/archive", headers=bearer(token)
        ).status_code == 403

    # Draft courses are invisible to students in both course entry points.
    assert "OS101" not in {
        row["code"]
        for row in env.client.get("/api/v1/courses", headers=bearer(student_token)).json()
    }
    assert "OS101" not in {
        row["code"]
        for row in env.client.get("/api/v1/me", headers=bearer(student_token)).json()["courses"]
    }
    # Teachers retain global read access and the assigned teacher can prepare
    # a draft roster; creating teaching content in a draft is allowed.
    teacher_view = {
        row["code"]: row
        for row in env.client.get("/api/v1/courses", headers=bearer(teacher_token)).json()
    }
    assert teacher_view["OS101"]["status"] == "draft"
    assert teacher_view["OS101"]["canImportRoster"] is True
    draft_import = env.client.post(
        f"/api/v1/courses/{course_id}/roster/import",
        headers=bearer(teacher_token),
        files={"file": ("roster.csv", b"student_no,name\nS777,Draft Student\n", "text/csv")},
    )
    assert draft_import.status_code == 200
    assert draft_import.json()["createdCount"] == 1
    draft_assignment = env.client.post(
        "/api/v1/teacher/assignments",
        headers={**bearer(teacher_token), "Content-Type": "application/json"},
        json={"courseId": course_id, "title": "Draft Preparation"},
    )
    assert draft_assignment.status_code == 200

    # A published assignment inside a draft course is still not readable or
    # operable by students through direct APIs.
    with env.Session() as db:
        published = models.Assignment(
            course_id=uuid.UUID(course_id),
            title="Published While Draft",
            status="published",
            created_by=admin_id,
        )
        db.add(published)
        db.flush()
        aq = models.AssignmentQuestion(
            assignment_id=published.id,
            ordinal=0,
            status="active",
        )
        db.add(aq)
        db.commit()
        published_id = str(published.id)
        aq_id = str(aq.id)

    assert published_id not in {
        row["id"]
        for row in env.client.get("/api/v1/assignments", headers=bearer(student_token)).json()
    }
    assert env.client.get(
        f"/api/v1/assignments/{published_id}", headers=bearer(student_token)
    ).status_code == 403
    blocked_session = env.client.post(
        f"/api/v1/assignment-questions/{aq_id}/sessions",
        headers=bearer(student_token),
    )
    assert blocked_session.status_code == 409
    assert blocked_session.json()["detail"] == "course is not active"
    blocked_submit = env.client.post(
        "/api/v1/submissions",
        headers={**bearer(student_token), "Content-Type": "application/json"},
        json={
            "assignmentQuestionId": aq_id,
            "labSessionId": str(uuid.uuid4()),
            "idempotencyKey": "draft-course-submit",
        },
    )
    assert blocked_submit.status_code == 409
    assert blocked_submit.json()["detail"] == "course is not active"

    activated = env.client.post(
        f"/api/v1/courses/{course_id}/activate", headers=bearer(admin_token)
    )
    assert activated.status_code == 200
    assert activated.json()["status"] == "active"
    assert "OS101" in {
        row["code"]
        for row in env.client.get("/api/v1/courses", headers=bearer(student_token)).json()
    }
    assert published_id in {
        row["id"]
        for row in env.client.get("/api/v1/assignments", headers=bearer(student_token)).json()
    }
    assert env.client.get(
        f"/api/v1/assignments/{published_id}", headers=bearer(student_token)
    ).status_code == 200

    assert env.client.post(
        f"/api/v1/courses/{course_id}/archive", headers=bearer(admin_token)
    ).json()["status"] == "archived"
    # Archived courses keep historical reads but reject new enrollment activity,
    # content creation, session creation and submissions.
    archived_courses = env.client.get("/api/v1/courses", headers=bearer(student_token)).json()
    archived_by_code = {row["code"]: row for row in archived_courses}
    assert archived_by_code["OS101"]["status"] == "archived"
    assert published_id in {
        row["id"]
        for row in env.client.get("/api/v1/assignments", headers=bearer(student_token)).json()
    }
    assert env.client.get(
        f"/api/v1/assignments/{published_id}", headers=bearer(student_token)
    ).status_code == 200
    archived_session = env.client.post(
        f"/api/v1/assignment-questions/{aq_id}/sessions",
        headers=bearer(student_token),
    )
    assert archived_session.status_code == 409
    assert archived_session.json()["detail"] == "course is not active"
    archived_submit = env.client.post(
        "/api/v1/submissions",
        headers={**bearer(student_token), "Content-Type": "application/json"},
        json={
            "assignmentQuestionId": aq_id,
            "labSessionId": str(uuid.uuid4()),
            "idempotencyKey": "archived-course-submit",
        },
    )
    assert archived_submit.status_code == 409
    assert env.client.post(
        f"/api/v1/courses/{course_id}/roster/import",
        headers=bearer(teacher_token),
        files={"file": ("roster.csv", b"student_no,name\nS888,Archived Denied\n", "text/csv")},
    ).status_code == 409
    assert env.client.post(
        "/api/v1/teacher/assignments",
        headers={**bearer(teacher_token), "Content-Type": "application/json"},
        json={"courseId": course_id, "title": "Archived Preparation"},
    ).status_code == 409
    with env.Session() as db:
        assert db.query(models.User).filter(models.User.username == "S888").first() is None

    # Explicit administrator restore only changes the status; no account or
    # session data is recreated as a side effect.
    restored = env.client.post(
        f"/api/v1/courses/{course_id}/activate", headers=bearer(admin_token)
    )
    assert restored.status_code == 200
    assert restored.json()["status"] == "active"
    assert env.client.delete(
        f"/api/v1/courses/{course_id}", headers=bearer(admin_token)
    ).status_code in {404, 405}
    with env.Session() as db:
        actions = {
            row[0]
            for row in db.query(models.AuditLog.action)
            .filter(models.AuditLog.course_id == uuid.UUID(course_id))
            .all()
        }
        assert {"course.create", "course.activate", "course.archive"}.issubset(actions)


def test_roster_template_and_file_validation(m02_env):
    env = m02_env
    ensure_roles(env, ["student", "teacher", "admin"])
    make_user(env, "admin1", roles=("admin",))
    teacher_id = make_user(env, "teacher1", roles=("teacher",))
    student_id = make_user(env, "student1")
    admin_token = login(env, "admin1").json()["accessToken"]
    teacher_token = login(env, "teacher1").json()["accessToken"]
    student_token = login(env, "student1").json()["accessToken"]
    course_id = create_course(env, admin_token, "OS101", "Operating Systems").json()["id"]
    enroll(env, course_id, teacher_id, "teacher")

    template = env.client.get(
        f"/api/v1/courses/{course_id}/roster/template", headers=bearer(teacher_token)
    )
    assert template.status_code == 200
    assert template.content == b"\xef\xbb\xbfstudent_no,name\r\n"
    assert template.headers["content-type"].startswith("text/csv")
    assert "roster_template.csv" in template.headers["content-disposition"]
    assert env.client.get(
        f"/api/v1/courses/{uuid.uuid4()}/roster/template", headers=bearer(teacher_token)
    ).status_code == 404
    assert env.client.get(
        f"/api/v1/courses/{course_id}/roster/template", headers=bearer(student_token)
    ).status_code == 403

    admin_template = env.client.get(
        "/api/v1/admin/users/import/template", headers=bearer(admin_token)
    )
    assert admin_template.status_code == 200
    assert admin_template.content == b"\xef\xbb\xbfstudent_no,name\r\n"
    assert env.client.get(
        "/api/v1/admin/users/import/template", headers=bearer(teacher_token)
    ).status_code == 403

    def import_roster(token, body):
        return env.client.post(
            f"/api/v1/courses/{course_id}/roster/import",
            headers=bearer(token),
            files={"file": ("roster.csv", body, "text/csv")},
        )

    # Header-only template imports cleanly as a no-op.
    header_only = import_roster(teacher_token, b"student_no,name\n")
    assert header_only.status_code == 200
    assert header_only.json()["total"] == 0
    assert header_only.json()["createdCount"] == 0

    # GB18030 (common from Chinese Excel) decodes and imports correctly.
    gb = import_roster(teacher_token, "student_no,name\nS301,张三\n".encode("gb18030"))
    assert gb.status_code == 200
    assert gb.json()["createdCount"] == 1

    bad = import_roster(
        teacher_token,
        b"student_no,name\nBAD/1,Bad Slash\nS 2,Space No\nS4,Bad\tName\nS3,Good\n",
    )
    assert bad.status_code == 200
    body = bad.json()
    assert body["total"] == 4
    assert body["processed"] == 1
    assert body["skipped"] == 3
    reasons = {(item["row"], item["student_no"]): item["reason"] for item in body["conflicts"]}
    assert reasons[(2, "BAD/1")] == "invalid_student_no"
    assert reasons[(3, "S 2")] == "invalid_student_no"
    assert reasons[(4, "S4")] == "invalid_name"
    # S4's invalid row must not reserve the student number for later rows.
    retry = import_roster(teacher_token, b"student_no,name\nS4,Fixed Name\n")
    assert retry.status_code == 200
    assert retry.json()["createdCount"] == 1


def test_roster_import_duplicate_first_valid_row(m02_env):
    env = m02_env
    ensure_roles(env, ["student", "teacher", "admin"])
    make_user(env, "admin1", roles=("admin",))
    teacher_id = make_user(env, "teacher1", roles=("teacher",))
    admin_token = login(env, "admin1").json()["accessToken"]
    teacher_token = login(env, "teacher1").json()["accessToken"]
    course_id = create_course(env, admin_token, "OS101", "Operating Systems").json()["id"]
    enroll(env, course_id, teacher_id, "teacher")

    body = (
        b"student_no,name\n"
        b"S500,\n"
        b"S500,Alice\n"
        b"S501,Bob\n"
        b"S501,Bob Duplicate\n"
    )
    response = env.client.post(
        f"/api/v1/courses/{course_id}/roster/import",
        headers=bearer(teacher_token),
        files={"file": ("roster.csv", body, "text/csv")},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["total"] == 4
    assert result["processed"] == 2
    assert result["skipped"] == 2
    assert [row["username"] for row in result["created"]] == ["S500", "S501"]
    reasons = [(item["row"], item["student_no"], item["reason"]) for item in result["conflicts"]]
    assert reasons == [
        (2, "S500", "missing_name"),
        (5, "S501", "duplicate_student_no_in_file"),
    ]
    with env.Session() as db:
        s500 = db.query(models.User).filter(models.User.username == "S500").one()
        assert s500.display_name == "Alice"


def test_admin_users_roster_import_platform_and_course(m02_env):
    env = m02_env
    ensure_roles(env, ["student", "teacher", "admin"])
    make_user(env, "admin1", roles=("admin",))
    make_user(env, "teacher1", roles=("teacher",))
    existing_id = make_user(env, "S100")
    with env.Session() as db:
        db.get(models.User, existing_id).display_name = "Original Name"
        db.commit()
    admin_token = login(env, "admin1").json()["accessToken"]
    teacher_token = login(env, "teacher1").json()["accessToken"]
    course = create_course(env, admin_token, "OS101", "Operating Systems")
    course_id = course.json()["id"]

    def admin_import(body, *, mode=None, target=None):
        data = {}
        if mode is not None:
            data["mode"] = mode
        if target is not None:
            data["courseId"] = target
        return env.client.post(
            "/api/v1/admin/users/import",
            headers=bearer(admin_token),
            files={"file": ("roster.csv", body, "text/csv")},
            data=data,
        )

    assert (
        env.client.post(
            "/api/v1/admin/users/import",
            headers=bearer(teacher_token),
            files={"file": ("roster.csv", b"student_no,name\nS900,Teacher\n", "text/csv")},
        ).status_code
        == 403
    )

    # Without a course: create pure student accounts only, no enrollment.
    first = admin_import(b"student_no,name\nS200,New Student\nS100,Changed Name\nadmin1,Admin Try\n")
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["createdCount"] == 1
    assert first_body["existing"] == 1
    assert first_body["enrolled"] == 0
    assert first_body["updated"] == 0
    assert first_body["skipped"] == 1
    assert first_body["conflicts"][0]["reason"] == "existing_non_student_account"
    with env.Session() as db:
        s200 = db.query(models.User).filter(models.User.username == "S200").one()
        assert db.query(models.Enrollment).filter(models.Enrollment.user_id == s200.id).count() == 0
        assert db.get(models.User, existing_id).display_name == "Original Name"
        roles = (
            db.query(models.Role.code)
            .join(models.UserRole, models.UserRole.role_id == models.Role.id)
            .filter(models.UserRole.user_id == s200.id)
            .all()
        )
        assert [row[0] for row in roles] == ["student"]

    # update_profile is available to admins for platform-level imports.
    renamed = admin_import(b"student_no,name\nS100,Renamed Student\n", mode="update_profile")
    assert renamed.status_code == 200
    assert renamed.json()["updated"] == 1
    with env.Session() as db:
        assert db.get(models.User, existing_id).display_name == "Renamed Student"

    # With a course: creates accounts and enrollments, and enrolls existing students.
    with_course = admin_import(
        b"student_no,name\nS300,Course Student\nS100,Already A Student\n",
        target=course_id,
    )
    assert with_course.status_code == 200
    body = with_course.json()
    assert body["createdCount"] == 1
    assert body["existing"] == 1
    assert body["enrolled"] == 2
    with env.Session() as db:
        for username in ("S300", "S100"):
            account = db.query(models.User).filter(models.User.username == username).one()
            enrollment = (
                db.query(models.Enrollment)
                .filter(
                    models.Enrollment.course_id == uuid.UUID(course_id),
                    models.Enrollment.user_id == account.id,
                )
                .one()
            )
            assert enrollment.role == "student"
        assert (
            db.query(models.AuditLog).filter(models.AuditLog.action == "users.roster.import").count()
            == 3
        )

    assert admin_import(b"student_no,name\nS310,Bad Course\n", target="not-a-uuid").status_code == 400
    assert admin_import(b"student_no,name\nS310,Bad Course\n", target=str(uuid.uuid4())).status_code == 404
    archived = env.client.post(
        f"/api/v1/courses/{course_id}/archive",
        headers=bearer(admin_token),
    )
    assert archived.status_code == 200
    assert admin_import(b"student_no,name\nS310,Archived\n", target=course_id).status_code == 409


def test_roster_manual_add_student_flow(m02_env):
    env = m02_env
    ensure_roles(env, ["student", "teacher", "admin"])
    make_user(env, "admin1", roles=("admin",))
    teacher_id = make_user(env, "teacher1", roles=("teacher",))
    other_teacher_id = make_user(env, "teacher2", roles=("teacher",))
    existing_id = make_user(env, "S100")
    with env.Session() as db:
        db.get(models.User, existing_id).display_name = "Original Name"
        db.commit()
    make_user(env, "INACTIVE", active=False)
    teacher_enrolled_student = make_user(env, "S300")
    admin_token = login(env, "admin1").json()["accessToken"]
    teacher_token = login(env, "teacher1").json()["accessToken"]
    other_teacher_token = login(env, "teacher2").json()["accessToken"]
    student_token = login(env, "S100").json()["accessToken"]
    course_id = create_course(env, admin_token, "OS101", "Operating Systems").json()["id"]
    enroll(env, course_id, teacher_id, "teacher")
    enroll(env, course_id, teacher_enrolled_student, "teacher")

    def add(token, payload, target=None):
        return env.client.post(
            f"/api/v1/courses/{target or course_id}/roster/students",
            headers={**bearer(token), "Content-Type": "application/json"},
            json=payload,
        )

    created = add(teacher_token, {"studentNo": "S700", "name": "张三"})
    assert created.status_code == 200
    created_body = created.json()
    assert created_body["created"] is True
    assert created_body["enrolled"] is True
    assert created_body["alreadyEnrolled"] is False
    assert created_body["displayName"] == "张三"
    assert len(created_body["initialPassword"]) >= 8
    assert login(env, "S700", created_body["initialPassword"]).status_code == 200
    with env.Session() as db:
        account = db.query(models.User).filter(models.User.username == "S700").one()
        assert account.must_change_password is True
        assert (
            db.query(models.Enrollment)
            .filter(
                models.Enrollment.course_id == uuid.UUID(course_id),
                models.Enrollment.user_id == account.id,
                models.Enrollment.role == "student",
            )
            .count()
            == 1
        )
        assert db.query(models.AuditLog).filter(models.AuditLog.action == "roster.student.add").count() == 1

    # Repeated add is idempotent and writes no extra audit row.
    again = add(teacher_token, {"studentNo": "S700", "name": "Whatever"})
    assert again.status_code == 200
    assert again.json()["alreadyEnrolled"] is True
    assert again.json()["created"] is False
    assert "initialPassword" not in again.json()
    with env.Session() as db:
        assert db.query(models.AuditLog).filter(models.AuditLog.action == "roster.student.add").count() == 1

    # Existing pure student is enrolled without overwriting the display name.
    reused = add(teacher_token, {"studentNo": "S100", "name": "New Name"})
    assert reused.status_code == 200
    assert reused.json()["created"] is False
    assert reused.json()["enrolled"] is True
    assert reused.json()["displayName"] == "Original Name"
    with env.Session() as db:
        assert db.get(models.User, existing_id).display_name == "Original Name"

    assert add(teacher_token, {"studentNo": "admin1", "name": "Admin"}).status_code == 409
    assert add(teacher_token, {"studentNo": "admin1", "name": "Admin"}).json()["detail"] == "existing_non_student_account"
    assert add(teacher_token, {"studentNo": "INACTIVE", "name": "Inactive"}).status_code == 409
    assert add(teacher_token, {"studentNo": "INACTIVE", "name": "Inactive"}).json()["detail"] == "account_inactive"
    assert add(teacher_token, {"studentNo": "S300", "name": "Teacher Role"}).status_code == 409
    assert add(teacher_token, {"studentNo": "S300", "name": "Teacher Role"}).json()["detail"] == "existing_non_student_enrollment"
    assert add(teacher_token, {"studentNo": "S/7", "name": "Bad"}).status_code == 400
    assert add(teacher_token, {"studentNo": "", "name": "Bad"}).json()["detail"] == "missing_student_no"
    assert add(teacher_token, {"studentNo": "S701", "name": ""}).json()["detail"] == "missing_name"
    assert add(other_teacher_token, {"studentNo": "S702", "name": "No Access"}).status_code == 403
    assert add(student_token, {"studentNo": "S703", "name": "Student"}).status_code == 403
    assert add(admin_token, {"studentNo": "S704", "name": "Missing"}, str(uuid.uuid4())).status_code == 404

    archived = env.client.post(f"/api/v1/courses/{course_id}/archive", headers=bearer(admin_token))
    assert archived.status_code == 200
    assert add(admin_token, {"studentNo": "S705", "name": "Archived"}).status_code == 409
