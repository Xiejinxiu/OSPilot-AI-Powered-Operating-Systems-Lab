"""Export access rules."""

from sqlalchemy.orm import Session

from ...models import ExportJob, User
from ...security import current_role_set


def export_media_type(path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if suffix == ".csv":
        return "text/csv; charset=utf-8"
    if suffix == ".zip":
        return "application/zip"
    return "application/octet-stream"


def can_access_export(db: Session, user: User, job: ExportJob) -> bool:
    roles = current_role_set(db, user.id)
    if roles & {"teacher", "admin"}:
        return True
    return job.requested_by == user.id
