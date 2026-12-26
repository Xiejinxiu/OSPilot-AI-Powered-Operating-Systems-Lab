"""Audit-log writer shared by every domain."""

import uuid
from typing import Optional

from sqlalchemy.orm import Session

from ..models import AuditLog


def audit(
    db: Session,
    actor_id: Optional[uuid.UUID],
    action: str,
    resource_type: str,
    resource_id: str,
    course_id: Optional[uuid.UUID] = None,
    before: dict | None = None,
    after: dict | None = None,
    result: str = "ok",
) -> None:
    db.add(
        AuditLog(
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            course_id=course_id,
            request_id=str(uuid.uuid4()),
            before_summary=before,
            after_summary=after,
            result=result,
        )
    )
