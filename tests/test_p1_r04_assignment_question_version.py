import ast
import inspect
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.modules.assignments.router as assignments_router  # noqa: E402
import app.modules.assignments.service as assignments_service  # noqa: E402
import app.modules.questions.router as questions_router  # noqa: E402
import app.modules.questions.service as questions_service  # noqa: E402
import app.modules.sessions.service as sessions_service  # noqa: E402
import app.services.regrade_service as regrade_service  # noqa: E402


def test_m05_service_is_the_only_published_aqv_cascade_implementation():
    assert hasattr(assignments_service, "create_assignment_question_version")
    assert hasattr(
        assignments_service, "apply_question_version_to_published_assignments"
    )
    assert hasattr(assignments_service, "published_assignment_targets")
    assert not hasattr(
        questions_service, "apply_question_version_to_published_assignments"
    )
    assert not hasattr(questions_service, "published_assignment_targets")

    service_source = inspect.getsource(assignments_service)
    questions_service_source = inspect.getsource(questions_service)
    assert "def create_assignment_question_version" in service_source
    assert "def apply_question_version_to_published_assignments" in service_source
    assert "AssignmentQuestionVersion(" not in questions_service_source
    assert "invalidate_question_sessions" not in questions_service_source
    assert "enqueue_auto_regrade" not in questions_service_source

    assert (
        questions_router.apply_question_version_to_published_assignments
        is assignments_service.apply_question_version_to_published_assignments
    )
    assert (
        assignments_router.create_assignment_question_version
        is assignments_service.create_assignment_question_version
    )


def test_cascade_function_definitions_only_exist_in_m05_service():
    production_root = ROOT / "services" / "api" / "app"
    definitions: dict[str, list[str]] = {
        "create_assignment_question_version": [],
        "apply_question_version_to_published_assignments": [],
        "published_assignment_targets": [],
    }
    for path in production_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in definitions:
                definitions[node.name].append(path.relative_to(production_root).as_posix())

    assert definitions == {
        "create_assignment_question_version": ["modules/assignments/service.py"],
        "apply_question_version_to_published_assignments": ["modules/assignments/service.py"],
        "published_assignment_targets": ["modules/assignments/service.py"],
    }


def test_m04_publish_keeps_commit_and_delegates_cascade():
    source = inspect.getsource(questions_router.publish_question_version)

    assert "apply_question_version_to_published_assignments(" in source
    assert "AssignmentQuestionVersion(" not in source
    assert "invalidate_question_sessions(" not in source
    assert "enqueue_auto_regrade(" not in source
    assert "db.commit()" in source


def test_m05_published_branch_has_no_duplicate_cascade_and_keeps_commit():
    source = inspect.getsource(assignments_router.update_assignment_question)

    assert "create_assignment_question_version(" in source
    assert "AssignmentQuestionVersion(" not in source
    assert "new_aqv = AssignmentQuestionVersion(" not in source
    assert "max_version" not in source
    assert "enqueue_auto_regrade(" not in source
    assert "db.commit()" in source


def test_m05_service_has_no_commit_rollback_or_local_frozen_cascade_helpers():
    source = inspect.getsource(assignments_service)

    assert ".commit(" not in source
    assert ".rollback(" not in source
    assert "def invalidate_question_sessions" not in source
    assert "def enqueue_auto_regrade" not in source
    assert (
        assignments_service.invalidate_question_sessions
        is sessions_service.invalidate_question_sessions
    )
    assert (
        assignments_service.enqueue_auto_regrade
        is regrade_service.enqueue_auto_regrade
    )
    assert sessions_service.invalidate_question_sessions.__module__ == "app.modules.sessions.service"
    assert regrade_service.enqueue_auto_regrade.__module__ == "app.services.regrade_service"


def _draft_branch(update_source: str) -> ast.If:
    tree = ast.parse(textwrap.dedent(update_source))
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if not (
            isinstance(test, ast.Compare)
            and isinstance(test.left, ast.Attribute)
            and test.left.attr == "status"
        ):
            continue
        if any(
            isinstance(comparator, ast.Constant) and comparator.value == "draft"
            for comparator in test.comparators
        ):
            return node
    raise AssertionError("draft branch not found in update_assignment_question")


def _call_names(nodes: list[ast.AST]) -> set[str]:
    names: set[str] = set()
    for root in nodes:
        for node in ast.walk(root):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name):
                names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                names.add(node.func.attr)
    return names


def test_m05_draft_branch_never_calls_published_cascade_helper():
    source = inspect.getsource(assignments_router.update_assignment_question)
    draft = _draft_branch(source)
    calls = _call_names(list(draft.body))

    assert "create_assignment_question_version" not in calls
    assert "AssignmentQuestionVersion" not in calls
    assert "enqueue_auto_regrade" not in calls
    assert "invalidate_question_sessions" not in calls

    tree = ast.parse(textwrap.dedent(source))
    helper_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id == "create_assignment_question_version")
            or (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "create_assignment_question_version"
            )
        )
    ]
    assert helper_calls
    assert all(call.lineno > draft.end_lineno for call in helper_calls)
