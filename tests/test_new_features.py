import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

from fastapi.testclient import TestClient  # noqa: E402

import app.modules.questions.service as questions_service  # noqa: E402
import app.security as security  # noqa: E402
from app.main import app  # noqa: E402
from app.question_import import _refresh_question_status as refresh_import_question_status  # noqa: E402
from app.question_versions import _case_payload, scale_validation_points  # noqa: E402


def test_scale_validation_points_preserves_total_and_remainder():
    cases = [{"id": "a", "points": 50}, {"id": "b", "points": 50}, {"id": "c", "points": 0}]
    scale_validation_points(cases, 101)
    assert sum(item["points"] for item in cases) == 101
    assert cases[0]["points"] + cases[1]["points"] == 101
    assert cases[2]["points"] == 0


def test_case_payload_rejects_nonzero_sample_points():
    with pytest.raises(HTTPException) as exc:
        _case_payload({"testId": "s1", "kind": "sample", "points": 1})
    assert exc.value.status_code == 400


def test_case_payload_normalizes_validation_dependencies():
    item = _case_payload(
        {
            "testId": "v1",
            "kind": "validation",
            "points": 10,
            "dependencies": ["build"],
            "timeoutMs": 1000,
        }
    )
    assert item["test_id"] == "v1"
    assert item["points"] == 10
    assert item["dependencies"] == ["build"]
    assert item["timeout_ms"] == 1000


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

    def first(self):
        return self.rows[0] if self.rows else None


class _FakeDB:
    def __init__(self, rows=None):
        self.rows = rows or []

    def query(self, *args, **kwargs):
        return _Query(self.rows)

    def commit(self):
        pass


@pytest.fixture
def client_with_roles(monkeypatch):
    fake_user = SimpleNamespace(id=uuid.uuid4(), is_active=True)

    def fake_current_user(request=None, credentials=None, db=None):
        return fake_user

    def fake_db():
        yield _FakeDB([SimpleNamespace(id=uuid.uuid4(), code="admin", name="Administrator")])

    monkeypatch.setattr(security, "user_roles", lambda db, user_id: ["teacher"])
    app.dependency_overrides[security.get_current_user] = fake_current_user
    app.dependency_overrides[security.get_db] = fake_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_admin_routes_require_admin(client_with_roles):
    assert client_with_roles.get("/api/v1/admin/users").status_code == 403
    assert client_with_roles.get("/api/v1/admin/roles").status_code == 403
    assert client_with_roles.get("/api/v1/admin/env-profiles").status_code == 403
    assert client_with_roles.get("/api/v1/admin/settings").status_code == 403
    assert client_with_roles.get("/api/v1/admin/nodes").status_code == 403


def test_admin_can_list_roles(client_with_roles, monkeypatch):
    monkeypatch.setattr(security, "user_roles", lambda db, user_id: ["admin"])
    response = client_with_roles.get("/api/v1/admin/roles")
    assert response.status_code == 200
    assert response.json()[0]["code"] == "admin"


def test_refresh_question_status_flushes_pending_version_changes():
    calls: list[str] = []

    class _StatusQuery:
        def filter(self, *args, **kwargs):
            return self

        def all(self):
            return [("published",)]

    class _FlushAwareDB:
        def flush(self):
            calls.append("flush")

        def query(self, *args, **kwargs):
            calls.append("query")
            return _StatusQuery()

    question = SimpleNamespace(id=uuid.uuid4(), status="draft")
    questions_service.refresh_question_status(_FlushAwareDB(), question)
    assert calls == ["flush", "query"]
    assert question.status == "published"


def test_import_refresh_question_status_flushes_pending_version_changes():
    calls: list[str] = []

    class _StatusQuery:
        def filter(self, *args, **kwargs):
            return self

        def all(self):
            return [("published",)]

    class _FlushAwareDB:
        def flush(self):
            calls.append("flush")

        def query(self, *args, **kwargs):
            calls.append("query")
            return _StatusQuery()

    question = SimpleNamespace(id=uuid.uuid4(), status="draft")
    refresh_import_question_status(_FlushAwareDB(), question)
    assert calls == ["flush", "query"]
    assert question.status == "published"


def test_question_import_only_creates_drafts(client_with_roles, monkeypatch):
    monkeypatch.setattr(security, "user_roles", lambda db, user_id: ["teacher"])
    response = client_with_roles.post(
        "/api/v1/questions/import",
        files={"file": ("pkg.zip", b"not-even-a-zip", "application/zip")},
        data={"publish": "true"},
    )
    assert response.status_code == 400
    assert "drafts" in response.json()["detail"]
