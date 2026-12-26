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


@router.get("/api/v1/courses")
def list_courses(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    return courses_for_user(db, user)


@router.post("/api/v1/courses")
def create_course(
    payload: CreateCourseRequest,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    course = Course(code=payload.code, title=payload.title, term=payload.term)
    db.add(course)
    db.flush()
    audit(db, user.id, "course.create", "course", str(course.id), course.id, after={"code": course.code})
    db.commit()
    return {"id": str(course.id), "code": course.code, "title": course.title, "term": course.term}


@router.get("/api/v1/courses/{course_id}/roster")
def roster(
    course_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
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
    if not reader.fieldnames or not required.issubset({f.strip() for f in reader.fieldnames}):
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
            db.flush()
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
