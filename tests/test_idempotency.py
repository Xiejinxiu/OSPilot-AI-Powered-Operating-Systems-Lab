import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))

from app.idempotency import fingerprints_match, legacy_request_fingerprint, request_fingerprint  # noqa: E402
from app.state_rules import (  # noqa: E402
    effective_gdb_requested,
    is_build_case,
    run_belongs_to_current_version,
)


def test_new_fingerprint_is_independent_of_version_and_generation():
    user = "user-1"
    aq = "aq-1"
    session = "session-1"
    stored = request_fingerprint(user, aq, session)

    assert fingerprints_match(
        stored,
        user_id=user,
        assignment_question_id=aq,
        lab_session_id=session,
        existing_assignment_question_version_id="old-aqv",
        existing_question_version_id="old-qv",
        snapshot_generation=3,
    )

    # A retry must not be invalidated by a later version change.
    assert fingerprints_match(
        stored,
        user_id=user,
        assignment_question_id=aq,
        lab_session_id=session,
        existing_assignment_question_version_id="new-aqv",
        existing_question_version_id="new-qv",
        snapshot_generation=9,
    )


def test_new_fingerprint_rejects_dataset_change():
    stored = request_fingerprint("user-1", "aq-1", "session-1")
    assert not fingerprints_match(
        stored,
        user_id="user-1",
        assignment_question_id="aq-1",
        lab_session_id="other-session",
        existing_assignment_question_version_id="old-aqv",
        existing_question_version_id="old-qv",
        snapshot_generation=1,
    )


def test_legacy_fingerprint_formula_is_exact():
    payload = {
        "userId": "user-1",
        "assignmentQuestionId": "aq-1",
        "assignmentQuestionVersionId": "aqv-1",
        "questionVersionId": "qv-1",
        "labSessionId": "session-1",
        "generation": 2,
    }
    expected = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    assert legacy_request_fingerprint(
        "user-1", "aq-1", "aqv-1", "qv-1", "session-1", 2
    ) == expected


def test_legacy_submission_retry_uses_saved_context():
    stored = legacy_request_fingerprint(
        "user-1", "aq-1", "aqv-v1", "qv-v1", "session-1", 2
    )
    assert fingerprints_match(
        stored,
        user_id="user-1",
        assignment_question_id="aq-1",
        lab_session_id="session-1",
        existing_assignment_question_version_id="aqv-v1",
        existing_question_version_id="qv-v1",
        snapshot_generation=2,
    )


def test_legacy_submission_retry_rejects_wrong_request():
    stored = legacy_request_fingerprint(
        "user-1", "aq-1", "aqv-v1", "qv-v1", "session-1", 2
    )
    assert not fingerprints_match(
        stored,
        user_id="user-1",
        assignment_question_id="aq-1",
        lab_session_id="session-2",
        existing_assignment_question_version_id="aqv-v1",
        existing_question_version_id="qv-v1",
        snapshot_generation=2,
    )


def test_only_current_version_run_can_replace_current():
    from types import SimpleNamespace

    current = SimpleNamespace(assignment_question_version_id="aqv-v2")
    old = SimpleNamespace(assignment_question_version_id="aqv-v1")
    assert run_belongs_to_current_version(current.assignment_question_version_id, "aqv-v2")
    assert not run_belongs_to_current_version(old.assignment_question_version_id, "aqv-v2")
    assert not run_belongs_to_current_version("aqv-v2", None)


def test_gdb_requirement_wins_over_client_flag():
    assert effective_gdb_requested(False, True)
    assert effective_gdb_requested(False, False) is False
    assert effective_gdb_requested(True, False)


def test_build_case_is_recognized_by_detail():
    assert is_build_case("build", {})
    assert is_build_case("compile", {"kind": "build"})
    assert not is_build_case("test_1", {})
    assert not is_build_case("test_1", None)
