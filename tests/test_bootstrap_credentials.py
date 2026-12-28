import ast
import json
import os
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))


@compiles(PGUUID, "sqlite")
def _compile_uuid(element, compiler, **kw):
    return "CHAR(36)"


from app import bootstrap as bootstrap_module  # noqa: E402
from app import models  # noqa: E402
from app.bootstrap_credentials import write_initial_credentials  # noqa: E402
from app.db import Base  # noqa: E402
from app.security import verify_password  # noqa: E402


def test_initial_credentials_are_written_to_json_file(tmp_path):
    target = tmp_path / "secret" / "credentials.json"
    credentials = [{"username": "teacher", "password": "temporary-password", "role": "teacher"}]
    write_initial_credentials(target, credentials)
    assert json.loads(target.read_text(encoding="utf-8")) == {"credentials": credentials}


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes are not meaningful on Windows")
def test_initial_credentials_file_is_root_only(tmp_path):
    target = tmp_path / "credentials.json"
    write_initial_credentials(target, [{"username": "admin", "password": "x", "role": "admin"}])
    assert (target.stat().st_mode & 0o777) == 0o600


def test_bootstrap_main_creates_accounts_once_and_keeps_credentials_private(
    tmp_path, monkeypatch, capsys
):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            models.Role.__table__,
            models.User.__table__,
            models.UserRole.__table__,
            models.Course.__table__,
            models.Enrollment.__table__,
        ],
    )
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    monkeypatch.setattr(bootstrap_module, "SessionLocal", session_factory)

    credentials_file = tmp_path / "credentials" / "bootstrap.json"
    passwords = {
        "admin": "AdminPass123!",
        "teacher": "TeacherPass123!",
        "student": "StudentPass123!",
    }
    monkeypatch.setenv("BOOTSTRAP_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", passwords["admin"])
    monkeypatch.setenv("BOOTSTRAP_TEACHER_USERNAME", "teacher")
    monkeypatch.setenv("BOOTSTRAP_TEACHER_PASSWORD", passwords["teacher"])
    monkeypatch.setenv("BOOTSTRAP_STUDENT_PASSWORD", passwords["student"])
    monkeypatch.setenv("BOOTSTRAP_COURSE_CODE", "OS101")
    monkeypatch.setenv("BOOTSTRAP_COURSE_TITLE", "Operating Systems")
    monkeypatch.setenv("BOOTSTRAP_STUDENT_COUNT", "2")
    monkeypatch.setenv("BOOTSTRAP_CREDENTIALS_FILE", str(credentials_file))

    try:
        bootstrap_module.main()
        first_stdout = capsys.readouterr().out
        written = json.loads(credentials_file.read_text(encoding="utf-8"))
        assert [row["username"] for row in written["credentials"]] == [
            "admin",
            "teacher",
            "student1",
            "student2",
        ]
        assert [row["role"] for row in written["credentials"]] == [
            "admin",
            "teacher",
            "student",
            "student",
        ]
        # Credentials are only written to the private file, never to logs.
        for value in passwords.values():
            assert value not in first_stdout
        stdout_summary = ast.literal_eval(first_stdout.strip())
        assert stdout_summary["newCredentialCount"] == 4
        assert stdout_summary["credentialsFile"] == str(credentials_file)

        with session_factory() as db:
            users = {user.username: user for user in db.query(models.User).all()}
            assert set(users) == {"admin", "teacher", "student1", "student2"}
            assert all(user.must_change_password for user in users.values())
            assert verify_password(passwords["admin"], users["admin"].password_hash)
            assert verify_password(passwords["teacher"], users["teacher"].password_hash)
            assert verify_password(passwords["student"], users["student1"].password_hash)
            assert verify_password(passwords["student"], users["student2"].password_hash)
            bootstrap_course = (
                db.query(models.Course).filter(models.Course.code == "OS101").one()
            )
            assert bootstrap_course.status == "draft"
            assert db.query(models.Enrollment).count() == 3
            hashes = {name: user.password_hash for name, user in users.items()}

        # Administrators may activate the course before a later deployment.
        with session_factory() as db:
            course = db.query(models.Course).filter(models.Course.code == "OS101").one()
            course.status = "active"
            db.commit()

        # A repeated bootstrap must not recreate accounts, reset passwords,
        # duplicate enrollments, reset the course to draft, or invalidate the
        # credential handout.
        bootstrap_module.main()
        second_stdout = capsys.readouterr().out
        for value in passwords.values():
            assert value not in second_stdout
        assert json.loads(credentials_file.read_text(encoding="utf-8")) == written
        with session_factory() as db:
            users = {user.username: user for user in db.query(models.User).all()}
            assert set(users) == {"admin", "teacher", "student1", "student2"}
            assert {name: user.password_hash for name, user in users.items()} == hashes
            assert db.query(models.Course).count() == 1
            assert (
                db.query(models.Course).filter(models.Course.code == "OS101").one().status
                == "active"
            )
            assert db.query(models.Enrollment).count() == 3
    finally:
        engine.dispose()
