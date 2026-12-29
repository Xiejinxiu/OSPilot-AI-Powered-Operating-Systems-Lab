"""Shared student roster import logic for course and platform-level imports."""

import csv
import io
import re
import secrets
import uuid

from fastapi import HTTPException, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...models import Course, Enrollment, Role, User, UserRole
from ...security import hash_password, user_roles
from ...shared.audit import audit
from ...shared.db_errors import is_unique_violation
from .service import COURSE_ROLE_STUDENT, COURSE_STATUS_ARCHIVED

ROSTER_HEADER = ("student_no", "name")
ROSTER_TEMPLATE_FILENAME = "roster_template.csv"
MAX_ROSTER_BYTES = 2 * 1024 * 1024
FIELD_MAX_LENGTH = 128
STUDENT_NO_RE = re.compile(r"^[A-Za-z0-9._-]+$")
STUDENT_NO_REQUIREMENTS = "1–128 位字母、数字、点（.）、下划线（_）或连字符（-）"


def roster_template_csv() -> bytes:
    """Header-only CSV template, UTF-8 with BOM and CRLF for Excel."""
    return ("\ufeff" + ",".join(ROSTER_HEADER) + "\r\n").encode("utf-8")


def roster_template_response() -> Response:
    return Response(
        content=roster_template_csv(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{ROSTER_TEMPLATE_FILENAME}"',
            "Cache-Control": "no-store",
        },
    )


def decode_roster_bytes(raw: bytes) -> str:
    if len(raw) > MAX_ROSTER_BYTES:
        raise HTTPException(status_code=400, detail="roster too large")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise HTTPException(status_code=400, detail="unsupported_encoding")


def validate_student_no(value: str | None) -> tuple[str | None, str | None]:
    cleaned = (value or "").strip()
    if not cleaned:
        return None, "missing_student_no"
    if len(cleaned) > FIELD_MAX_LENGTH:
        return None, "field_too_long"
    if not STUDENT_NO_RE.fullmatch(cleaned):
        return None, "invalid_student_no"
    return cleaned, None


def validate_name(value: str | None) -> tuple[str | None, str | None]:
    cleaned = (value or "").strip()
    if not cleaned:
        return None, "missing_name"
    if len(cleaned) > FIELD_MAX_LENGTH:
        return None, "field_too_long"
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        return None, "invalid_name"
    return cleaned, None


def lock_course_for_roster(db: Session, course_id: uuid.UUID) -> Course:
    """Lock the course row and reject roster writes on archived courses."""
    course = db.query(Course).filter(Course.id == course_id).with_for_update().first()
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    if course.status == COURSE_STATUS_ARCHIVED:
        raise HTTPException(status_code=409, detail="course is archived")
    return course


def _student_role(db: Session) -> Role:
    student_role = db.query(Role).filter(Role.code == "student").first()
    if not student_role:
        raise HTTPException(status_code=500, detail="student role missing")
    return student_role


def _read_roster_reader(raw: bytes) -> csv.DictReader:
    text_data = decode_roster_bytes(raw)
    try:
        reader = csv.DictReader(io.StringIO(text_data), strict=True)
        fieldnames = reader.fieldnames
    except csv.Error as exc:
        raise HTTPException(status_code=400, detail="invalid CSV") from exc
    required = set(ROSTER_HEADER)
    if not fieldnames:
        raise HTTPException(status_code=400, detail="CSV must contain student_no and name columns")
    # Normalize the header once, then let DictReader use the cleaned names.
    reader.fieldnames = [(name or "").strip() for name in fieldnames]
    if not required.issubset(set(reader.fieldnames)):
        raise HTTPException(status_code=400, detail="CSV must contain student_no and name columns")
    return reader


def import_roster_bytes(
    db: Session,
    *,
    actor: User,
    course: Course | None,
    raw: bytes,
    mode: str,
    audit_scope: str = "course",
) -> dict:
    """Import a roster CSV into a course and/or create platform student accounts.

    ``course`` is optional: when absent, only pure student accounts are created
    or updated (platform user import).  Business conflicts are skipped before
    writing that row; unexpected failures roll back the whole batch.
    """
    course_id = course.id if course is not None else None
    row_action = "roster.student.import" if audit_scope == "course" else "users.roster.student.import"
    summary_action = "roster.import" if audit_scope == "course" else "users.roster.import"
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
        reader = _read_roster_reader(raw)
        student_role = _student_role(db)
        for row in reader:
            row_number = reader.line_num
            values = [(value or "").strip() for value in row.values() if isinstance(value, str)]
            if not any(values):
                continue
            total += 1
            raw_student_no = (row.get("student_no") or "").strip()
            raw_name = (row.get("name") or "").strip()
            student_no, reason = validate_student_no(raw_student_no)
            if reason is not None:
                conflict(row_number, raw_student_no, reason)
                continue
            name, reason = validate_name(raw_name)
            if reason is not None:
                conflict(row_number, student_no, reason)
                continue
            assert student_no is not None and name is not None
            if student_no in seen_student_numbers:
                conflict(row_number, student_no, "duplicate_student_no_in_file")
                continue
            seen_student_numbers.add(student_no)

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
                if course is not None:
                    db.add(Enrollment(course_id=course.id, user_id=account.id, role=COURSE_ROLE_STUDENT))
                    enrolled += 1
                db.flush()
                created.append({"username": student_no, "initialPassword": initial})
                processed += 1
                audit(
                    db,
                    actor.id,
                    row_action,
                    "user",
                    str(account.id),
                    course_id,
                    after={
                        "username": student_no,
                        "created": True,
                        "enrolled": course is not None,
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
            enrollment = None
            was_enrolled = False
            if course is not None:
                enrollment = (
                    db.query(Enrollment)
                    .filter(Enrollment.course_id == course.id, Enrollment.user_id == account.id)
                    .first()
                )
                if enrollment is not None and enrollment.role != COURSE_ROLE_STUDENT:
                    conflict(row_number, student_no, "existing_non_student_enrollment")
                    continue
                was_enrolled = enrollment is not None
                if not was_enrolled:
                    db.add(Enrollment(course_id=course.id, user_id=account.id, role=COURSE_ROLE_STUDENT))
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
                actor.id,
                row_action,
                "user",
                str(account.id),
                course_id,
                after={
                    "username": student_no,
                    "created": False,
                    "enrolled": course is not None and not was_enrolled,
                    "profileUpdated": profile_updated,
                    "role": "student",
                },
            )
        audit(
            db,
            actor.id,
            summary_action,
            "course" if course is not None else "user",
            str(course_id) if course_id is not None else f"users:{actor.id}",
            course_id,
            after={
                "scope": audit_scope,
                "courseId": str(course_id) if course_id is not None else None,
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
    except HTTPException:
        db.rollback()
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


def add_single_roster_student(
    db: Session,
    *,
    actor: User,
    course: Course,
    raw_student_no: str | None,
    raw_name: str | None,
) -> dict:
    """Manually add one student to a course using the safe roster semantics."""
    student_no, reason = validate_student_no(raw_student_no)
    if reason is not None:
        raise HTTPException(status_code=400, detail=reason)
    name, reason = validate_name(raw_name)
    if reason is not None:
        raise HTTPException(status_code=400, detail=reason)
    assert student_no is not None and name is not None
    try:
        student_role = _student_role(db)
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
            db.add(Enrollment(course_id=course.id, user_id=account.id, role=COURSE_ROLE_STUDENT))
            db.flush()
            audit(
                db,
                actor.id,
                "roster.student.add",
                "user",
                str(account.id),
                course.id,
                after={"username": student_no, "created": True, "enrolled": True, "role": "student"},
            )
            db.commit()
            return {
                "userId": str(account.id),
                "username": account.username,
                "displayName": account.display_name,
                "created": True,
                "enrolled": True,
                "alreadyEnrolled": False,
                "courseRole": COURSE_ROLE_STUDENT,
                "initialPassword": initial,
            }

        system_roles = sorted(user_roles(db, account.id))
        if set(system_roles) != {"student"}:
            raise HTTPException(status_code=409, detail="existing_non_student_account")
        if not account.is_active:
            raise HTTPException(status_code=409, detail="account_inactive")
        enrollment = (
            db.query(Enrollment)
            .filter(Enrollment.course_id == course.id, Enrollment.user_id == account.id)
            .first()
        )
        if enrollment is not None and enrollment.role != COURSE_ROLE_STUDENT:
            raise HTTPException(status_code=409, detail="existing_non_student_enrollment")
        if enrollment is not None:
            db.commit()
            return {
                "userId": str(account.id),
                "username": account.username,
                "displayName": account.display_name,
                "created": False,
                "enrolled": False,
                "alreadyEnrolled": True,
                "courseRole": COURSE_ROLE_STUDENT,
            }
        db.add(Enrollment(course_id=course.id, user_id=account.id, role=COURSE_ROLE_STUDENT))
        db.flush()
        audit(
            db,
            actor.id,
            "roster.student.add",
            "user",
            str(account.id),
            course.id,
            after={"username": student_no, "created": False, "enrolled": True, "role": "student"},
        )
        db.commit()
        return {
            "userId": str(account.id),
            "username": account.username,
            "displayName": account.display_name,
            "created": False,
            "enrolled": True,
            "alreadyEnrolled": False,
            "courseRole": COURSE_ROLE_STUDENT,
        }
    except HTTPException:
        db.rollback()
        raise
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
