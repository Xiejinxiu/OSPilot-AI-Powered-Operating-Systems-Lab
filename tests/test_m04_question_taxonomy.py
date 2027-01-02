"""M04 acceptance: question categories, tags, multi-tag links and filtering.

Functional tests exercise the real FastAPI routes and a real SQLAlchemy session
against an isolated in-memory SQLite database.  Concurrency decisions are NOT
made here; they live in ``tests/postgres/test_m04_taxonomy_concurrency.py`` and
require a real PostgreSQL 16 server.
"""
from __future__ import annotations

import io
import os
import sys
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-" + "x" * 48)
os.environ.setdefault("AGENT_TOKEN", "test-agent-token-" + "y" * 48)


@compiles(JSONB, "sqlite")
def _compile_jsonb(element, compiler, **kw):
    return "JSON"


@compiles(PGUUID, "sqlite")
def _compile_uuid(element, compiler, **kw):
    return "CHAR(36)"


from app import models  # noqa: E402
import app.question_import as question_import  # noqa: E402
from app.db import Base  # noqa: E402
from app.main import app  # noqa: E402
from app.security import get_db, hash_password  # noqa: E402

ORIGIN = "http://testserver"
PASSWORD = "password123"

TABLES = [
    models.Role.__table__,
    models.User.__table__,
    models.UserRole.__table__,
    models.RefreshToken.__table__,
    models.AuthSession.__table__,
    models.QuestionCategory.__table__,
    models.QuestionTag.__table__,
    models.QuestionTagLink.__table__,
    models.Question.__table__,
    models.QuestionVersion.__table__,
    models.QuestionCase.__table__,
    models.AuditLog.__table__,
    models.EnvironmentProfile.__table__,
    models.IdempotencyRecord.__table__,
]


@pytest.fixture()
def m04_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine, tables=TABLES)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    env = SimpleNamespace(engine=engine, Session=session_factory, client=client)
    try:
        ensure_roles(env, ["student", "teacher", "admin"])
        make_user(env, "m04-admin", roles=("admin",))
        env.admin_headers = auth_headers(login(env, "m04-admin"))
        yield env
    finally:
        app.dependency_overrides.pop(get_db, None)
        client.close()
        engine.dispose()


def ensure_roles(env, codes):
    with env.Session() as db:
        for code in codes:
            if db.query(models.Role).filter(models.Role.code == code).first() is None:
                db.add(models.Role(code=code, name=code))
        db.commit()


def make_user(env, username, roles=("student",), *, password=PASSWORD):
    with env.Session() as db:
        role_rows = []
        for code in roles:
            role = db.query(models.Role).filter(models.Role.code == code).first()
            if role is None:
                role = models.Role(code=code, name=code)
                db.add(role)
                db.flush()
            role_rows.append(role)
        user = models.User(
            username=username,
            display_name=username,
            password_hash=hash_password(password),
            must_change_password=False,
            is_active=True,
        )
        db.add(user)
        db.flush()
        for role in role_rows:
            db.add(models.UserRole(user_id=user.id, role_id=role.id))
        db.commit()
        return user.id


def login(env, username, password=PASSWORD):
    response = env.client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
        headers={"Origin": ORIGIN},
    )
    assert response.status_code == 200, response.text
    return response.json()["accessToken"]


def auth_headers(token):
    return {
        "Origin": ORIGIN,
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def admin_headers(env, role="teacher", username=None):
    name = username or f"m04-{role}"
    user_id = make_user(env, name, roles=(role,))
    token = login(env, name)
    return user_id, auth_headers(token)


def create_category(env, code, name, *, parent_id=None, sort_order=0):
    response = env.client.post(
        "/api/v1/admin/question-categories",
        headers=env.admin_headers,
        json={
            "code": code,
            "name": name,
            "parentId": parent_id,
            "sortOrder": sort_order,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def create_tag(env, code, name):
    response = env.client.post(
        "/api/v1/admin/question-tags",
        headers=env.admin_headers,
        json={"code": code, "name": name},
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_question(env, category_id, slug, tag_codes=()):
    with env.Session() as db:
        question = models.Question(
            slug=slug,
            title=f"Title {slug}",
            category_id=uuid.UUID(category_id),
            status="draft",
        )
        db.add(question)
        db.flush()
        for code in tag_codes:
            tag = db.query(models.QuestionTag).filter(models.QuestionTag.code == code).one()
            db.add(models.QuestionTagLink(question_id=question.id, tag_id=tag.id))
        db.commit()
        return question.id


def question_tag_codes(env, question_id):
    with env.Session() as db:
        return {
            row[0]
            for row in db.query(models.QuestionTag.code)
            .join(models.QuestionTagLink, models.QuestionTagLink.tag_id == models.QuestionTag.id)
            .filter(models.QuestionTagLink.question_id == question_id)
            .all()
        }


def category_state(env, code):
    with env.Session() as db:
        row = db.query(models.QuestionCategory).filter(models.QuestionCategory.code == code).one()
        return SimpleNamespace(id=row.id, name=row.name, parent_id=row.parent_id, sort_order=row.sort_order)


def tag_state(env, code):
    with env.Session() as db:
        row = db.query(models.QuestionTag).filter(models.QuestionTag.code == code).one()
        return SimpleNamespace(id=row.id, name=row.name)


def question_state(env, slug):
    with env.Session() as db:
        row = db.query(models.Question).filter(models.Question.slug == slug).one()
        return SimpleNamespace(id=row.id, category_id=row.category_id, title=row.title)


def question_slugs(env, params=None, *, headers=None):
    response = env.client.get(
        "/api/v1/questions",
        params=params or [],
        headers=headers or env.admin_headers,
    )
    assert response.status_code == 200, response.text
    return {row["slug"] for row in response.json()}


def category_counts(env):
    response = env.client.get("/api/v1/question-categories", headers=env.admin_headers)
    assert response.status_code == 200, response.text
    return {row["code"]: row["questionCount"] for row in response.json()}


def ensure_env_profile(env):
    with env.Session() as db:
        existing = (
            db.query(models.EnvironmentProfile)
            .filter(
                models.EnvironmentProfile.code == "cpp-toolchain",
                models.EnvironmentProfile.version == 1,
            )
            .first()
        )
        if existing is None:
            db.add(
                models.EnvironmentProfile(
                    code="cpp-toolchain",
                    version=1,
                    name="M04 test profile",
                    description="test",
                    terminal_image="test/terminal:1",
                    ide_image="test/ide:1",
                    toolchain_image="test/toolchain:1",
                    status="active",
                )
            )
            db.commit()


def question_package(slug, *, version=1, tags=("sched",), title=None, source="int main(void){return 0;}\n"):
    manifest = {
        "schema_version": "1.0",
        "id": slug,
        "version": version,
        "title": title or f"Title {slug}",
        "family": "os-algo",
        "category": "general",
        "category_name": "通用",
        "env_profile": "cpp-toolchain",
        "build": {
            "cmd": ["gcc", "main.c", "-o", "main"],
            "binary": "main",
            "timeout_s": 5,
            "student_may_change_makefile": False,
        },
        "artifact": {"include": ["main.c"], "max_mb": 1},
        "max_score": 100,
        "samples": [
            {
                "id": "s1",
                "validator": "stdout",
                "points": 0,
                "input": "sample.in",
                "expected": "sample.out",
            }
        ],
        "validations": [
            {
                "id": "v1",
                "validator": "stdout",
                "points": 100,
                "input": "val.in",
                "expected": "val.out",
            }
        ],
        "tags": list(tags),
    }
    files = {
        "question.yaml": yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False),
        "public/main.c": source,
        "public/sample.in": "1\n",
        "public/sample.out": "1\n",
        "private/val.in": "2\n",
        "private/val.out": "2\n",
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def import_package(env, content, *, replace_draft=False):
    multipart_headers = {
        key: value for key, value in env.admin_headers.items() if key.lower() != "content-type"
    }
    response = env.client.post(
        "/api/v1/questions/import",
        headers=multipart_headers,
        files={"file": ("question.zip", content, "application/zip")},
        data={"replaceDraft": "true" if replace_draft else "false"},
    )
    assert response.status_code == 200, response.text
    return response.json()["imported"]


# ---------------------------------------------------------------------------
# A. Category management
# ---------------------------------------------------------------------------


def test_category_crud_trim_and_tree_invariants(m04_env):
    env = m04_env
    a = create_category(env, "a", "  单元 A  ", sort_order=10)
    assert a["name"] == "单元 A"
    b = create_category(env, "b", "单元 B", parent_id=a["id"], sort_order=20)
    c = create_category(env, "c", "单元 C", parent_id=b["id"], sort_order=10)
    d = create_category(env, "d", "单元 D", sort_order=5)

    blank = env.client.post(
        "/api/v1/admin/question-categories",
        headers=env.admin_headers,
        json={"code": "blank-cat", "name": "   "},
    )
    assert blank.status_code == 400, blank.text
    with env.Session() as db:
        assert db.query(models.QuestionCategory).filter(models.QuestionCategory.code == "blank-cat").first() is None

    updated = env.client.patch(
        f"/api/v1/admin/question-categories/{b['id']}",
        headers=env.admin_headers,
        json={"name": "  单元 B2  ", "sortOrder": 3},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "单元 B2"
    state = category_state(env, "b")
    assert state.name == "单元 B2"
    assert state.sort_order == 3
    assert state.parent_id == uuid.UUID(b["parentId"])

    listed = env.client.get("/api/v1/question-categories", headers=env.admin_headers)
    assert listed.status_code == 200
    assert [row["code"] for row in listed.json()] == ["b", "d", "a", "c"]

    cycle = env.client.patch(
        f"/api/v1/admin/question-categories/{a['id']}",
        headers=env.admin_headers,
        json={"parentId": c["id"]},
    )
    assert cycle.status_code == 400, cycle.text
    assert category_state(env, "a").parent_id is None

    self_parent = env.client.patch(
        f"/api/v1/admin/question-categories/{a['id']}",
        headers=env.admin_headers,
        json={"parentId": a["id"]},
    )
    assert self_parent.status_code == 400, self_parent.text

    blank_update = env.client.patch(
        f"/api/v1/admin/question-categories/{d['id']}",
        headers=env.admin_headers,
        json={"name": "   "},
    )
    assert blank_update.status_code == 400, blank_update.text
    assert category_state(env, "d").name == "单元 D"


def test_category_delete_guards_keep_db(m04_env):
    env = m04_env
    parent = create_category(env, "parent", "父目录")
    create_category(env, "child", "子目录", parent_id=parent["id"])
    used = create_category(env, "used", "有题目录")
    add_question(env, used["id"], "q-used")

    with_child = env.client.delete(
        f"/api/v1/admin/question-categories/{parent['id']}", headers=env.admin_headers
    )
    assert with_child.status_code == 409, with_child.text
    with_question = env.client.delete(
        f"/api/v1/admin/question-categories/{used['id']}", headers=env.admin_headers
    )
    assert with_question.status_code == 409, with_question.text
    with env.Session() as db:
        assert db.query(models.QuestionCategory).filter(models.QuestionCategory.code == "parent").one()
        assert db.query(models.QuestionCategory).filter(models.QuestionCategory.code == "child").one()
        assert db.query(models.QuestionCategory).filter(models.QuestionCategory.code == "used").one()

    unused = create_category(env, "unused", "空目录")
    deleted = env.client.delete(
        f"/api/v1/admin/question-categories/{unused['id']}", headers=env.admin_headers
    )
    assert deleted.status_code == 200, deleted.text
    with env.Session() as db:
        assert db.query(models.QuestionCategory).filter(models.QuestionCategory.code == "unused").first() is None


def test_category_subtree_counts_match_filters_after_reparent(m04_env):
    env = m04_env
    a = create_category(env, "a", "A", sort_order=10)
    b = create_category(env, "b", "B", parent_id=a["id"], sort_order=10)
    c = create_category(env, "c", "C", parent_id=b["id"], sort_order=10)
    d = create_category(env, "d", "D", sort_order=20)
    add_question(env, a["id"], "q-a")
    add_question(env, b["id"], "q-b1")
    add_question(env, b["id"], "q-b2")
    for index in range(1, 4):
        add_question(env, c["id"], f"q-c{index}")
    add_question(env, d["id"], "q-d")

    counts = category_counts(env)
    assert counts == {"a": 6, "b": 5, "c": 3, "d": 1}
    assert question_slugs(env, {"category": "a"}) == {"q-a"}
    assert question_slugs(env, {"category": "a", "include_descendants": "true"}) == {
        "q-a",
        "q-b1",
        "q-b2",
        "q-c1",
        "q-c2",
        "q-c3",
    }
    for code, expected in counts.items():
        filtered = question_slugs(env, {"category": code, "include_descendants": "true"})
        assert len(filtered) == expected

    moved = env.client.patch(
        f"/api/v1/admin/question-categories/{c['id']}",
        headers=env.admin_headers,
        json={"parentId": d["id"]},
    )
    assert moved.status_code == 200, moved.text
    assert category_state(env, "c").parent_id == uuid.UUID(d["id"])
    assert category_counts(env) == {"a": 3, "b": 2, "c": 3, "d": 4}
    for code, expected in category_counts(env).items():
        filtered = question_slugs(env, {"category": code, "include_descendants": "true"})
        assert len(filtered) == expected


def test_category_counts_tolerate_preexisting_cycle(m04_env):
    env = m04_env
    a = create_category(env, "cycle-a", "Cycle A")
    b = create_category(env, "cycle-b", "Cycle B")
    add_question(env, a["id"], "q-cycle-a")
    add_question(env, b["id"], "q-cycle-b")
    with env.Session() as db:
        row_a = db.query(models.QuestionCategory).filter(models.QuestionCategory.code == "cycle-a").one()
        row_b = db.query(models.QuestionCategory).filter(models.QuestionCategory.code == "cycle-b").one()
        row_a.parent_id = row_b.id
        row_b.parent_id = row_a.id
        db.commit()

    counts = category_counts(env)
    assert counts == {"cycle-a": 2, "cycle-b": 2}


# ---------------------------------------------------------------------------
# B. Tag management
# ---------------------------------------------------------------------------


def test_tag_crud_trim_and_blank_rejected(m04_env):
    env = m04_env
    tag = create_tag(env, "sched", "  调度  ")
    assert tag["name"] == "调度"
    assert tag_state(env, "sched").name == "调度"

    blank_create = env.client.post(
        "/api/v1/admin/question-tags",
        headers=env.admin_headers,
        json={"code": "blank-tag", "name": "   "},
    )
    assert blank_create.status_code == 400, blank_create.text
    with env.Session() as db:
        assert db.query(models.QuestionTag).filter(models.QuestionTag.code == "blank-tag").first() is None

    memory = create_tag(env, "memory", "内存")
    question_id = add_question(env, create_category(env, "general", "通用")["id"], "q-tags", ("sched", "memory"))
    renamed = env.client.patch(
        f"/api/v1/admin/question-tags/{tag['id']}",
        headers=env.admin_headers,
        json={"name": "  进程调度  "},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "进程调度"
    assert tag_state(env, "sched").name == "进程调度"
    assert question_tag_codes(env, question_id) == {"sched", "memory"}

    blank_update = env.client.patch(
        f"/api/v1/admin/question-tags/{memory['id']}",
        headers=env.admin_headers,
        json={"name": "   "},
    )
    assert blank_update.status_code == 400, blank_update.text
    assert tag_state(env, "memory").name == "内存"

    duplicate_name = env.client.post(
        "/api/v1/admin/question-tags",
        headers=env.admin_headers,
        json={"code": "sched-2", "name": "进程调度"},
    )
    assert duplicate_name.status_code == 201, duplicate_name.text
    assert duplicate_name.json()["name"] == "进程调度"


def test_tag_delete_removes_links_and_preserves_other_tags(m04_env):
    env = m04_env
    t1 = create_tag(env, "t1", "标签一")
    t2 = create_tag(env, "t2", "标签二")
    t3 = create_tag(env, "t3", "标签三")
    category = create_category(env, "general", "通用")
    q1 = add_question(env, category["id"], "q-link-1", ("t1", "t2"))
    q2 = add_question(env, category["id"], "q-link-2", ("t2", "t3"))

    response = env.client.delete(f"/api/v1/admin/question-tags/{t2['id']}", headers=env.admin_headers)
    assert response.status_code == 200, response.text
    with env.Session() as db:
        assert db.query(models.QuestionTag).filter(models.QuestionTag.code == "t2").first() is None
        assert (
            db.query(models.QuestionTagLink)
            .filter(models.QuestionTagLink.tag_id == uuid.UUID(t2["id"]))
            .count()
            == 0
        )
        assert db.query(models.QuestionTag).filter(models.QuestionTag.code.in_(["t1", "t3"])).count() == 2
    assert question_tag_codes(env, q1) == {"t1"}
    assert question_tag_codes(env, q2) == {"t3"}


# ---------------------------------------------------------------------------
# C. Question multi-tag association
# ---------------------------------------------------------------------------


def test_question_tags_are_replaced_not_appended(m04_env):
    env = m04_env
    category = create_category(env, "general", "通用")
    for code, name in [("t1", "一"), ("t2", "二"), ("t3", "三")]:
        create_tag(env, code, name)
    question_id = add_question(env, category["id"], "q-replace", ("t1",))

    replaced = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=env.admin_headers,
        json={"tags": ["t2", "t2", "t3"]},
    )
    assert replaced.status_code == 200, replaced.text
    assert question_tag_codes(env, question_id) == {"t2", "t3"}

    missing = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=env.admin_headers,
        json={"tags": ["does-not-exist"]},
    )
    assert missing.status_code == 400, missing.text
    assert question_tag_codes(env, question_id) == {"t2", "t3"}

    cleared = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=env.admin_headers,
        json={"tags": []},
    )
    assert cleared.status_code == 200, cleared.text
    assert question_tag_codes(env, question_id) == set()


def test_null_category_rejected_without_partial_tag_changes(m04_env):
    env = m04_env
    category_a = create_category(env, "a", "目录 A")
    category_b = create_category(env, "b", "目录 B")
    create_tag(env, "t1", "标签一")
    create_tag(env, "t2", "标签二")
    question_id = add_question(env, category_a["id"], "q-null-category", ("t1",))

    rejected = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=env.admin_headers,
        json={"categoryId": None, "tags": ["t2"]},
    )
    assert rejected.status_code == 400, rejected.text
    state = question_state(env, "q-null-category")
    assert state.category_id == uuid.UUID(category_a["id"])
    assert question_tag_codes(env, question_id) == {"t1"}

    tags_only = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=env.admin_headers,
        json={"tags": ["t2"]},
    )
    assert tags_only.status_code == 200, tags_only.text
    assert question_state(env, "q-null-category").category_id == uuid.UUID(category_a["id"])
    assert question_tag_codes(env, question_id) == {"t2"}

    move = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=env.admin_headers,
        json={"categoryId": category_b["id"]},
    )
    assert move.status_code == 200, move.text
    assert question_state(env, "q-null-category").category_id == uuid.UUID(category_b["id"])
    assert question_tag_codes(env, question_id) == {"t2"}


def test_duplicate_tag_name_association_requires_code(m04_env):
    env = m04_env
    category = create_category(env, "general", "通用")
    t1 = create_tag(env, "same-1", "共享名称")
    create_tag(env, "same-2", "共享名称")
    question_id = add_question(env, category["id"], "q-ambiguous", ("same-1",))

    ambiguous = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=env.admin_headers,
        json={"tags": ["共享名称"]},
    )
    assert ambiguous.status_code == 400, ambiguous.text
    assert question_tag_codes(env, question_id) == {"same-1"}

    by_code = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=env.admin_headers,
        json={"tags": ["same-2"]},
    )
    assert by_code.status_code == 200, by_code.text
    assert question_tag_codes(env, question_id) == {"same-2"}

    mixed = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=env.admin_headers,
        json={"tags": ["共享名称", "same-1"]},
    )
    assert mixed.status_code == 400, mixed.text
    assert question_tag_codes(env, question_id) == {"same-2"}
    assert t1["name"] == "共享名称"


def test_unique_tag_name_association_still_works(m04_env):
    env = m04_env
    category = create_category(env, "general", "通用")
    create_tag(env, "unique-tag", "唯一名称")
    question_id = add_question(env, category["id"], "q-unique-tag")

    response = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=env.admin_headers,
        json={"tags": ["唯一名称"]},
    )
    assert response.status_code == 200, response.text
    assert question_tag_codes(env, question_id) == {"unique-tag"}


def test_metadata_tag_code_wins_over_other_tag_name(m04_env):
    env = m04_env
    category = create_category(env, "general", "通用")
    create_tag(env, "beta", "alpha")
    create_tag(env, "alpha", "Alpha Label")
    question_id = add_question(env, category["id"], "q-code-precedence", ("beta",))

    response = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=env.admin_headers,
        json={"tags": ["alpha"]},
    )
    assert response.status_code == 200, response.text
    assert question_tag_codes(env, question_id) == {"alpha"}


def test_bulk_metadata_uses_same_tag_resolution_as_single_update(m04_env):
    env = m04_env
    category = create_category(env, "general", "通用")
    create_tag(env, "beta", "alpha")
    create_tag(env, "alpha", "Alpha Label")
    create_tag(env, "dup-a", "共享名称")
    create_tag(env, "dup-b", "共享名称")
    question_id = add_question(env, category["id"], "q-bulk-tags", ("beta",))

    by_code = env.client.post(
        "/api/v1/teacher/questions/bulk-metadata",
        headers=env.admin_headers,
        json={"questionIds": [str(question_id)], "tags": ["alpha"], "tagMode": "add"},
    )
    assert by_code.status_code == 200, by_code.text
    assert question_tag_codes(env, question_id) == {"beta", "alpha"}

    ambiguous = env.client.post(
        "/api/v1/teacher/questions/bulk-metadata",
        headers=env.admin_headers,
        json={"questionIds": [str(question_id)], "tags": ["共享名称"], "tagMode": "add"},
    )
    assert ambiguous.status_code == 400, ambiguous.text
    assert question_tag_codes(env, question_id) == {"beta", "alpha"}

    ambiguous_remove = env.client.post(
        "/api/v1/teacher/questions/bulk-metadata",
        headers=env.admin_headers,
        json={"questionIds": [str(question_id)], "tags": ["共享名称"], "tagMode": "remove"},
    )
    assert ambiguous_remove.status_code == 400, ambiguous_remove.text
    assert question_tag_codes(env, question_id) == {"beta", "alpha"}


def test_bulk_metadata_rejects_null_category_without_partial_changes(m04_env):
    env = m04_env
    category = create_category(env, "general", "通用")
    create_tag(env, "t1", "标签一")
    create_tag(env, "t2", "标签二")
    question_id = add_question(env, category["id"], "q-bulk-null", ("t1",))

    rejected = env.client.post(
        "/api/v1/teacher/questions/bulk-metadata",
        headers=env.admin_headers,
        json={
            "questionIds": [str(question_id)],
            "categoryId": None,
            "tags": ["t2"],
            "tagMode": "replace",
        },
    )
    assert rejected.status_code == 400, rejected.text
    assert question_state(env, "q-bulk-null").category_id == uuid.UUID(category["id"])
    assert question_tag_codes(env, question_id) == {"t1"}


def test_bulk_metadata_add_replace_remove_across_questions(m04_env):
    env = m04_env
    category = create_category(env, "general", "通用")
    for code, name in [("t1", "一"), ("t2", "二"), ("t3", "三")]:
        create_tag(env, code, name)
    q1 = add_question(env, category["id"], "q-bulk-1", ("t1",))
    q2 = add_question(env, category["id"], "q-bulk-2", ("t2",))

    added = env.client.post(
        "/api/v1/teacher/questions/bulk-metadata",
        headers=env.admin_headers,
        json={"questionIds": [str(q1), str(q2)], "tags": ["t3", "t3"], "tagMode": "add"},
    )
    assert added.status_code == 200, added.text
    assert added.json()["updated"] == 2
    assert question_tag_codes(env, q1) == {"t1", "t3"}
    assert question_tag_codes(env, q2) == {"t2", "t3"}

    replaced = env.client.post(
        "/api/v1/teacher/questions/bulk-metadata",
        headers=env.admin_headers,
        json={"questionIds": [str(q1), str(q2)], "tags": ["t2"], "tagMode": "replace"},
    )
    assert replaced.status_code == 200, replaced.text
    assert question_tag_codes(env, q1) == {"t2"}
    assert question_tag_codes(env, q2) == {"t2"}

    removed = env.client.post(
        "/api/v1/teacher/questions/bulk-metadata",
        headers=env.admin_headers,
        json={"questionIds": [str(q1), str(q2)], "tags": ["t2"], "tagMode": "remove"},
    )
    assert removed.status_code == 200, removed.text
    assert question_tag_codes(env, q1) == set()
    assert question_tag_codes(env, q2) == set()


# ---------------------------------------------------------------------------
# D. Category and tag filters
# ---------------------------------------------------------------------------


def test_category_filter_exact_and_descendants(m04_env):
    env = m04_env
    a = create_category(env, "a", "A")
    b = create_category(env, "b", "B", parent_id=a["id"])
    add_question(env, a["id"], "q-a")
    add_question(env, b["id"], "q-b")
    assert question_slugs(env, {"category": "a"}) == {"q-a"}
    assert question_slugs(env, {"category": "a", "include_descendants": "true"}) == {"q-a", "q-b"}
    assert question_slugs(env, {"category": "missing"}) == set()


def test_tag_filter_deterministic_with_duplicate_names(m04_env):
    env = m04_env
    category = create_category(env, "general", "通用")
    create_tag(env, "mem", "同名内存")
    create_tag(env, "mem-2", "同名内存")
    create_tag(env, "sched", "调度")
    add_question(env, category["id"], "q1", ("mem",))
    add_question(env, category["id"], "q2", ("mem-2", "sched"))
    add_question(env, category["id"], "q3", ("mem", "sched"))
    add_question(env, category["id"], "q4")

    assert question_slugs(env, [("tag", "同名内存")]) == {"q1", "q2", "q3"}
    assert question_slugs(env, [("tag", "mem")]) == {"q1", "q3"}
    assert question_slugs(env, [("tag", "同名内存"), ("tag", "sched")]) == {"q2", "q3"}
    assert question_slugs(env, [("tag", "not-found")]) == set()


def test_tag_code_wins_over_other_tag_name_in_filter(m04_env):
    env = m04_env
    category = create_category(env, "general", "通用")
    create_tag(env, "beta", "alpha")
    create_tag(env, "alpha", "Alpha Label")
    add_question(env, category["id"], "q-alpha", ("alpha",))
    add_question(env, category["id"], "q-beta", ("beta",))

    assert question_slugs(env, [("tag", "alpha")]) == {"q-alpha"}
    assert question_slugs(env, [("tag", "beta")]) == {"q-beta"}


# ---------------------------------------------------------------------------
# E. Question import regression
# ---------------------------------------------------------------------------


def test_import_preserves_existing_tag_name_and_links_new_question(m04_env, tmp_path, monkeypatch):
    env = m04_env
    ensure_env_profile(env)
    monkeypatch.setattr(question_import.settings, "data_root", str(tmp_path / "data"))
    monkeypatch.setattr(question_import.settings, "labs_root", str(tmp_path / "labs"))

    imported = import_package(env, question_package("m04-import-a", tags=("sched",)))
    assert imported[0]["question"] == "m04-import-a"
    tag = tag_state(env, "sched")
    renamed = env.client.patch(
        f"/api/v1/admin/question-tags/{tag.id}",
        headers=env.admin_headers,
        json={"name": "调度管理"},
    )
    assert renamed.status_code == 200, renamed.text

    import_package(env, question_package("m04-import-b", tags=("sched", "memory")))
    assert tag_state(env, "sched").name == "调度管理"
    assert tag_state(env, "memory").name == "memory"
    first = question_state(env, "m04-import-a")
    second = question_state(env, "m04-import-b")
    assert question_tag_codes(env, first.id) == {"sched"}
    assert question_tag_codes(env, second.id) == {"sched", "memory"}
    with env.Session() as db:
        assert db.query(models.QuestionVersion).filter(models.QuestionVersion.question_id == second.id).count() == 1


def test_replace_draft_import_preserves_existing_tag_name(m04_env, tmp_path, monkeypatch):
    env = m04_env
    ensure_env_profile(env)
    monkeypatch.setattr(question_import.settings, "data_root", str(tmp_path / "data"))
    monkeypatch.setattr(question_import.settings, "labs_root", str(tmp_path / "labs"))
    import_package(env, question_package("m04-import-replace", title="Old title", tags=("sched",)))
    tag = tag_state(env, "sched")
    renamed = env.client.patch(
        f"/api/v1/admin/question-tags/{tag.id}",
        headers=env.admin_headers,
        json={"name": "自定义调度"},
    )
    assert renamed.status_code == 200, renamed.text

    replaced = import_package(
        env,
        question_package(
            "m04-import-replace",
            title="New title",
            tags=("sched",),
            source="int main(void){return 1;}\n",
        ),
        replace_draft=True,
    )
    assert replaced[0]["replaced"] is True
    assert question_state(env, "m04-import-replace").title == "New title"
    assert tag_state(env, "sched").name == "自定义调度"
    question = question_state(env, "m04-import-replace")
    assert question_tag_codes(env, question.id) == {"sched"}
    with env.Session() as db:
        version = (
            db.query(models.QuestionVersion)
            .filter(models.QuestionVersion.question_id == question.id)
            .one()
        )
        assert version.title == "New title"
        assert version.status == "draft"


# ---------------------------------------------------------------------------
# F. Permissions
# ---------------------------------------------------------------------------


def test_taxonomy_permissions_and_db_unchanged_on_denial(m04_env):
    env = m04_env
    category = create_category(env, "secure", "安全目录")
    tag = create_tag(env, "secure-tag", "安全标签")
    question_id = add_question(env, category["id"], "q-permissions", ("secure-tag",))
    _, student_headers = admin_headers(env, "student")
    _, teacher_headers = admin_headers(env, "teacher")

    assert env.client.get("/api/v1/question-categories").status_code == 401
    assert env.client.get("/api/v1/questions").status_code == 401
    assert env.client.get("/api/v1/question-categories", headers=student_headers).status_code == 200
    assert env.client.get("/api/v1/question-tags", headers=student_headers).status_code == 200
    assert env.client.get("/api/v1/questions", headers=student_headers).status_code == 403
    denied_metadata = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=student_headers,
        json={"tags": []},
    )
    assert denied_metadata.status_code == 403
    assert question_tag_codes(env, question_id) == {"secure-tag"}

    assert env.client.get("/api/v1/question-categories", headers=teacher_headers).status_code == 200
    denied_category = env.client.post(
        "/api/v1/admin/question-categories",
        headers=teacher_headers,
        json={"code": "teacher-denied", "name": "不应创建"},
    )
    assert denied_category.status_code == 403
    denied_tag = env.client.post(
        "/api/v1/admin/question-tags",
        headers=teacher_headers,
        json={"code": "teacher-denied", "name": "不应创建"},
    )
    assert denied_tag.status_code == 403
    denied_delete = env.client.delete(
        f"/api/v1/admin/question-tags/{tag['id']}", headers=teacher_headers
    )
    assert denied_delete.status_code == 403
    with env.Session() as db:
        assert (
            db.query(models.QuestionCategory)
            .filter(models.QuestionCategory.code == "teacher-denied")
            .first()
            is None
        )
        assert (
            db.query(models.QuestionTag)
            .filter(models.QuestionTag.code == "teacher-denied")
            .first()
            is None
        )
        assert db.query(models.QuestionTag).filter(models.QuestionTag.code == "secure-tag").one()

    allowed_metadata = env.client.patch(
        f"/api/v1/teacher/questions/{question_id}",
        headers=teacher_headers,
        json={"tags": []},
    )
    assert allowed_metadata.status_code == 200, allowed_metadata.text
    assert question_tag_codes(env, question_id) == set()
