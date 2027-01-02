"""HTTP routes for courses and rosters."""

import uuid

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...models import Course, Enrollment, User
from ...security import (
    current_role_set,
    get_current_user,
    get_db,
    require_roles,
    user_roles,
)
from ...shared.audit import audit
from ...shared.db_errors import is_unique_violation
from .roster import (
    add_single_roster_student,
    import_roster_bytes,
    lock_course_for_roster,
    roster_template_response,
)
from .schemas import CourseTeacherRequest, CreateCourseRequest, RosterStudentAddRequest
from .service import (
    COURSE_ROLE_TEACHER,
    COURSE_STATUS_ACTIVE,
    COURSE_STATUS_ARCHIVED,
    COURSE_STATUS_DRAFT,
    course_view,
    count_effective_course_teachers,
    courses_for_user,
    require_course_roster_import,
)

router = APIRouter()

DEFAULT_COURSE_TERM = "2026-2027-1"


def _required_text(value: str | None, field: str, max_length: int) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail=f"{field} is required")
    if len(cleaned) > max_length:
        raise HTTPException(status_code=400, detail=f"{field} is too long")
    return cleaned


@router.get("/api/v1/courses")
def list_courses(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    return courses_for_user(db, user)


@router.post("/api/v1/courses")
def create_course(
    payload: CreateCourseRequest,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    code = _required_text(payload.code, "code", 64)
    title = _required_text(payload.title, "title", 256)
    term = (payload.term or "").strip() or DEFAULT_COURSE_TERM
    if len(term) > 64:
        raise HTTPException(status_code=400, detail="term is too long")
    if db.query(Course.id).filter(Course.code == code).first():
        raise HTTPException(status_code=409, detail="course code already exists")
    course = Course(code=code, title=title, term=term, status=COURSE_STATUS_DRAFT)
    db.add(course)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        if is_unique_violation(exc):
            raise HTTPException(status_code=409, detail="course code already exists") from exc
        raise
    audit(
        db,
        user.id,
        "course.create",
        "course",
        str(course.id),
        course.id,
        after={"code": course.code, "status": course.status},
    )
    db.commit()
    return {
        "id": str(course.id),
        "code": course.code,
        "title": course.title,
        "term": course.term,
        "status": course.status,
    }


def _transition_course(course_id: uuid.UUID, target_status: str, actor: User, db: Session) -> dict:
    course = db.query(Course).filter(Course.id == course_id).with_for_update().first()
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    if course.status == target_status:
        return course_view(db, actor, course)
    before = course.status
    course.status = target_status
    db.flush()
    action = "course.activate" if target_status == COURSE_STATUS_ACTIVE else "course.archive"
    audit(
        db,
        actor.id,
        action,
        "course",
        str(course.id),
        course.id,
        before={"status": before},
        after={"status": target_status},
    )
    db.commit()
    return course_view(db, actor, course)


@router.post("/api/v1/courses/{course_id}/activate")
def activate_course(
    course_id: uuid.UUID,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    return _transition_course(course_id, COURSE_STATUS_ACTIVE, user, db)


@router.post("/api/v1/courses/{course_id}/archive")
def archive_course(
    course_id: uuid.UUID,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    return _transition_course(course_id, COURSE_STATUS_ARCHIVED, user, db)


@router.get("/api/v1/courses/{course_id}/roster")
def roster(
    course_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    if db.get(Course, course_id) is None:
        raise HTTPException(status_code=404, detail="course not found")
    rows = (
        db.query(Enrollment, User)
        .join(User, User.id == Enrollment.user_id)
        .filter(Enrollment.course_id == course_id)
        .order_by(User.username.asc())
        .all()
    )
    return [
        {
            "userId": str(u.id),
            "username": u.username,
            "displayName": u.display_name,
            "role": e.role,
            "mustChangePassword": u.must_change_password,
        }
        for e, u in rows
    ]


def _teacher_view(db: Session, enrollment: Enrollment, account: User) -> dict:
    return {
        "userId": str(account.id),
        "username": account.username,
        "displayName": account.display_name,
        "courseRole": enrollment.role,
        "systemRoles": sorted(user_roles(db, account.id)),
    }


@router.get("/api/v1/courses/{course_id}/teachers")
def list_course_teachers(
    course_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    if db.get(Course, course_id) is None:
        raise HTTPException(status_code=404, detail="course not found")
    rows = (
        db.query(Enrollment, User)
        .join(User, User.id == Enrollment.user_id)
        .filter(
            Enrollment.course_id == course_id,
            Enrollment.role == COURSE_ROLE_TEACHER,
        )
        .order_by(User.username.asc())
        .all()
    )
    return [_teacher_view(db, enrollment, account) for enrollment, account in rows]


@router.post("/api/v1/courses/{course_id}/teachers")
def add_course_teacher(
    course_id: uuid.UUID,
    payload: CourseTeacherRequest,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    # Unified lock order: target User first, then the Course row.
    account = db.query(User).filter(User.id == payload.user_id).with_for_update().first()
    if account is None:
        raise HTTPException(status_code=404, detail="user not found")
    course = db.query(Course).filter(Course.id == course_id).with_for_update().first()
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    if course.status == COURSE_STATUS_ARCHIVED:
        raise HTTPException(status_code=409, detail="course is archived")
    if not account.is_active:
        raise HTTPException(status_code=400, detail="target user is inactive")
    if "teacher" not in user_roles(db, account.id):
        raise HTTPException(status_code=400, detail="target user must have the teacher role")
    enrollment = (
        db.query(Enrollment)
        .filter(Enrollment.course_id == course.id, Enrollment.user_id == account.id)
        .with_for_update()
        .first()
    )
    if enrollment is not None:
        if enrollment.role == COURSE_ROLE_TEACHER:
            return _teacher_view(db, enrollment, account)
        raise HTTPException(
            status_code=409,
            detail="user already has a non-teacher enrollment in this course",
        )
    enrollment = Enrollment(course_id=course.id, user_id=account.id, role=COURSE_ROLE_TEACHER)
    db.add(enrollment)
    db.flush()
    audit(
        db,
        user.id,
        "course.teacher.add",
        "course",
        str(course.id),
        course.id,
        after={"userId": str(account.id), "courseRole": COURSE_ROLE_TEACHER},
    )
    db.commit()
    return _teacher_view(db, enrollment, account)


@router.delete("/api/v1/courses/{course_id}/teachers/{teacher_id}")
def remove_course_teacher(
    course_id: uuid.UUID,
    teacher_id: uuid.UUID,
    confirmRemoveLast: bool = Query(default=False),
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    # Same lock order as add: target User -> Course -> Enrollment.
    db.query(User).filter(User.id == teacher_id).with_for_update().first()
    course = db.query(Course).filter(Course.id == course_id).with_for_update().first()
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    if course.status == COURSE_STATUS_ARCHIVED:
        raise HTTPException(status_code=409, detail="course is archived")
    enrollment = (
        db.query(Enrollment)
        .filter(
            Enrollment.course_id == course.id,
            Enrollment.user_id == teacher_id,
            Enrollment.role == COURSE_ROLE_TEACHER,
        )
        .with_for_update()
        .first()
    )
    if enrollment is None:
        raise HTTPException(status_code=404, detail="course teacher not found")
    other_effective = count_effective_course_teachers(
        db,
        course.id,
        exclude_user_id=teacher_id,
    )
    last_teacher = other_effective == 0
    if last_teacher and not confirmRemoveLast:
        raise HTTPException(
            status_code=409,
            detail="removing the last course teacher requires confirmRemoveLast=true",
        )
    db.delete(enrollment)
    db.flush()
    audit(
        db,
        user.id,
        "course.teacher.remove",
        "course",
        str(course.id),
        course.id,
        after={
            "userId": str(teacher_id),
            "lastTeacher": last_teacher,
            "lastTeacherConfirmed": bool(last_teacher and confirmRemoveLast),
        },
    )
    db.commit()
    return {"ok": True, "courseId": str(course.id), "userId": str(teacher_id), "lastTeacher": last_teacher}


@router.get("/api/v1/courses/{course_id}/roster/template")
def download_roster_template(
    course_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> Response:
    if db.get(Course, course_id) is None:
        raise HTTPException(status_code=404, detail="course not found")
    return roster_template_response()


@router.post("/api/v1/courses/{course_id}/roster/students")
def add_roster_student(
    course_id: uuid.UUID,
    payload: RosterStudentAddRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    require_course_roster_import(db, user, course)
    course = lock_course_for_roster(db, course_id)
    return add_single_roster_student(
        db,
        actor=user,
        course=course,
        raw_student_no=payload.student_no,
        raw_name=payload.name,
    )


@router.post("/api/v1/courses/{course_id}/roster/import")
async def import_roster(
    course_id: uuid.UUID,
    file: UploadFile = File(...),
    mode: str = Form(default="safe"),
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    course = db.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    require_course_roster_import(db, user, course)
    roles = current_role_set(db, user.id)
    if mode not in {"safe", "update_profile"}:
        raise HTTPException(status_code=400, detail="mode must be safe or update_profile")
    if mode == "update_profile" and "admin" not in roles:
        raise HTTPException(status_code=403, detail="teachers may only use safe import mode")
    raw = await file.read()
    course = lock_course_for_roster(db, course_id)
    return import_roster_bytes(
        db,
        actor=user,
        course=course,
        raw=raw,
        mode=mode,
        audit_scope="course",
    )
