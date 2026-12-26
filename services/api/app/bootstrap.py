import hashlib
import os
import secrets
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from .bootstrap_credentials import write_initial_credentials
from .config import get_settings
from .db import SessionLocal
from .deploy_rules import bootstrap_should_create_demo_data
from .env_profiles import latest_active_profile, profile_snapshot
from .question_import import _package_hash
from .models import (
    Assignment,
    AssignmentQuestion,
    AssignmentQuestionVersion,
    Course,
    Enrollment,
    Question,
    QuestionCase,
    QuestionCategory,
    QuestionVersion,
    Role,
    User,
    UserRole,
)
from .security import hash_password

settings = get_settings()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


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


def ensure_enrollment(db, course: Course, user: User, role: str) -> None:
    if not db.query(Enrollment).filter(Enrollment.course_id == course.id, Enrollment.user_id == user.id).first():
        db.add(Enrollment(course_id=course.id, user_id=user.id, role=role))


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
        assignment_title = os.environ.get("BOOTSTRAP_ASSIGNMENT_TITLE", "实验1：CPU 调度")
        student_count = int(os.environ.get("BOOTSTRAP_STUDENT_COUNT", "5"))

        course = db.query(Course).filter(Course.code == course_code).first()
        existing_assignment = (
            db.query(Assignment).filter(
                Assignment.course_id == course.id, Assignment.title == assignment_title
            ).first()
            if course is not None
            else None
        )
        # bootstrap runs on every deployment.  Once the demo assignment exists
        # the platform holds teaching data, and a deployment must not rewrite
        # accounts, questions, assignments or schedules.  Without this guard a
        # routine deploy re-opened a closed assignment and republished the seed
        # question.
        if not bootstrap_should_create_demo_data(existing_assignment is not None):
            print({"status": "skipped", "reason": "platform already initialized"})
            return

        roles = {
            "student": ensure_role(db, "student", "学生"),
            "teacher": ensure_role(db, "teacher", "教师"),
            "admin": ensure_role(db, "admin", "管理员"),
        }
        admin, admin_created = ensure_user(db, admin_username, "管理员", admin_password)
        ensure_role_for_user(db, admin, roles["admin"])
        teacher, teacher_created = ensure_user(db, teacher_username, "教师", teacher_password)
        ensure_role_for_user(db, teacher, roles["teacher"])

        if course is None:
            course = Course(code=course_code, title=course_title)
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

        category_code = "cpu_scheduling"
        category = db.query(QuestionCategory).filter(QuestionCategory.code == category_code).first()
        if category is None:
            category = QuestionCategory(code=category_code, name="CPU 调度")
            db.add(category)
            db.flush()

        package_src = Path(settings.question_root) / "os-sched"
        yaml_path = package_src / "question.yaml"
        raw_yaml = yaml_path.read_bytes()
        manifest = yaml.safe_load(raw_yaml)
        question = db.query(Question).filter(Question.slug == manifest["id"]).first()
        if question is None:
            question = Question(
                slug=manifest["id"],
                title=manifest["title"],
                category_id=category.id,
                status="published",
            )
            db.add(question)
            db.flush()
        else:
            question.title = manifest["title"]
            question.category_id = category.id
            question.status = "published"

        qv = (
            db.query(QuestionVersion)
            .filter(QuestionVersion.question_id == question.id, QuestionVersion.version == int(manifest["version"]))
            .first()
        )
        if qv is None:
            env_code = manifest.get("env_profile", "cpp-toolchain")
            env_profile = latest_active_profile(db, env_code)
            qv = QuestionVersion(
                question_id=question.id,
                version=int(manifest["version"]),
                title=manifest.get("title"),
                content_hash=_package_hash(package_src),
                max_score=int(manifest["max_score"]),
                rubric={
                    "partial_credit": bool(manifest.get("partial_credit", True)),
                    "env_profile": env_code,
                },
                rubric_version=manifest.get("rubric_version", "r1"),
                env_profile=env_code,
                env_profile_snapshot=profile_snapshot(env_profile) if env_profile is not None else None,
                gdb_required=bool(manifest.get("gdb_required", False)),
                status="published",
                package_path="",
                published_at=utcnow(),
            )
            db.add(qv)
            db.flush()
            for ordinal, item in enumerate(manifest.get("samples", [])):
                db.add(
                    QuestionCase(
                        question_version_id=qv.id,
                        test_id=item["id"],
                        kind="sample",
                        points=0,
                        layer=str(item.get("layer", "L0")),
                        validator=str(item.get("validator", "stdout")),
                        config=item.get("config", {}),
                        input_key=item.get("input"),
                        expected_key=item.get("expected"),
                        ordinal=ordinal,
                        timeout_ms=int(item.get("timeout_ms", 5000)),
                        dependencies=item.get("dependencies", []),
                    )
                )
            for ordinal, item in enumerate(manifest.get("validations", [])):
                db.add(
                    QuestionCase(
                        question_version_id=qv.id,
                        test_id=item["id"],
                        kind="validation",
                        points=int(item["points"]),
                        layer=str(item.get("layer", "L0")),
                        validator=str(item.get("validator", "stdout")),
                        config=item.get("config", {}),
                        input_key=item.get("input"),
                        expected_key=item.get("expected"),
                        ordinal=ordinal,
                        timeout_ms=int(item.get("timeout_ms", 5000)),
                        dependencies=item.get("dependencies", []),
                    )
                )

        lab_dst = Path(settings.labs_root) / str(qv.id)
        lab_dst.parent.mkdir(parents=True, exist_ok=True)
        if package_src.exists():
            shutil.copytree(package_src, lab_dst, dirs_exist_ok=True)
        qv.package_path = str(lab_dst)

        assignment = db.query(Assignment).filter(
            Assignment.course_id == course.id, Assignment.title == assignment_title
        ).first()
        if assignment is None:
            assignment = Assignment(
                course_id=course.id,
                title=assignment_title,
                status="published",
                opens_at=utcnow() - timedelta(hours=1),
                due_at=utcnow() + timedelta(days=30),
                created_by=teacher.id,
            )
            db.add(assignment)
            db.flush()

        aq = db.query(AssignmentQuestion).filter(
            AssignmentQuestion.assignment_id == assignment.id, AssignmentQuestion.ordinal == 0
        ).first()
        if aq is None:
            aq = AssignmentQuestion(assignment_id=assignment.id, ordinal=0, status="active")
            db.add(aq)
            db.flush()
        aqv = (
            db.query(AssignmentQuestionVersion)
            .filter(AssignmentQuestionVersion.assignment_question_id == aq.id, AssignmentQuestionVersion.version == 1)
            .first()
        )
        if aqv is None:
            aqv = AssignmentQuestionVersion(
                assignment_question_id=aq.id,
                version=1,
                question_version_id=qv.id,
                max_score=int(manifest["max_score"]),
                rubric_version="r1",
                status="published",
                created_by=teacher.id,
                published_at=utcnow(),
            )
            db.add(aqv)
            db.flush()
        # Only point the assignment question at version 1 when nothing is
        # selected yet.  Overwriting it would silently revert a teacher's
        # newer version choice (and the auto-regrade batch that depends on it)
        # on every deployment.
        if aq.current_version_id is None:
            aq.current_version_id = aqv.id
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
                "assignment": assignment_title,
                "question": manifest["id"],
                "questionVersionId": str(qv.id),
                "assignmentQuestionId": str(aq.id),
                "assignmentQuestionVersionId": str(aqv.id),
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
