"""Rules that keep a routine deployment from mutating teaching data.

Initializing a platform and deploying a new build are different operations:

* Initialization creates the first admin/teacher/student accounts, the demo
  course and the seed assignment.  It runs once, on a fresh database.
* Deployment replaces code and images.  It must not change questions, question
  versions, assignments or published scores that teachers already rely on.

The functions here are pure so both decisions are testable without a database.
"""
from __future__ import annotations

from typing import Any


def bootstrap_should_create_demo_data(demo_assignment_exists: bool) -> bool:
    """Demo accounts/course/assignment are created only on a fresh platform.

    ``bootstrap`` runs on every deployment.  Once the demo assignment exists the
    database already holds teaching data, so bootstrap must not create or
    rewrite any of it.  Re-running bootstrap on a live platform would otherwise
    re-open a closed assignment and republish the seed question.
    """
    return not demo_assignment_exists


def seed_should_publish() -> bool:
    """Seeding never publishes a question version by itself.

    Publishing requires ``validate`` plus a full-score ``golden-run`` for the
    exact content.  A deployment that imports a package must therefore leave
    the version as a draft; promoting it is an explicit operator action.
    """
    return False


def publish_gate_satisfied(golden_status: Any, golden_score: Any, max_score: Any) -> bool:
    """A version may be published only after a full-score golden run."""
    if str(golden_status or "") != "done":
        return False
    try:
        return int(golden_score) == int(max_score)
    except (TypeError, ValueError):
        return False


def golden_matches_content(golden: Any, content_hash: Any) -> bool:
    """Whether a golden run was produced for the content that is being published.

    A golden result recorded before this field existed carries no hash; such a
    result is accepted so that already-published questions stay publishable,
    while every newly recorded golden result is bound to its content.
    """
    if not isinstance(golden, dict):
        return False
    recorded = golden.get("contentHash")
    if not recorded:
        return True
    return str(recorded) == str(content_hash or "")
