"""HTTP routes for courses and rosters."""

import csv
import io
import secrets
import uuid

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...models import (
    Course,
    Enrollment,
    Role,
    User,
    UserRole,
)
from ...security import (
    current_role_set,
    get_current_user,
    get_db,
    hash_password,
    require_roles,
    user_roles,
)
from ...shared.audit import audit
from ...shared.db_errors import is_unique_violation
from .schemas import CourseTeacherRequest, CreateCourseRequest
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
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="roster too large")
    text_data = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text_data), strict=True)
    required = {"student_no", "name"}
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="CSV must contain student_no and name columns")
    # Normalize the header once, then let DictReader use the cleaned names.
    # Without this, " student_no " passes validation but every row lookup
    # misses silently and the import reports zero students.
    reader.fieldnames = [(name or "").strip() for name in reader.fieldnames]
    if not required.issubset(set(reader.fieldnames)):
        raise HTTPException(status_code=400, detail="CSV must contain student_no and name columns")
    student_role = db.query(Role).filter(Role.code == "student").first()
    if not student_role:
        raise HTTPException(status_code=500, detail="student role missing")
    created: list[dict] = []
    conflicts: list[dict] = []
    total = 0
    processed = 0
    skipped = 0
    existing = 0
    enrolled = 0
    updated = 0
    seen_student_numbers: set[str] = set()

    def conflict(row_number: int, student_no: str, reason: str, existing_roles=None) -> None:
        nonlocal skipped
        skipped += 1
        entry = {"row": row_number, "student_no": student_no, "reason": reason}
        if existing_roles is not None:
            entry["existingRoles"] = existing_roles
        conflicts.append(entry)

    try:
        for row in reader:
            row_number = reader.line_num
            values = [(value or "").strip() for value in row.values() if isinstance(value, str)]
            if not any(values):
                continue
            total += 1
            student_no = (row.get("student_no") or "").strip()
            name = (row.get("name") or "").strip()
            if not student_no:
                conflict(row_number, student_no, "missing_student_no")
                continue
            if student_no in seen_student_numbers:
                conflict(row_number, student_no, "duplicate_student_no_in_file")
                continue
            seen_student_numbers.add(student_no)
            if not name:
                conflict(row_number, student_no, "missing_name")
                continue
            if len(student_no) > 128 or len(name) > 128:
                conflict(row_number, student_no, "field_too_long")
                continue

            account = db.query(User).filter(User.username == student_no).first()
            if account is None:
                initial = secrets.token_urlsafe(8)
                account = User(
                    username=student_no,
                    display_name=name,
                    password_hash=hash_password(initial),
                    must_change_password=True,
                )
                db.add(account)
                db.flush()
                db.add(UserRole(user_id=account.id, role_id=student_role.id))
                db.add(Enrollment(course_id=course_id, user_id=account.id, role="student"))
                db.flush()
                created.append({"username": student_no, "initialPassword": initial})
                enrolled += 1
                processed += 1
                audit(
                    db,
                    user.id,
                    "roster.student.import",
                    "user",
                    str(account.id),
                    course_id,
                    after={
                        "username": student_no,
                        "created": True,
                        "enrolled": True,
                        "role": "student",
                    },
                )
                continue

            system_roles = sorted(user_roles(db, account.id))
            if set(system_roles) != {"student"}:
                conflict(row_number, student_no, "existing_non_student_account", system_roles)
                continue
            if not account.is_active:
                conflict(row_number, student_no, "account_inactive", system_roles)
                continue
            enrollment = (
                db.query(Enrollment)
                .filter(Enrollment.course_id == course_id, Enrollment.user_id == account.id)
                .first()
            )
            if enrollment is not None and enrollment.role != "student":
                conflict(row_number, student_no, "existing_non_student_enrollment")
                continue
            was_enrolled = enrollment is not None
            if not was_enrolled:
                db.add(Enrollment(course_id=course_id, user_id=account.id, role="student"))
                enrolled += 1
            profile_updated = False
            if mode == "update_profile" and account.display_name != name:
                account.display_name = name
                updated += 1
                profile_updated = True
            existing += 1
            processed += 1
            db.flush()
            audit(
                db,
                user.id,
                "roster.student.import",
                "user",
                str(account.id),
                course_id,
                after={
                    "username": student_no,
                    "created": False,
                    "enrolled": not was_enrolled,
                    "profileUpdated": profile_updated,
                    "role": "student",
                },
            )
        audit(
            db,
            user.id,
            "roster.import",
            "course",
            str(course_id),
            course_id,
            after={
                "mode": mode,
                "total": total,
                "processed": processed,
                "created": len(created),
                "existing": existing,
                "enrolled": enrolled,
                "updated": updated,
                "skipped": skipped,
                "conflicts": len(conflicts),
            },
        )
        db.commit()
    except csv.Error as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="invalid CSV") from exc
    except IntegrityError as exc:
        db.rollback()
        if is_unique_violation(exc):
            raise HTTPException(
                status_code=409,
                detail="roster changed during import; retry the import",
            ) from exc
        raise
    except Exception:
        db.rollback()
        raise
    return {
        "total": total,
        "processed": processed,
        "created": created,
        "createdCount": len(created),
        "existing": existing,
        "enrolled": enrolled,
        "updated": updated,
        "skipped": skipped,
        "conflicts": conflicts,
    }
