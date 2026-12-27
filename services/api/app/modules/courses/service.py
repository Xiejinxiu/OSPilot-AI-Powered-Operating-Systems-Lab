"""Course membership and course-visibility rules."""

import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...models import Course, Enrollment, User
from ...security import current_role_set

COURSE_STATUS_DRAFT = "draft"
COURSE_STATUS_ACTIVE = "active"
COURSE_STATUS_ARCHIVED = "archived"
COURSE_STATUSES = {COURSE_STATUS_DRAFT, COURSE_STATUS_ACTIVE, COURSE_STATUS_ARCHIVED}
COURSE_ROLE_STUDENT = "student"
COURSE_ROLE_TEACHER = "teacher"


def courses_for_user(db: Session, user: User) -> list[dict]:
    """Courses visible to a user, each with the user's role in it."""
    roles = current_role_set(db, user.id)
    if "admin" in roles or "teacher" in roles:
        courses = db.query(Course).order_by(Course.created_at.asc()).all()
    else:
        courses = (
            db.query(Course)
            .join(Enrollment, Enrollment.course_id == Course.id)
            .filter(
                Enrollment.user_id == user.id,
                Enrollment.role == COURSE_ROLE_STUDENT,
                Course.status.in_([COURSE_STATUS_ACTIVE, COURSE_STATUS_ARCHIVED]),
            )
            .order_by(Course.created_at.asc())
            .all()
        )
    return [course_view(db, user, course, roles=roles) for course in courses]


def course_roles(db: Session, user_id: uuid.UUID, course_id: uuid.UUID) -> set[str]:
    rows = db.query(Enrollment.role).filter(
        Enrollment.course_id == course_id, Enrollment.user_id == user_id
    ).all()
    return {r[0] for r in rows}


def course_role(db: Session, user_id: uuid.UUID, course_id: uuid.UUID) -> str | None:
    return next(iter(course_roles(db, user_id, course_id)), None)


def is_course_teacher(db: Session, user_id: uuid.UUID, course_id: uuid.UUID) -> bool:
    return COURSE_ROLE_TEACHER in course_roles(db, user_id, course_id)


def is_admin(db: Session, user_id: uuid.UUID) -> bool:
    return "admin" in current_role_set(db, user_id)


def can_manage_roster(db: Session, user: User, course: Course) -> bool:
    """Whether this user may import/maintain the course roster.

    Teachers need an explicit per-course teacher enrollment; a global teacher
    role alone is never enough.  Archived courses accept no new roster writes.
    """
    if course.status == COURSE_STATUS_ARCHIVED:
        return False
    return is_admin(db, user.id) or is_course_teacher(db, user.id, course.id)


def require_course_roster_import(db: Session, user: User, course: Course) -> None:
    roles = current_role_set(db, user.id)
    if "admin" not in roles and not is_course_teacher(db, user.id, course.id):
        raise HTTPException(status_code=403, detail="course roster access denied")
    if course.status == COURSE_STATUS_ARCHIVED:
        raise HTTPException(status_code=409, detail="course is archived")


def can_student_access_course(db: Session, user: User, course: Course) -> bool:
    """Students may read active courses and archived history, never drafts."""
    return (
        course.status in {COURSE_STATUS_ACTIVE, COURSE_STATUS_ARCHIVED}
        and COURSE_ROLE_STUDENT in course_roles(db, user.id, course.id)
    )


def can_start_course_activity(db: Session, user: User, course: Course) -> bool:
    return (
        course.status == COURSE_STATUS_ACTIVE
        and COURSE_ROLE_STUDENT in course_roles(db, user.id, course.id)
    )


def can_submit_course_work(db: Session, user: User, course: Course) -> bool:
    return can_start_course_activity(db, user, course)


def can_publish_course_content(course: Course) -> bool:
    return course.status in {COURSE_STATUS_DRAFT, COURSE_STATUS_ACTIVE}


def require_course_activity(db: Session, user: User, course: Course | None) -> None:
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    if course.status != COURSE_STATUS_ACTIVE:
        raise HTTPException(status_code=409, detail="course is not active")
    if COURSE_ROLE_STUDENT not in course_roles(db, user.id, course.id):
        raise HTTPException(status_code=403, detail="not enrolled")


def require_course_content_editable(course: Course) -> None:
    if not can_publish_course_content(course):
        raise HTTPException(status_code=409, detail="course is archived")


def can_read_course(db: Session, user: User, course: Course) -> bool:
    roles = current_role_set(db, user.id)
    if roles & {"teacher", "admin"}:
        return True
    return can_student_access_course(db, user, course)


def course_view(
    db: Session,
    user: User,
    course: Course,
    *,
    roles: set[str] | None = None,
) -> dict:
    system_roles = roles if roles is not None else current_role_set(db, user.id)
    course_role_value = course_role(db, user.id, course.id)
    return {
        "id": str(course.id),
        "code": course.code,
        "title": course.title,
        "term": course.term,
        "status": course.status,
        "systemRoles": sorted(system_roles),
        "courseRole": course_role_value,
        # Deprecated compatibility alias.  New callers use courseRole and
        # systemRoles separately.
        "role": course_role_value,
        "canImportRoster": can_manage_roster(db, user, course),
    }


def can_view_course_data(db: Session, user: User, course_id: uuid.UUID) -> bool:
    course = db.get(Course, course_id)
    return bool(course and can_read_course(db, user, course))


def require_course_enrollment(db: Session, user: User, course_id: uuid.UUID) -> None:
    if not can_view_course_data(db, user, course_id):
        raise HTTPException(status_code=403, detail="course access denied")
