import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.main as main  # noqa: E402


def test_me_includes_course_list(monkeypatch):
    user = SimpleNamespace(
        id=uuid.uuid4(),
        username="student1",
        display_name="Student 1",
        must_change_password=False,
    )
    monkeypatch.setattr(main, "user_roles", lambda db, user_id: ["student"])
    monkeypatch.setattr(main, "list_courses", lambda user, db: [{"id": "course-1"}])
    result = main.me(user=user, db=object())
    assert result["user"]["username"] == "student1"
    assert result["courses"] == [{"id": "course-1"}]
