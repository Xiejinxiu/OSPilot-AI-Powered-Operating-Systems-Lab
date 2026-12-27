"""Course membership and course-visibility rules."""

import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...models import Course, Enrollment, User
from ...security import current_role_set


def courses_for_user(db: Session, user: User) -> list[dict]:
    """Courses visible to a user, each with the user's role in it."""
    roles = current_role_set(db, user.id)
    if "admin" in roles or "teacher" in roles:
        courses = db.query(Course).order_by(Course.created_at.asc()).all()
    else:
        courses = (
            db.query(Course)
            .join(Enrollment, Enrollment.course_id == Course.id)
            .filter(Enrollment.user_id == user.id)
            .order_by(Course.created_at.asc())
            .all()
        )
    rows = []
    for c in courses:
        course_role = next(iter(course_roles(db, user.id, c.id)), None)
        if course_role is None:
            # Teachers and administrators can manage every teaching course
            # even without an enrollment row.  Report that effective role
            # instead of returning a misleading null.
            if "admin" in roles:
                course_role = "admin"
            elif "teacher" in roles:
                course_role = "teacher"
        rows.append(
            {
                "id": str(c.id),
                "code": c.code,
                "title": c.title,
                "term": c.term,
                "status": c.status,
                "role": course_role,
            }
        )
    return rows


def course_roles(db: Session, user_id: uuid.UUID, course_id: uuid.UUID) -> set[str]:
    rows = db.query(Enrollment.role).filter(
        Enrollment.course_id == course_id, Enrollment.user_id == user_id
    ).all()
    return {r[0] for r in rows}


def can_view_course_data(db: Session, user: User, course_id: uuid.UUID) -> bool:
    roles = current_role_set(db, user.id)
    if "admin" in roles:
        return True
    if "teacher" in roles:
        return True
    return bool(course_roles(db, user.id, course_id))


def require_course_enrollment(db: Session, user: User, course_id: uuid.UUID) -> None:
    if not can_view_course_data(db, user, course_id):
        raise HTTPException(status_code=403, detail="course access denied")
