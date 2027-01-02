import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

from app.main import app  # noqa: E402


def test_contract_route_aliases_are_registered():
    paths = set(app.openapi()["paths"])
    assert "/api/v1/teacher/assignments/{assignment_id}/due" in paths
    assert "/api/v1/teacher/submissions/{submission_id}/source" in paths
    assert "/api/v1/users/{user_id}/reset-password" in paths
    assert "/api/v1/assignments/{assignment_id}/progress" in paths
    assert "/api/v1/assignments/{assignment_id}/questions/{aqid}" in paths
    assert "/api/v1/admin/overview" in paths
    assert "/api/v1/admin/nodes" in paths
    assert "/api/v1/teacher/questions/{question_id}/versions/{version}/export" in paths
    assert "/api/v1/courses/{course_id}/teachers" in paths
    assert "/api/v1/courses/{course_id}/teachers/{teacher_id}" in paths
    assert "/api/v1/courses/{course_id}/activate" in paths
    assert "/api/v1/courses/{course_id}/archive" in paths
    assert "/api/v1/courses/{course_id}/roster/template" in paths
    assert "/api/v1/courses/{course_id}/roster/students" in paths
    assert "/api/v1/admin/users/import" in paths
    assert "/api/v1/admin/users/import/template" in paths
