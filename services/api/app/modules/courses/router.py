"""HTTP routes for courses and rosters."""

import csv
import io
import secrets
import uuid

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    UploadFile,
)
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from ...models import (
    Course,
    Enrollment,
    Role,
    User,
    UserRole,
)
from ...security import (
    get_current_user,
    get_db,
    hash_password,
    require_roles,
)
from ...shared.audit import audit
from .schemas import CreateCourseRequest
from .service import courses_for_user

router = APIRouter()

DEFAULT_COURSE_TERM = "2026-2027-1"


def _required_text(value: str | None, field: str, max_length: int) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail=f"{field} is required")
    if len(cleaned) > max_length:
        raise HTTPException(status_code=400, detail=f"{field} is too long")
    return cleaned


def _flush_roster(db: Session) -> None:
    """Flush a roster row, turning concurrent-import conflicts into a retryable 409."""
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="roster changed during import; retry the import",
        ) from exc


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
    course = Course(code=code, title=title, term=term)
    db.add(course)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="course code already exists") from exc
    audit(db, user.id, "course.create", "course", str(course.id), course.id, after={"code": course.code})
    db.commit()
    return {"id": str(course.id), "code": course.code, "title": course.title, "term": course.term}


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


@router.post("/api/v1/courses/{course_id}/roster/import")
async def import_roster(
    course_id: uuid.UUID,
    file: UploadFile = File(...),
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    course = db.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    raw = await file.read()
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="roster too large")
    text_data = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text_data))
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
    existing = 0
    enrolled = 0
    for row in reader:
        student_no = (row.get("student_no") or "").strip()
        name = (row.get("name") or "").strip()
        if not student_no or not name:
            continue
        if len(student_no) > 128 or len(name) > 128:
            raise HTTPException(
                status_code=400,
                detail=f"row {reader.line_num}: student_no and name must be at most 128 characters",
            )
        account = db.query(User).filter(User.username == student_no).first()
        row_created = account is None
        if account is None:
            initial = secrets.token_urlsafe(8)
            account = User(
                username=student_no,
                display_name=name,
                password_hash=hash_password(initial),
                must_change_password=True,
            )
            db.add(account)
            _flush_roster(db)
            db.add(UserRole(user_id=account.id, role_id=student_role.id))
            created.append({"username": student_no, "initialPassword": initial})
        else:
            account.display_name = name or account.display_name
            existing += 1
            if not db.query(UserRole).filter(
                UserRole.user_id == account.id, UserRole.role_id == student_role.id
            ).first():
                db.add(UserRole(user_id=account.id, role_id=student_role.id))
        was_enrolled = bool(
            db.query(Enrollment).filter(
                Enrollment.course_id == course_id, Enrollment.user_id == account.id
            ).first()
        )
        if not was_enrolled:
            db.add(Enrollment(course_id=course_id, user_id=account.id, role="student"))
            enrolled += 1
        # Autoflush is disabled on the production session.  Persist this
        # row's role/enrollment before looking up the same account again, or
        # a duplicate student_no in one CSV would insert two enrollments and
        # fail the unique constraint at commit time.
        _flush_roster(db)
        audit(
            db,
            user.id,
            "roster.student.import",
            "user",
            str(account.id),
            course_id,
            after={
                "username": student_no,
                "created": row_created,
                "enrolled": not was_enrolled,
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
        after={"created": len(created), "existing": existing, "enrolled": enrolled},
    )
    db.commit()
    return {"created": created, "existing": existing, "enrolled": enrolled}
