import sys
import uuid
from pathlib import Path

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


def test_student_export_gradebook_query_has_opened_assignment_filter():
    db = RecordingDB()
    exports._active_questions(db, uuid.uuid4(), student_visible=True)
    assert db.query_obj.filter_calls == 2


def test_teacher_export_gradebook_query_keeps_future_assignments():
    db = RecordingDB()
    exports._active_questions(db, uuid.uuid4())
    assert db.query_obj.filter_calls == 1
