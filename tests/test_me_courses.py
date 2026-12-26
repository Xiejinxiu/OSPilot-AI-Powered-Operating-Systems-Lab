import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.modules.auth.router as auth_router  # noqa: E402


def test_me_includes_course_list(monkeypatch):
    user = SimpleNamespace(
        id=uuid.uuid4(),
        username="student1",
        display_name="Student 1",
        must_change_password=False,
    )
    monkeypatch.setattr(auth_router, "user_roles", lambda db, user_id: ["student"])
    monkeypatch.setattr(auth_router, "courses_for_user", lambda db, user: [{"id": "course-1"}])
    result = auth_router.me(user=user, db=object())
    assert result["user"]["username"] == "student1"
    assert result["courses"] == [{"id": "course-1"}]
