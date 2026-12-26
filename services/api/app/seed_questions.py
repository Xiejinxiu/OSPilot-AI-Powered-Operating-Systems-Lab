"""Seed every question package under QUESTION_ROOT into the question bank.

The bootstrap owns accounts/course/assignment; this command makes the formal
question packages reproducible on a fresh deployment. Existing identical
versions are treated as idempotent by the import service.

Seeding never publishes a version.  Publishing requires ``validate`` plus a
full-score ``golden-run`` for the exact content, which is an explicit operator
action in the console.
"""
import io
import os
import zipfile
from pathlib import Path

from fastapi import HTTPException

from .config import get_settings
from .db import SessionLocal
from .deploy_rules import seed_should_publish
from .models import Role, User, UserRole
from .question_import import import_question_batch

settings = get_settings()


def main() -> None:
    db = SessionLocal()
    try:
        actor = (
            db.query(User)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .filter(Role.code == "admin")
            .first()
        )
        if actor is None:
            raise SystemExit("no admin user found; run app.bootstrap first")
        packages = sorted(
            package
            for package in Path(settings.question_root).iterdir()
            if package.is_dir() and (package / "question.yaml").is_file()
        )
        if not packages:
            print({"seeded": 0, "results": []})
            return
        results = []
        for package in packages:
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                for file in sorted(package.rglob("*")):
                    if not file.is_file():
                        continue
                    relative = file.relative_to(package)
                    if "__pycache__" in relative.parts or file.suffix == ".pyc":
                        continue
                    archive.write(file, Path(package.name) / relative)
            try:
                imported = import_question_batch(
                    db, actor.id, buffer.getvalue(), publish=seed_should_publish()
                )
                results.extend(imported)
            except HTTPException as exc:
                results.append({"package": package.name, "error": str(exc.detail)})
        print({"seeded": len(results), "results": results})
    finally:
        db.close()


if __name__ == "__main__":
    main()
