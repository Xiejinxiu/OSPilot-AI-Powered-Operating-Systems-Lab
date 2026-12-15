import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))


def test_final_total_is_clamped_to_course_bounds():
    from app.main import clamp_final_total

    assert clamp_final_total(100, -20, 100) == 80
    assert clamp_final_total(100, 50, 100) == 100
    assert clamp_final_total(0, -10, 100) == 0
    assert clamp_final_total(80, 0, 100) == 80


def test_appeal_and_adjustment_request_validation():
    from app.main import AppealCreateRequest, AppealResolveRequest, GradeAdjustmentCreateRequest

    appeal = AppealCreateRequest.model_validate({"reason": "复核", "target": "regrade"})
    assert appeal.target == "regrade"
    with pytest.raises(ValidationError):
        AppealCreateRequest.model_validate({"reason": "x", "target": "other"})
    resolved = AppealResolveRequest.model_validate({"action": "uphold", "note": "维持"})
    assert resolved.action == "uphold"
    with pytest.raises(ValidationError):
        AppealResolveRequest.model_validate({"action": "approve", "note": "x"})
    adjustment = GradeAdjustmentCreateRequest.model_validate(
        {"courseId": "00000000-0000-0000-0000-000000000001", "studentId": "00000000-0000-0000-0000-000000000002", "delta": -5, "reason": "复核"}
    )
    assert adjustment.delta == -5
    assert adjustment.course_id is not None
