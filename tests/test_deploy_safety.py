import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

from app.deploy_rules import (  # noqa: E402
    bootstrap_should_create_demo_data,
    golden_matches_content,
    publish_gate_satisfied,
    seed_should_publish,
)


class _FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None


class _FakeDB:
    """Minimal DB double that answers the queries build_run_view performs."""

    def __init__(self, results):
        self.results = results

    def query(self, *args, **kwargs):
        return _FakeResult(self.results)


def _result(test_id, status, points, max_points, message, detail=None, layer="L2"):
    return SimpleNamespace(
        test_id=test_id,
        kind="validation",
        layer=layer,
        status=status,
        points=points,
        max_points=max_points,
        message=message,
        detail=detail or {},
    )


def _run():
    return SimpleNamespace(
        id=uuid.uuid4(),
        status="done",
        score=30,
        max_score=100,
        error_code=None,
        kind="initial",
        queued_at=datetime.now(timezone.utc),
        finished_at=datetime.now(timezone.utc),
    )


def test_student_run_view_hides_validation_case_details():
    """Students get the aggregate result, never the hidden case rows."""
    from app.modules.grading.service import build_run_view

    results = [
        _result("fcfs_basic", "fail", 0, 20, "output mismatch"),
        _result("invariants", "pass", 30, 30, ""),
    ]
    view = build_run_view(_FakeDB(results), _run(), teacher_view=False)

    assert "tests" not in view
    assert view["score"] == 30
    assert view["maxScore"] == 100
    assert view["validationsPassed"] == 1
    assert view["validationsTotal"] == 2
    # No hidden case id or message may appear anywhere in the payload.
    serialized = repr(view)
    assert "fcfs_basic" not in serialized
    assert "invariants" not in serialized
    assert "output mismatch" not in serialized


def test_student_run_view_still_exposes_the_compiler_error():
    """The compiler error is explicitly student-visible in the design."""
    from app.modules.grading.service import build_run_view

    results = [_result("build", "fail", 0, 10, "main.c:3:5: error: 'x' undeclared", detail={"kind": "build"}, layer="L1")]
    view = build_run_view(_FakeDB(results), _run(), teacher_view=False)

    assert "main.c:3:5: error" in view["compileError"]
    assert "tests" not in view


def test_teacher_run_view_keeps_validation_case_details():
    """Teachers keep the full per-case breakdown for diagnosis."""
    from app.modules.grading.service import build_run_view

    results = [
        _result("fcfs_basic", "fail", 0, 20, "output mismatch"),
        _result("invariants", "pass", 30, 30, "", detail={"probes": 5}),
    ]
    view = build_run_view(_FakeDB(results), _run(), teacher_view=True)

    assert [t["testId"] for t in view["tests"]] == ["fcfs_basic", "invariants"]
    assert view["tests"][0]["message"] == "output mismatch"
    assert view["tests"][1]["detail"] == {"probes": 5}


def test_bootstrap_creates_demo_data_only_on_a_fresh_platform():
    assert bootstrap_should_create_demo_data(demo_assignment_exists=False) is True
    # A live platform already holds teaching data; a deploy must not touch it.
    assert bootstrap_should_create_demo_data(demo_assignment_exists=True) is False


def test_seeding_never_publishes_a_question_version():
    """Publishing needs validate + a full-score golden run, not a deployment."""
    assert seed_should_publish() is False


def test_publish_gate_requires_a_full_score_golden_run():
    assert publish_gate_satisfied("done", 100, 100) is True
    assert publish_gate_satisfied("done", 90, 100) is False
    assert publish_gate_satisfied("error", 100, 100) is False
    assert publish_gate_satisfied(None, None, 100) is False


def test_golden_run_must_match_the_content_being_published():
    assert golden_matches_content({"contentHash": "abc"}, "abc") is True
    assert golden_matches_content({"contentHash": "abc"}, "def") is False
    # A golden result recorded before hashes existed stays acceptable.
    assert golden_matches_content({"status": "done"}, "abc") is True
