import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.exports as exports  # noqa: E402
import app.modules.grading.service as grading_service  # noqa: E402


class RecordingQuery:
    def __init__(self):
        self.filter_calls = 0

    def join(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        self.filter_calls += 1
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return []


class RecordingDB:
    def __init__(self):
        self.query_obj = RecordingQuery()

    def query(self, *args, **kwargs):
        return self.query_obj


def test_student_gradebook_query_has_opened_assignment_filter():
    db = RecordingDB()
    grading_service.course_grade_questions(db, uuid.uuid4(), student_visible=True)
    assert db.query_obj.filter_calls == 2


def test_teacher_gradebook_query_keeps_future_assignments():
    db = RecordingDB()
    grading_service.course_grade_questions(db, uuid.uuid4())
    assert db.query_obj.filter_calls == 1


@pytest.mark.parametrize("filters,expected_visible", [({"studentVisible": True}, True), ({}, False)])
def test_export_gradebook_delegates_visibility_and_questions_to_m10(
    monkeypatch, filters, expected_visible
):
    captured = {}

    def fake_build_gradebook(db, course_id, only_user_id=None, student_visible=False):
        captured["build_visible"] = student_visible
        captured["only_user_id"] = only_user_id
        return {"courseMax": 0, "students": [], "questions": []}

    def fake_questions(
        db,
        course_id,
        student_visible=False,
        assignment_id=None,
        assignment_question_id=None,
    ):
        captured["questions_visible"] = student_visible
        return []

    monkeypatch.setattr(exports, "build_course_gradebook", fake_build_gradebook)
    monkeypatch.setattr(exports, "course_grade_questions", fake_questions)
    db = RecordingDB()
    job = SimpleNamespace(filters=filters)
    course = SimpleNamespace(id=uuid.uuid4())

    headers, rows = exports._build_gradebook(db, job, course)

    assert headers[0] == "课程代码"
    assert rows == []
    assert captured == {
        "build_visible": expected_visible,
        "only_user_id": None,
        "questions_visible": expected_visible,
    }
