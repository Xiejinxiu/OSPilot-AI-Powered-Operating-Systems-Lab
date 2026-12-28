import os
import secrets
from pathlib import Path

from .bootstrap_credentials import write_initial_credentials
from .config import get_settings
from .db import SessionLocal
from .models import Course, Enrollment, Role, User, UserRole
from .security import hash_password

settings = get_settings()


def ensure_role(db, code: str, name: str) -> Role:
    role = db.query(Role).filter(Role.code == code).first()
    if role is None:
        role = Role(code=code, name=name)
        db.add(role)
        db.flush()
    return role


def ensure_user(db, username: str, display_name: str, password: str, must_change: bool = True):
    user = db.query(User).filter(User.username == username).first()
    created = False
    if user is None:
        user = User(
            username=username,
            display_name=display_name,
            password_hash=hash_password(password),
            must_change_password=must_change,
        )
        db.add(user)
        db.flush()
        created = True
    return user, created


def ensure_role_for_user(db, user: User, role: Role) -> None:
    if not db.query(UserRole).filter(UserRole.user_id == user.id, UserRole.role_id == role.id).first():
        db.add(UserRole(user_id=user.id, role_id=role.id))
        # Autoflush is disabled; persist the relation before another bootstrap
        # helper checks for the same (user, role) pair in this transaction.
        db.flush()


def ensure_enrollment(db, course: Course, user: User, role: str) -> None:
    if not db.query(Enrollment).filter(Enrollment.course_id == course.id, Enrollment.user_id == user.id).first():
        db.add(Enrollment(course_id=course.id, user_id=user.id, role=role))
        db.flush()


def main() -> None:
    db = SessionLocal()
    try:
        admin_username = os.environ.get("BOOTSTRAP_ADMIN_USERNAME", "admin")
        admin_password = os.environ.get("BOOTSTRAP_ADMIN_PASSWORD") or secrets.token_urlsafe(12)
        teacher_username = os.environ.get("BOOTSTRAP_TEACHER_USERNAME", "teacher")
        teacher_password = os.environ.get("BOOTSTRAP_TEACHER_PASSWORD") or secrets.token_urlsafe(12)
        student_password = os.environ.get("BOOTSTRAP_STUDENT_PASSWORD") or secrets.token_urlsafe(10)
        course_code = os.environ.get("BOOTSTRAP_COURSE_CODE", "OS101")
        course_title = os.environ.get("BOOTSTRAP_COURSE_TITLE", "操作系统实验")
        student_count = int(os.environ.get("BOOTSTRAP_STUDENT_COUNT", "5"))

        roles = {
            "student": ensure_role(db, "student", "学生"),
            "teacher": ensure_role(db, "teacher", "教师"),
            "admin": ensure_role(db, "admin", "管理员"),
        }
        admin, admin_created = ensure_user(db, admin_username, "管理员", admin_password)
        ensure_role_for_user(db, admin, roles["admin"])
        teacher, teacher_created = ensure_user(db, teacher_username, "教师", teacher_password)
        ensure_role_for_user(db, teacher, roles["teacher"])

        course = db.query(Course).filter(Course.code == course_code).first()
        if course is None:
            course = Course(code=course_code, title=course_title, status="draft")
            db.add(course)
            db.flush()
        ensure_enrollment(db, course, teacher, "teacher")

        credentials = []
        if admin_created:
            credentials.append({"username": admin_username, "password": admin_password, "role": "admin"})
        if teacher_created:
            credentials.append({"username": teacher_username, "password": teacher_password, "role": "teacher"})
        for index in range(1, student_count + 1):
            username = f"student{index}"
            user, created = ensure_user(db, username, f"学生 {index}", student_password)
            ensure_role_for_user(db, user, roles["student"])
            ensure_enrollment(db, course, user, "student")
            if created:
                credentials.append({"username": username, "password": student_password, "role": "student"})

        db.commit()
        credentials_file = None
        if credentials:
            # Never put plaintext credentials in container logs. Write them
            # once to a root-only file instead; the operator can retrieve and
            # distribute them, then remove the file.
            path = Path(
                os.environ.get("BOOTSTRAP_CREDENTIALS_FILE")
                or (Path(settings.data_root) / "bootstrap-credentials.json")
            )
            write_initial_credentials(path, credentials)
            credentials_file = str(path)
        print(
            {
                "status": "ok",
                "course": course_code,
                "newCredentialCount": len(credentials),
                "credentialsFile": credentials_file,
            }
        )
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
