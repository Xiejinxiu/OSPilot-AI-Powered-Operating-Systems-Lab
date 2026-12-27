import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

from fastapi.testclient import TestClient  # noqa: E402

import app.modules.administration.router as administration_router  # noqa: E402
import app.modules.submissions.router as submissions_router  # noqa: E402
import app.security as security  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture
def client_with_roles(monkeypatch):
    fake_user = SimpleNamespace(id=uuid.uuid4(), is_active=True)

    def fake_current_user(request=None, credentials=None, db=None):
        return fake_user

    def fake_db():
        yield object()

    def fake_set_node_fence(db, node_id, fenced, reason, user):
        return {"nodeId": node_id, "fenced": fenced, "terminatedSessions": 0}

    monkeypatch.setattr(security, "user_roles", lambda db, user_id: ["teacher"])
    app.dependency_overrides[security.get_current_user] = fake_current_user
    app.dependency_overrides[security.get_db] = fake_db
    monkeypatch.setattr(administration_router, "set_node_fence", fake_set_node_fence)

    yield TestClient(app)
    app.dependency_overrides.clear()


def test_teacher_cannot_fence_node(client_with_roles):
    response = client_with_roles.post("/api/v1/teacher/nodes/A/fence", json={"reason": "test"})
    assert response.status_code == 403


def test_admin_can_fence_node(client_with_roles, monkeypatch):
    monkeypatch.setattr(security, "user_roles", lambda db, user_id: ["admin"])
    response = client_with_roles.post("/api/v1/teacher/nodes/A/fence", json={"reason": "test"})
    assert response.status_code == 200
    assert response.json()["nodeId"] == "A"


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def join(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def all(self):
        return self.rows


class _FakeDB:
    def __init__(self, rows):
        self.rows = rows
        self.commits = 0

    def query(self, *args, **kwargs):
        return _Query(self.rows)

    def commit(self):
        self.commits += 1


def test_teacher_submission_list_audits_validation_view(monkeypatch):
    user_id = uuid.uuid4()
    submission = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=user_id,
        course_id=uuid.uuid4(),
        assignment_id=uuid.uuid4(),
        assignment_question_id=uuid.uuid4(),
        attempt_no=1,
        created_at=datetime.now(timezone.utc),
        current_grade_run_id=None,
    )
    student = SimpleNamespace(id=user_id, username="student1", display_name="Student")
    db = _FakeDB([(submission, student)])
    calls = []
    actor_id = uuid.uuid4()
    monkeypatch.setattr(submissions_router, "get_latest_run", lambda db, s: None)
    monkeypatch.setattr(
        submissions_router,
        "audit",
        lambda db, actor_id, action, resource_type, resource_id, course_id=None, **kwargs: calls.append(
            (actor_id, action, resource_type, resource_id, course_id)
        ),
    )
    rows = submissions_router.teacher_submissions(
        assignmentId=None,
        assignment_question_id=None,
        user=SimpleNamespace(id=actor_id),
        db=db,
    )
    assert len(rows) == 1
    assert db.commits == 1
    assert calls == [
        (actor_id, "submission.view", "submission", str(submission.id), submission.course_id)
    ]
