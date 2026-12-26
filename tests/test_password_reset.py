import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.modules.auth.router as auth_router  # noqa: E402
from app.models import Enrollment, User  # noqa: E402


class TargetQuery:
    def __init__(self, target):
        self.target = target

    def filter(self, *args, **kwargs):
        return self

    def with_for_update(self):
        return self

    def first(self):
        return self.target


class CourseQuery:
    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return [(uuid.uuid4(),)]


class SharedEnrollmentQuery:
    def __init__(self, shared):
        self.shared = shared

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self.shared


class FakeDB:
    def __init__(self, target, shared=None):
        self.target = target
        self.shared = shared
        self.commits = 0

    def query(self, model):
        if model is User:
            return TargetQuery(self.target)
        if getattr(model, "key", None) == "course_id":
            return CourseQuery()
        return SharedEnrollmentQuery(self.shared)

    def commit(self):
        self.commits += 1


def reset_patches(monkeypatch):
    calls = {"refresh": [], "sessions": [], "audit": []}
    monkeypatch.setattr(auth_router, "hash_password", lambda password: "hashed-temp")
    monkeypatch.setattr(
        auth_router,
        "revoke_all_refresh_tokens",
        lambda db, user_id: calls["refresh"].append(user_id),
    )
    monkeypatch.setattr(
        auth_router,
        "revoke_all_auth_sessions",
        lambda db, user_id: calls["sessions"].append(user_id),
    )
    monkeypatch.setattr(
        auth_router,
        "audit",
        lambda db, actor_id, action, resource_type, resource_id, **kwargs: calls["audit"].append(
            (actor_id, action, resource_type, resource_id)
        ),
    )
    return calls


def make_target():
    return SimpleNamespace(
        id=uuid.uuid4(),
        username="student1",
        password_hash="old",
        must_change_password=False,
        failed_login_count=3,
        locked_until=object(),
        session_epoch=1,
        updated_at=None,
    )


def test_admin_can_reset_any_password(monkeypatch):
    calls = reset_patches(monkeypatch)
    target = make_target()
    actor = SimpleNamespace(id=uuid.uuid4())
    monkeypatch.setattr(auth_router, "current_role_set", lambda db, user_id: {"admin"})
    db = FakeDB(target)
    result = auth_router.reset_user_password(target.id, actor=actor, db=db)
    assert result["ok"] is True
    assert result["mustChangePassword"] is True
    assert len(result["temporaryPassword"]) >= 8
    assert target.password_hash == "hashed-temp"
    assert target.must_change_password is True
    assert target.failed_login_count == 0
    assert target.locked_until is None
    assert target.session_epoch == 2
    assert calls["refresh"] == [target.id]
    assert calls["sessions"] == [target.id]
    assert calls["audit"] == [(actor.id, "user.password_reset", "user", str(target.id))]
    assert db.commits == 1


def test_teacher_cannot_reset_an_admin(monkeypatch):
    reset_patches(monkeypatch)
    target = make_target()
    actor = SimpleNamespace(id=uuid.uuid4())
    monkeypatch.setattr(auth_router, "current_role_set", lambda db, user_id: {"teacher"})
    monkeypatch.setattr(auth_router, "user_roles", lambda db, user_id: ["admin"])
    with pytest.raises(HTTPException) as exc:
        auth_router.reset_user_password(target.id, actor=actor, db=FakeDB(target))
    assert exc.value.status_code == 403
    assert target.password_hash == "old"


def test_teacher_can_reset_student_in_own_course(monkeypatch):
    reset_patches(monkeypatch)
    target = make_target()
    actor = SimpleNamespace(id=uuid.uuid4())
    monkeypatch.setattr(auth_router, "current_role_set", lambda db, user_id: {"teacher"})
    monkeypatch.setattr(auth_router, "user_roles", lambda db, user_id: ["student"])
    db = FakeDB(target, shared=SimpleNamespace(id=uuid.uuid4()))
    result = auth_router.reset_user_password(target.id, actor=actor, db=db)
    assert result["mustChangePassword"] is True
    assert target.password_hash == "hashed-temp"
    assert target.session_epoch == 2
