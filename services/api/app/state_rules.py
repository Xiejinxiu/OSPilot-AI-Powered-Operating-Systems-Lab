"""Small pure rules shared by API and worker code.

Keeping these decisions outside the request/worker loops makes the important
state invariants directly testable without a database.
"""
from __future__ import annotations

from typing import Any


def run_belongs_to_current_version(run_version_id: Any, current_version_id: Any) -> bool:
    """Only a run of the currently-effective assignment-question version may replace current."""
    return current_version_id is not None and run_version_id == current_version_id


def effective_gdb_requested(enabled: bool, required: bool) -> bool:
    """A question requiring gdb cannot be weakened by an omitted client flag."""
    return bool(enabled or required)


def is_build_case(test_id: str, detail: Any) -> bool:
    """Recognize build cases even when the package did not use the literal id 'build'."""
    return test_id == "build" or (isinstance(detail, dict) and detail.get("kind") == "build")
