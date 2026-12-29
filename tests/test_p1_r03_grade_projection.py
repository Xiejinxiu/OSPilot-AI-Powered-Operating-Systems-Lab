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


def test_m11_uses_m10_grade_helpers_and_has_no_duplicate_rules():
    for removed in ("_active_questions", "_submission_stats", "_clamp"):
        assert not hasattr(exports, removed)
    assert exports.build_submission_grade_stats is grading_service.build_submission_grade_stats
    assert exports.build_course_gradebook is grading_service.build_course_gradebook
    assert exports.course_grade_questions is grading_service.course_grade_questions


def test_course_grade_questions_accepts_export_scope_filters():
    db = RecordingDB()
    grading_service.course_grade_questions(
        db,
        uuid.uuid4(),
        student_visible=True,
        assignment_id=uuid.uuid4(),
        assignment_question_id=uuid.uuid4(),
    )
    assert db.query_obj.filter_calls == 4


def test_empty_submission_list_has_empty_grade_stats():
    assert grading_service.build_submission_grade_stats(RecordingDB(), []) == {}
