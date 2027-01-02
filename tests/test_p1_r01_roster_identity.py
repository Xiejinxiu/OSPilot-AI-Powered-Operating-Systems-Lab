import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.modules.auth.service as auth_service  # noqa: E402
import app.modules.courses.router as courses_router  # noqa: E402
import app.modules.courses.roster as courses_roster  # noqa: E402
from app.models import Role, UserRole  # noqa: E402
from app.security import verify_password  # noqa: E402


class FakeDB:
    def __init__(self, role):
        self.role = role
        self.added = []
        self.flush_count = 0
        self.commit_calls = 0

    def query(self, model):
        return self

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self.role

    def add(self, obj):
        self.added.append(obj)
        # SQLAlchemy's UUID default normally runs on insert; the fake only
        # needs a stable id so the subsequent UserRole can reference it.
        if isinstance(obj, (Role,)) or obj.__class__.__name__ in {"User", "Role"}:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()

    def flush(self):
        self.flush_count += 1

    def commit(self):
        self.commit_calls += 1


def _student_role():
    return SimpleNamespace(id=uuid.uuid4(), code="student", name="Student")


def test_provision_roster_student_account_owns_user_role_and_password_without_commit():
    role = _student_role()
    db = FakeDB(role)

    account, initial_password = auth_service.provision_roster_student_account(
        db, username="S1001", display_name="Student One"
    )

    assert account.username == "S1001"
    assert account.display_name == "Student One"
    assert account.must_change_password is True
    assert verify_password(initial_password, account.password_hash)
    role_rows = [row for row in db.added if isinstance(row, UserRole)]
    assert len(role_rows) == 1
    assert role_rows[0].user_id == account.id
    assert role_rows[0].role_id == role.id
    assert db.flush_count == 2
    assert db.commit_calls == 0


def test_provision_roster_student_account_fails_cleanly_without_student_role():
    db = FakeDB(None)

    with pytest.raises(HTTPException) as exc:
        auth_service.provision_roster_student_account(
            db, username="S1002", display_name="Student Two"
        )

    assert exc.value.status_code == 500
    assert exc.value.detail == "student role missing"
    assert db.added == []
    assert db.commit_calls == 0


def test_update_account_display_name_returns_changed_flag_without_commit():
    db = FakeDB(None)
    user = SimpleNamespace(display_name="Old Name")

    assert auth_service.update_account_display_name(db, user, display_name="New Name") is True
    assert user.display_name == "New Name"
    assert auth_service.update_account_display_name(db, user, display_name="New Name") is False
    assert user.display_name == "New Name"
    assert db.commit_calls == 0


def test_courses_roster_delegates_identity_to_m01_without_direct_account_writes():
    assert courses_roster.provision_roster_student_account is auth_service.provision_roster_student_account
    assert courses_roster.update_account_display_name is auth_service.update_account_display_name
    for removed in ("Role", "UserRole", "hash_password", "secrets"):
        assert not hasattr(courses_roster, removed)
        assert not hasattr(courses_router, removed)
