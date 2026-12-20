"""Idempotency fingerprints for submission requests.

A retry must be compared with the fingerprint stored by the first accepted
request.  The fingerprint therefore only contains immutable request identity
fields.  Question/assignment versions and session generations are execution
context saved on the submission, not part of the retry comparison.

The legacy helpers preserve compatibility with submissions written by earlier
releases, whose fingerprint also included the version pointers and the session
generation that existed at submission time.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def _digest(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def request_fingerprint(user_id: Any, assignment_question_id: Any, lab_session_id: Any) -> str:
    """Fingerprint v2: immutable request identity only."""
    return _digest(
        {
            "fingerprintVersion": 2,
            "userId": str(user_id),
            "assignmentQuestionId": str(assignment_question_id),
            "labSessionId": str(lab_session_id),
        }
    )


def legacy_request_fingerprint(
    user_id: Any,
    assignment_question_id: Any,
    assignment_question_version_id: Any,
    question_version_id: Any,
    lab_session_id: Any,
    generation: int,
) -> str:
    """Exact copy of the pre-v2 formula, used only to verify old submissions."""
    return _digest(
        {
            "userId": str(user_id),
            "assignmentQuestionId": str(assignment_question_id),
            "assignmentQuestionVersionId": str(assignment_question_version_id),
            "questionVersionId": str(question_version_id),
            "labSessionId": str(lab_session_id),
            "generation": int(generation),
        }
    )


def fingerprints_match(
    stored_fingerprint: str,
    *,
    user_id: Any,
    assignment_question_id: Any,
    lab_session_id: Any,
    existing_assignment_question_version_id: Any,
    existing_question_version_id: Any,
    snapshot_generation: int | None,
) -> bool:
    """Check a retry against a stored fingerprint.

    v2 submissions are checked against immutable request fields.  A legacy
    submission is checked against the version pointers and generation saved
    with it, so later version changes do not turn its own retry into a 409.
    """
    if not stored_fingerprint:
        return False
    if stored_fingerprint == request_fingerprint(user_id, assignment_question_id, lab_session_id):
        return True
    if snapshot_generation is None:
        return False
    return stored_fingerprint == legacy_request_fingerprint(
        user_id,
        assignment_question_id,
        existing_assignment_question_version_id,
        existing_question_version_id,
        lab_session_id,
        snapshot_generation,
    )
