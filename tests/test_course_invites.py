"""Course invitation links: existing accounts only, no account creation."""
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
from app.db import Base  # noqa: E402
from app.main import app  # noqa: E402
from app.security import get_db, hash_password  # noqa: E402

ORIGIN = "http://testserver"
PASSWORD = "password123"

TABLES = [
    models.Role.__table__,
    models.User.__table__,
    models.UserRole.__table__,
    models.RefreshToken.__table__,
    models.AuthSession.__table__,
    models.Course.__table__,
    models.Enrollment.__table__,
    models.CourseInvite.__table__,
    models.CourseInviteUse.__table__,
    models.AuditLog.__table__,
]


@pytest.fixture()
def invite_env():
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


def make_user(env, username, roles=("student",), *, active=True):
    ensure_roles(env, roles)
    with env.Session() as db:
        user = models.User(
            username=username,
            display_name=username,
            password_hash=hash_password(PASSWORD),
            is_active=active,
        )
        db.add(user)
        db.flush()
        for code in roles:
            role = db.query(models.Role).filter(models.Role.code == code).one()
            db.add(models.UserRole(user_id=user.id, role_id=role.id))
        db.commit()
        return user.id


def make_course(env, code="OS101", status="active", teacher_id=None):
    with env.Session() as db:
        course = models.Course(code=code, title="Operating Systems", term="2026-2027-1", status=status)
        db.add(course)
        db.flush()
        if teacher_id is not None:
            db.add(models.Enrollment(course_id=course.id, user_id=teacher_id, role="teacher"))
        db.commit()
        return course.id


def login(env, username):
    response = env.client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": PASSWORD},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 200, response.text
    return response.json()["accessToken"]


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def create_invite(env, token, course_id, **body):
    payload = {"expiresInDays": 7, "maxUses": 100}
    payload.update(body)
    return env.client.post(
        f"/api/v1/courses/{course_id}/invites",
        json=payload,
        headers=bearer(token),
    )


def invite_token(response):
    url = response.json()["inviteUrl"]
    assert "/join#" in url
    return url.split("/join#", 1)[1]


def preview(env, token):
    return env.client.post("/api/v1/invites/preview", json={"token": token})


def accept(env, access_token, token):
    return env.client.post(
        "/api/v1/invites/accept",
        json={"token": token},
        headers=bearer(access_token),
    )


def test_teacher_creates_invite_and_existing_student_joins_idempotently(invite_env):
    teacher_id = make_user(invite_env, "teacher1", roles=("teacher",))
    student_id = make_user(invite_env, "student1")
    course_id = make_course(invite_env, teacher_id=teacher_id)

    teacher_access = login(invite_env, "teacher1")
    created = create_invite(invite_env, teacher_access, course_id, expiresInDays=7, maxUses=2)
    assert created.status_code == 201
    assert created.json()["status"] == "active"
    assert created.json()["usedCount"] == 0
    raw = invite_token(created)
    assert len(raw) >= 32

    with invite_env.Session() as db:
        invite = db.query(models.CourseInvite).one()
        assert invite.token_hash != raw
        assert raw not in invite.token_hash
        # No raw invite token is persisted in the audit summary.
        logs = db.query(models.AuditLog).filter(models.AuditLog.action == "course.invite.create").all()
        assert logs and raw not in str(logs[-1].after_summary)

    info = preview(invite_env, raw)
    assert info.status_code == 200
    assert info.json()["valid"] is True
    assert info.json()["course"]["code"] == "OS101"
    assert info.json()["remainingUses"] == 2

    student_access = login(invite_env, "student1")
    joined = accept(invite_env, student_access, raw)
    assert joined.status_code == 200
    assert joined.json()["alreadyEnrolled"] is False

    with invite_env.Session() as db:
        enrollment = (
            db.query(models.Enrollment)
            .filter(models.Enrollment.course_id == course_id, models.Enrollment.user_id == student_id)
            .one()
        )
        assert enrollment.role == "student"
        invite = db.query(models.CourseInvite).one()
        assert invite.used_count == 1
        assert invite.last_used_at is not None
        assert db.query(models.CourseInviteUse).count() == 1

    again = accept(invite_env, student_access, raw)
    assert again.status_code == 200
    assert again.json()["alreadyEnrolled"] is True
    with invite_env.Session() as db:
        assert db.query(models.CourseInvite).one().used_count == 1
        assert db.query(models.CourseInviteUse).count() == 1

    courses = invite_env.client.get("/api/v1/courses", headers=bearer(student_access))
    assert courses.status_code == 200
    assert [row["id"] for row in courses.json()] == [str(course_id)]


def test_invite_requires_login_and_never_creates_accounts(invite_env):
    teacher_id = make_user(invite_env, "teacher1", roles=("teacher",))
    make_user(invite_env, "student1")
    course_id = make_course(invite_env, teacher_id=teacher_id)
    raw = invite_token(create_invite(invite_env, login(invite_env, "teacher1"), course_id))

    before = None
    with invite_env.Session() as db:
        before = db.query(models.User).count()

    anonymous = invite_env.client.post("/api/v1/invites/accept", json={"token": raw})
    assert anonymous.status_code == 401
    with invite_env.Session() as db:
        assert db.query(models.User).count() == before
        assert (
            db.query(models.Enrollment)
            .filter(models.Enrollment.course_id == course_id, models.Enrollment.role == "student")
            .count()
            == 0
        )

    # A teacher account is not allowed to consume a student invitation.
    teacher_access = login(invite_env, "teacher1")
    denied = accept(invite_env, teacher_access, raw)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "account_not_student"
    with invite_env.Session() as db:
        assert db.query(models.CourseInvite).one().used_count == 0


def test_only_course_teacher_or_admin_can_manage_invites(invite_env):
    owner_id = make_user(invite_env, "owner", roles=("teacher",))
    outsider_id = make_user(invite_env, "outsider", roles=("teacher",))
    admin_id = make_user(invite_env, "admin1", roles=("admin",))
    make_course(invite_env, code="OS101", teacher_id=owner_id)
    draft_id = make_course(invite_env, code="OS102", status="draft", teacher_id=owner_id)

    outsider_access = login(invite_env, "outsider")
    assert create_invite(invite_env, outsider_access, make_course(invite_env, code="OS103", teacher_id=owner_id)).status_code == 403
    assert create_invite(invite_env, login(invite_env, "admin1"), make_course(invite_env, code="OS104", status="active")).status_code == 201
    assert create_invite(invite_env, login(invite_env, "owner"), draft_id).status_code == 409


def test_expired_revoked_exhausted_and_archived_invites_are_rejected(invite_env):
    teacher_id = make_user(invite_env, "teacher1", roles=("teacher",))
    s1 = make_user(invite_env, "student1")
    s2 = make_user(invite_env, "student2")
    course_id = make_course(invite_env, teacher_id=teacher_id)
    teacher_access = login(invite_env, "teacher1")

    # Expired
    expired = create_invite(invite_env, teacher_access, course_id)
    expired_token = invite_token(expired)
    with invite_env.Session() as db:
        invite = db.query(models.CourseInvite).filter(models.CourseInvite.id == uuid.UUID(expired.json()["id"])).one()
        invite.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.commit()
    assert preview(invite_env, expired_token).json() == {"valid": False, "reason": "expired"}
    assert accept(invite_env, login(invite_env, "student1"), expired_token).status_code == 410

    # Revoked
    revoked = create_invite(invite_env, teacher_access, course_id)
    revoked_token = invite_token(revoked)
    response = invite_env.client.post(
        f"/api/v1/courses/{course_id}/invites/{revoked.json()['id']}/revoke",
        headers=bearer(teacher_access),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "revoked"
    assert preview(invite_env, revoked_token).json() == {"valid": False, "reason": "revoked"}
    assert accept(invite_env, login(invite_env, "student1"), revoked_token).status_code == 410

    # Exhausted: maxUses=1, second student is rejected.
    limited = create_invite(invite_env, teacher_access, course_id, maxUses=1)
    limited_token = invite_token(limited)
    assert accept(invite_env, login(invite_env, "student1"), limited_token).status_code == 200
    assert preview(invite_env, limited_token).json() == {"valid": False, "reason": "exhausted"}
    exhausted = accept(invite_env, login(invite_env, "student2"), limited_token)
    assert exhausted.status_code == 409
    assert exhausted.json()["detail"] == "invite_exhausted"
    with invite_env.Session() as db:
        assert db.query(models.Enrollment).filter(models.Enrollment.user_id == s2).count() == 0
        assert db.query(models.Enrollment).filter(models.Enrollment.user_id == s1).count() == 1

    # Archived course invalidates an active invite.
    active = create_invite(invite_env, teacher_access, course_id)
    active_token = invite_token(active)
    with invite_env.Session() as db:
        course = db.get(models.Course, course_id)
        course.status = "archived"
        db.commit()
    assert preview(invite_env, active_token).json() == {"valid": False, "reason": "course_not_active"}
    assert accept(invite_env, login(invite_env, "student2"), active_token).json()["detail"] == "course_not_active"


def test_invite_list_never_exposes_token_and_admin_can_revoke(invite_env):
    teacher_id = make_user(invite_env, "teacher1", roles=("teacher",))
    make_user(invite_env, "admin1", roles=("admin",))
    course_id = make_course(invite_env, teacher_id=teacher_id)
    created = create_invite(invite_env, login(invite_env, "teacher1"), course_id)
    raw = invite_token(created)

    listing = invite_env.client.get(
        f"/api/v1/courses/{course_id}/invites",
        headers=bearer(login(invite_env, "admin1")),
    )
    assert listing.status_code == 200
    assert len(listing.json()) == 1
    assert raw not in str(listing.json())
    assert "inviteUrl" not in listing.json()[0]

    revoked = invite_env.client.post(
        f"/api/v1/courses/{course_id}/invites/{created.json()['id']}/revoke",
        headers=bearer(login(invite_env, "admin1")),
    )
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"
