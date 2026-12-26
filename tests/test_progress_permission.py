import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.modules.assignments.router as assignments_router  # noqa: E402
from app.models import Assignment, User  # noqa: E402


class EmptyQuery:
    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return []


class FakeDB:
    def __init__(self, assignment, users):
        self.assignment = assignment
        self.users = users

    def get(self, model, ident):
        if model is Assignment:
            return self.assignment
        if model is User:
            return self.users.get(ident)
        return None

    def query(self, model):
        return EmptyQuery()


def test_teacher_can_read_student_progress(monkeypatch):
    assignment = SimpleNamespace(id=uuid.uuid4(), course_id=uuid.uuid4())
    teacher = SimpleNamespace(id=uuid.uuid4())
    student = SimpleNamespace(id=uuid.uuid4())
    monkeypatch.setattr(assignments_router, "current_role_set", lambda db, user_id: {"teacher"})
    monkeypatch.setattr(assignments_router, "can_view_course_data", lambda db, user, course_id: True)
    monkeypatch.setattr(assignments_router, "course_roles", lambda db, user_id, course_id: {"student"})
    db = FakeDB(assignment, {teacher.id: teacher, student.id: student})
    result = assignments_router.assignment_progress(
        assignment.id,
        studentId=student.id,
        user=teacher,
        db=db,
    )
    assert result["assignmentId"] == str(assignment.id)
    assert result["studentId"] == str(student.id)


def test_student_cannot_read_before_open(monkeypatch):
    assignment = SimpleNamespace(id=uuid.uuid4(), course_id=uuid.uuid4())
    student = SimpleNamespace(id=uuid.uuid4())
    monkeypatch.setattr(assignments_router, "current_role_set", lambda db, user_id: {"student"})
    monkeypatch.setattr(assignments_router, "assignment_visible_to_student", lambda db, user, a: False)
    db = FakeDB(assignment, {student.id: student})
    with pytest.raises(HTTPException) as exc:
        assignments_router.assignment_progress(assignment.id, user=student, db=db)
    assert exc.value.status_code == 404
