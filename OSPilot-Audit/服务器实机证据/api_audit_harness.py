#!/usr/bin/env python3
"""Live API audit harness for the isolated OSPilot test stack.

Runs inside the temporary ospilot-api-audit container. It creates temporary
objects with a unique run suffix, exercises every operation from the deployed
OpenAPI schema, and writes a sanitized result JSON. It never prints passwords
or access tokens.
"""
from __future__ import annotations

import csv
import io
import json
import os
import secrets
import sys
import time
import traceback
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import yaml
from sqlalchemy import or_

from app.db import SessionLocal
from app.models import (
    Appeal,
    Assignment,
    AssignmentQuestion,
    Course,
    Enrollment,
    ExportJob,
    GradeRun,
    LabSession,
    NodeFence,
    Question,
    QuestionVersion,
    Submission,
    User,
)

BASE = "http://127.0.0.1:8000"
ORIGIN = "http://127.0.0.1:18000"
RUN = secrets.token_hex(4)
STARTED = datetime.now(timezone.utc).isoformat()
RESULTS: list[dict[str, Any]] = []
COVERED: set[str] = set()
PHASE = "init"
ADMIN_USER = os.environ["BOOTSTRAP_ADMIN_USERNAME"]
ADMIN_PASSWORD = os.environ["BOOTSTRAP_ADMIN_PASSWORD"]
TEST_QMARK = uuid.uuid4()
TERMINAL_RUN_STATES = {"done", "error", "timeout", "cancelled"}
HTTP_TIMEOUT = httpx.Timeout(60.0, connect=10.0, read=600.0)


class AuditFailure(RuntimeError):
    pass


LOGICAL_FAILURES: list[dict[str, Any]] = []


def logical_failure(op: str, detail: str) -> None:
    LOGICAL_FAILURES.append({"op": op, "phase": PHASE, "detail": detail[:2000]})
    print(f"API_LOGICAL_FAILURE phase={PHASE} op={op} detail={detail[:500]}", flush=True)


def _headers(token: str | None, origin: bool, headers: dict[str, str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if headers:
        out.update(headers)
    if origin:
        out["Origin"] = ORIGIN
    if token:
        out["Authorization"] = f"Bearer {token}"
    return out


def set_phase(name: str) -> None:
    global PHASE
    PHASE = name
    print(f"AUDIT_PHASE {name}", flush=True)

def api(
    client: httpx.Client,
    method: str,
    path: str,
    op: str,
    *,
    token: str | None = None,
    expect: int | tuple[int, ...] = 200,
    origin: bool = False,
    headers: dict[str, str] | None = None,
    **kwargs: Any,
) -> httpx.Response:
    """Call an endpoint, record sanitized metadata, and require an expected status."""
    expected = (expect,) if isinstance(expect, int) else tuple(expect)
    t0 = time.perf_counter()
    try:
        response = client.request(method, path, headers=_headers(token, origin, headers), **kwargs)
    except Exception as exc:
        RESULTS.append(
            {
                "op": op,
                "method": method,
                "path": path,
                "status": None,
                "expected": list(expected),
                "ok": False,
                "ms": round((time.perf_counter() - t0) * 1000, 1),
                "phase": PHASE,
                "error": f"{type(exc).__name__}: {exc}",
            }
        )
        raise
    elapsed = round((time.perf_counter() - t0) * 1000, 1)
    ok = response.status_code in expected
    RESULTS.append(
        {
            "op": op,
            "method": method,
            "path": path,
            "status": response.status_code,
            "expected": list(expected),
            "ok": ok,
            "ms": elapsed,
            "phase": PHASE,
        }
    )
    COVERED.add(op)
    if not ok:
        snippet = response.text[:1200].replace("\n", " ")
        print(f"API_FAIL phase={PHASE} {method} {path} op={op} status={response.status_code} expected={expected} body={snippet}")
        raise AuditFailure(f"{method} {path} returned {response.status_code}, expected {expected}")
    return response


def login(client: httpx.Client, username: str, password: str) -> tuple[str, dict[str, Any]]:
    response = api(
        client,
        "POST",
        "/api/v1/auth/login",
        "POST /api/v1/auth/login",
        origin=True,
        json={"username": username, "password": password},
        expect=200,
    )
    data = response.json()
    if not data.get("accessToken"):
        raise AuditFailure(f"login did not return access token for {username}")
    return data["accessToken"], data.get("user", {})


def bootstrap_admin_state() -> None:
    """Make the cloned bootstrap admin usable for API testing (test DB only)."""
    db = SessionLocal()
    try:
        admin = db.query(User).filter(User.username == ADMIN_USER).first()
        if admin is None:
            raise AuditFailure(f"bootstrap admin {ADMIN_USER!r} not found")
        admin.must_change_password = False
        admin.failed_login_count = 0
        admin.locked_until = None
        admin.is_active = True
        for fence in db.query(NodeFence).all():
            fence.fenced = False
            fence.reason = "audit reset"
        db.commit()
    finally:
        db.close()


def qv_points(db, question_version_id: str) -> list[dict[str, Any]]:
    qv = db.get(QuestionVersion, uuid.UUID(question_version_id))
    if qv is None:
        raise AuditFailure("question version missing for point update")
    # Read the persisted case rows directly for the draft-version points API.
    from app.models import QuestionCase

    cases = (
        db.query(QuestionCase)
        .filter(QuestionCase.question_version_id == qv.id, QuestionCase.kind == "validation")
        .order_by(QuestionCase.test_id.asc())
        .all()
    )
    return [{"testId": c.test_id, "points": c.points} for c in cases]


def force_run_error(run_id: str) -> None:
    db = SessionLocal()
    try:
        run = db.get(GradeRun, uuid.UUID(run_id))
        if run is None:
            raise AuditFailure(f"run {run_id} not found")
        run.status = "error"
        run.error_code = "audit_forced_failure"
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
    finally:
        db.close()


def insert_failed_export(admin_id: str, course_id: str) -> str:
    db = SessionLocal()
    try:
        job = ExportJob(
            requested_by=uuid.UUID(admin_id),
            course_id=uuid.UUID(course_id),
            type="gradebook",
            format="xlsx",
            filters={},
            status="failed",
            error="audit forced failure",
            data_cutoff_at=datetime.now(timezone.utc),
        )
        db.add(job)
        db.commit()
        return str(job.id)
    finally:
        db.close()


def build_question_zip(question_id: str) -> bytes:
    source = Path("/questions/os-sched")
    manifest = yaml.safe_load((source / "question.yaml").read_text(encoding="utf-8"))
    manifest["id"] = question_id
    manifest["version"] = 1
    manifest["title"] = f"审计测试题 {RUN}"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(source.rglob("*")):
            if not file.is_file():
                continue
            if "__pycache__" in file.parts or file.suffix == ".pyc":
                continue
            relative = file.relative_to(source)
            if relative.as_posix() == "question.yaml":
                archive.writestr(str(relative), yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False))
            else:
                archive.write(file, str(relative))
    return buffer.getvalue()


def wait_run(client: httpx.Client, token: str, run_id: str, timeout: float = 180.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        response = client.get(
            f"/api/v1/grade-runs/{run_id}",
            headers=_headers(token, False, None),
            timeout=HTTP_TIMEOUT,
        )
        if response.status_code == 200:
            last = response.json()
            run = last.get("run", last)
            if str(run.get("status", "")) in TERMINAL_RUN_STATES:
                return last
        time.sleep(2)
    raise AuditFailure(f"run {run_id} did not reach a terminal state: {last}")


def require_run_done(data: dict[str, Any], label: str) -> dict[str, Any]:
    run = data.get("run") if isinstance(data, dict) and "run" in data else data
    run = run or {}
    if str(run.get("status", "")) != "done":
        raise AuditFailure(f"{label} did not finish with status=done: {run}")
    return data


def wait_submission(client: httpx.Client, token: str, submission_id: str, timeout: float = 180.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        response = client.get(
            f"/api/v1/submissions/{submission_id}",
            headers=_headers(token, False, None),
            timeout=HTTP_TIMEOUT,
        )
        if response.status_code == 200:
            last = response.json()
            run = last.get("run") or {}
            if str(run.get("status", "")) in TERMINAL_RUN_STATES:
                return last
        time.sleep(2)
    raise AuditFailure(f"submission {submission_id} did not reach a terminal state: {last}")


def wait_batch(client: httpx.Client, token: str, batch_id: str, timeout: float = 180.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        response = client.get(
            f"/api/v1/teacher/regrade-batches/{batch_id}",
            headers=_headers(token, False, None),
            timeout=HTTP_TIMEOUT,
        )
        if response.status_code == 200:
            last = response.json()
            if last.get("status") in {"done", "failed", "partial_failed"}:
                return last
        time.sleep(2)
    raise AuditFailure(f"regrade batch {batch_id} did not finish: {last}")


def wait_export(client: httpx.Client, token: str, export_id: str, timeout: float = 120.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        response = client.get(
            f"/api/v1/exports/{export_id}",
            headers=_headers(token, False, None),
            timeout=HTTP_TIMEOUT,
        )
        if response.status_code == 200:
            last = response.json()
            if last.get("status") in {"done", "failed"}:
                return last
        time.sleep(2)
    raise AuditFailure(f"export {export_id} did not finish: {last}")


def sse_events(client: httpx.Client, token: str, submission_id: str) -> list[str]:
    events: list[str] = []
    t0 = time.perf_counter()
    try:
        with httpx.Client(
            base_url=BASE,
            timeout=httpx.Timeout(30.0, connect=10.0, read=180.0),
            trust_env=False,
            follow_redirects=False,
        ) as sse:
            with sse.stream(
                "GET",
                f"/api/v1/submissions/{submission_id}/events",
                headers={"Authorization": f"Bearer {token}", "Accept": "text/event-stream"},
            ) as response:
                status = response.status_code
                if status != 200:
                    body = response.read().decode(errors="replace")[:500]
                    raise AuditFailure(f"SSE returned {status}: {body}")
                for line in response.iter_lines():
                    if line.startswith("event:"):
                        events.append(line.split(":", 1)[1].strip())
                    if events and events[-1] in {"done", "error"}:
                        break
    except Exception as exc:
        RESULTS.append(
            {
                "op": "GET /api/v1/submissions/{submission_id}/events",
                "method": "GET",
                "path": f"/api/v1/submissions/{submission_id}/events",
                "status": None,
                "expected": [200],
                "ok": False,
                "ms": round((time.perf_counter() - t0) * 1000, 1),
                "phase": PHASE,
                "error": f"{type(exc).__name__}: {exc}",
            }
        )
        raise
    RESULTS.append(
        {
            "op": "GET /api/v1/submissions/{submission_id}/events",
            "method": "GET",
            "path": f"/api/v1/submissions/{submission_id}/events",
            "status": 200,
            "expected": [200],
            "ok": True,
            "ms": round((time.perf_counter() - t0) * 1000, 1),
            "phase": PHASE,
            "sse_events": events,
        }
    )
    COVERED.add("GET /api/v1/submissions/{submission_id}/events")
    return events


def parse_cookie_header(response: httpx.Response, name: str) -> str:
    for key, value in response.headers.multi_items():
        if key.lower() != "set-cookie":
            continue
        first = value.split(";", 1)[0]
        if first.split("=", 1)[0] == name:
            return first.split("=", 1)[1]
    raise AuditFailure(f"cookie {name} not found in response")


def main() -> None:
    global PHASE
    ids: dict[str, Any] = {}

    set_phase("setup")
    bootstrap_admin_state()

    admin_client = httpx.Client(base_url=BASE, timeout=HTTP_TIMEOUT, trust_env=False, follow_redirects=False)
    admin_token, admin_user = login(admin_client, ADMIN_USER, ADMIN_PASSWORD)
    ids["adminUserId"] = admin_user.get("id")
    ids["adminUsername"] = admin_user.get("username")

    api(admin_client, "GET", "/api/v1/healthz", "GET /api/v1/healthz", expect=200)
    api(admin_client, "GET", "/healthz", "GET /healthz", expect=200)
    api(admin_client, "GET", "/api/v1/me", "GET /api/v1/me", token=admin_token, expect=200)

    # ---- identity, users, environment profiles, settings -----------------
    set_phase("identity-admin")
    api(admin_client, "GET", "/api/v1/admin/roles", "GET /api/v1/admin/roles", token=admin_token, expect=200)
    api(admin_client, "GET", "/api/v1/admin/users", "GET /api/v1/admin/users", token=admin_token, expect=200)

    temp_username = f"audituser{RUN}"
    temp_initial_pw = secrets.token_urlsafe(18)
    temp_response = api(
        admin_client,
        "POST",
        "/api/v1/admin/users",
        "POST /api/v1/admin/users",
        token=admin_token,
        expect=201,
        json={
            "username": temp_username,
            "displayName": f"审计临时用户 {RUN}",
            "password": temp_initial_pw,
            "roles": ["student"],
        },
    )
    temp_user = temp_response.json()
    temp_id = temp_user["id"]
    ids["tempUserId"] = temp_id

    api(
        admin_client,
        "PATCH",
        f"/api/v1/admin/users/{temp_id}",
        "PATCH /api/v1/admin/users/{user_id}",
        token=admin_token,
        expect=200,
        json={"displayName": f"审计临时用户已更新 {RUN}", "isActive": True, "roles": ["student"]},
    )

    reset_response = api(
        admin_client,
        "POST",
        f"/api/v1/users/{temp_id}/reset-password",
        "POST /api/v1/users/{user_id}/reset-password",
        token=admin_token,
        expect=200,
    )
    temp_reset_pw = reset_response.json()["temporaryPassword"]

    temp_client = httpx.Client(base_url=BASE, timeout=HTTP_TIMEOUT, trust_env=False, follow_redirects=False)
    temp_token_before_change, temp_user_info = login(temp_client, temp_username, temp_reset_pw)
    temp_final_pw = secrets.token_urlsafe(20)
    api(
        temp_client,
        "POST",
        "/api/v1/auth/change-password",
        "POST /api/v1/auth/change-password",
        token=temp_token_before_change,
        expect=200,
        json={"oldPassword": temp_reset_pw, "newPassword": temp_final_pw},
    )
    # Old token is revoked by design. Use a fresh client for the final auth flows.
    temp_client.close()
    temp_client = httpx.Client(base_url=BASE, timeout=HTTP_TIMEOUT, trust_env=False, follow_redirects=False)
    temp_token, temp_user_info = login(temp_client, temp_username, temp_final_pw)
    temp_new_client = httpx.Client(base_url=BASE, timeout=HTTP_TIMEOUT, trust_env=False, follow_redirects=False)
    temp_new_token, _ = login(temp_new_client, temp_username, temp_final_pw)
    refresh_response = api(
        temp_new_client,
        "POST",
        "/api/v1/auth/refresh",
        "POST /api/v1/auth/refresh",
        token=temp_new_token,
        origin=True,
        expect=200,
    )
    refreshed_token = refresh_response.json().get("accessToken") or ""
    api(
        temp_new_client,
        "POST",
        "/api/v1/auth/logout",
        "POST /api/v1/auth/logout",
        token=refreshed_token,
        origin=True,
        expect=200,
    )

    env_response = api(
        admin_client,
        "GET",
        "/api/v1/env-profiles",
        "GET /api/v1/env-profiles",
        token=admin_token,
        expect=200,
    )
    active_profiles = env_response.json()
    base_profile = next((p for p in active_profiles if p.get("code") == "cpp-toolchain"), None)
    if base_profile is None:
        raise AuditFailure("cpp-toolchain environment profile is missing")
    api(
        admin_client,
        "GET",
        "/api/v1/admin/env-profiles",
        "GET /api/v1/admin/env-profiles",
        token=admin_token,
        expect=200,
    )
    audit_profile_code = f"auditprof{RUN}"
    audit_profile_response = api(
        admin_client,
        "POST",
        "/api/v1/admin/env-profiles",
        "POST /api/v1/admin/env-profiles",
        token=admin_token,
        expect=201,
        json={
            "code": audit_profile_code,
            "name": f"审计环境档案 {RUN}",
            "description": "temporary API audit profile",
            "terminalImage": base_profile["terminalImage"],
            "ideImage": base_profile["ideImage"],
            "toolchainImage": base_profile["toolchainImage"],
        },
    )
    audit_profile_id = audit_profile_response.json()["id"]
    api(
        admin_client,
        "POST",
        f"/api/v1/admin/env-profiles/{audit_profile_id}/archive",
        "POST /api/v1/admin/env-profiles/{profile_id}/archive",
        token=admin_token,
        expect=200,
    )

    api(
        admin_client,
        "GET",
        "/api/v1/admin/settings",
        "GET /api/v1/admin/settings",
        token=admin_token,
        expect=200,
    )
    probe_key = f"auditProbe_{RUN}"
    api(
        admin_client,
        "PUT",
        "/api/v1/admin/settings",
        "PUT /api/v1/admin/settings",
        token=admin_token,
        expect=200,
        json={"settings": {probe_key: {"ok": True}}},
    )
    api(
        admin_client,
        "PUT",
        "/api/v1/admin/settings",
        "PUT /api/v1/admin/settings",
        token=admin_token,
        expect=200,
        json={"settings": {probe_key: None}},
    )

    # ---- courses and roster ---------------------------------------------
    set_phase("course-roster")
    course_code = f"auditapi{RUN}"
    course_response = api(
        admin_client,
        "POST",
        "/api/v1/courses",
        "POST /api/v1/courses",
        token=admin_token,
        expect=200,
        json={"code": course_code, "title": f"API 核对课程 {RUN}", "term": "2026-2027-1"},
    )
    course_id = course_response.json()["id"]
    ids["courseId"] = course_id
    api(admin_client, "GET", "/api/v1/courses", "GET /api/v1/courses", token=admin_token, expect=200)

    student_username = f"auditstu{RUN}"
    student_display = f"审计学生 {RUN}"
    roster_csv = f"student_no,name\n{student_username},{student_display}\n".encode("utf-8")
    roster_response = api(
        admin_client,
        "POST",
        f"/api/v1/courses/{course_id}/roster/import",
        "POST /api/v1/courses/{course_id}/roster/import",
        token=admin_token,
        expect=200,
        files={"file": ("roster.csv", roster_csv, "text/csv")},
    )
    roster_data = roster_response.json()
    created = roster_data.get("created") or []
    if not created:
        raise AuditFailure(f"roster import did not create the unique test student: {roster_data}")
    student_initial_pw = created[0]["initialPassword"]
    api(
        admin_client,
        "GET",
        f"/api/v1/courses/{course_id}/roster",
        "GET /api/v1/courses/{course_id}/roster",
        token=admin_token,
        expect=200,
    )

    student_client = httpx.Client(base_url=BASE, timeout=HTTP_TIMEOUT, trust_env=False, follow_redirects=False)
    student_token_before_change, student_user_info = login(student_client, student_username, student_initial_pw)
    student_id = student_user_info.get("id")
    ids["studentId"] = student_id
    student_final_pw = secrets.token_urlsafe(20)
    api(
        student_client,
        "POST",
        "/api/v1/auth/change-password",
        "POST /api/v1/auth/change-password",
        token=student_token_before_change,
        expect=200,
        json={"oldPassword": student_initial_pw, "newPassword": student_final_pw},
    )
    student_client.close()
    student_client = httpx.Client(base_url=BASE, timeout=HTTP_TIMEOUT, trust_env=False, follow_redirects=False)
    student_token, student_user_info = login(student_client, student_username, student_final_pw)

    # ---- question bank and version/case lifecycle -------------------------
    set_phase("question-bank")
    api(admin_client, "GET", "/api/v1/question-categories", "GET /api/v1/question-categories", token=admin_token)
    questions_response = api(
        admin_client,
        "GET",
        "/api/v1/questions",
        "GET /api/v1/questions",
        token=admin_token,
        expect=200,
    )
    questions = questions_response.json()
    seed_question = next((q for q in questions if q.get("slug") == "os-sched"), None)
    if seed_question is None:
        raise AuditFailure("seed question os-sched missing")
    seed_version = next((v for v in seed_question["versions"] if v.get("version") == 1), None)
    if seed_version is None:
        raise AuditFailure("seed question version 1 missing")
    seed_question_id = seed_question["id"]
    seed_qv_id = seed_version["id"]
    ids["seedQuestionId"] = seed_question_id
    ids["seedQuestionVersionId"] = seed_qv_id

    test_question_slug = f"audit-q-{RUN}"
    question_zip = build_question_zip(test_question_slug)
    import_response = api(
        admin_client,
        "POST",
        "/api/v1/questions/import",
        "POST /api/v1/questions/import",
        token=admin_token,
        expect=200,
        files={"file": ("audit-question.zip", question_zip, "application/zip")},
    )
    imported = import_response.json().get("imported") or []
    if not imported:
        raise AuditFailure(f"question import returned no items: {import_response.json()}")
    imported_item = imported[0]
    test_question_id = imported_item.get("questionId")
    test_qv1_id = imported_item.get("questionVersionId")
    if not test_question_id or not test_qv1_id:
        raise AuditFailure(f"question import item lacks ids: {imported_item}")
    test_question_id = str(test_question_id)
    test_qv1_id = str(test_qv1_id)
    ids["testQuestionId"] = test_question_id
    ids["testQuestionVersionId"] = test_qv1_id

    v1_response = api(
        admin_client,
        "GET",
        f"/api/v1/questions/{test_question_id}/versions/1",
        "GET /api/v1/questions/{question_id}/versions/{version}",
        token=admin_token,
        expect=200,
    )
    v1 = v1_response.json()
    version1 = int(v1["version"])

    v2_response = api(
        admin_client,
        "POST",
        f"/api/v1/teacher/questions/{test_question_id}/versions",
        "POST /api/v1/teacher/questions/{question_id}/versions",
        token=admin_token,
        expect=200,
        json={"sourceVersion": version1, "title": f"审计测试题版本二 {RUN}"},
    )
    v2 = v2_response.json()
    version2 = int(v2["version"])
    qv2_id = str(v2["id"])

    v3_response = api(
        admin_client,
        "POST",
        f"/api/v1/questions/{test_question_id}/versions",
        "POST /api/v1/questions/{question_id}/versions",
        token=admin_token,
        expect=200,
        json={"sourceVersion": version1, "title": f"审计测试题版本三 {RUN}"},
    )
    v3 = v3_response.json()
    version3 = int(v3["version"])
    ids["testVersion2"] = version2
    ids["testVersion3"] = version3

    api(
        admin_client,
        "GET",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}",
        "GET /api/v1/teacher/questions/{question_id}/versions/{version}",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "PUT",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}",
        "PUT /api/v1/teacher/questions/{question_id}/versions/{version}",
        token=admin_token,
        expect=200,
        json={"readme": "# API 审计测试题\n\n临时草稿。\n", "gdbRequired": False},
    )
    api(
        admin_client,
        "PUT",
        f"/api/v1/questions/{test_question_id}/versions/{version2}",
        "PUT /api/v1/questions/{question_id}/versions/{version}",
        token=admin_token,
        expect=200,
        json={"readme": "# API 审计测试题\n\n已更新草稿。\n", "gdbRequired": False},
    )
    api(
        admin_client,
        "PUT",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}/rubric",
        "PUT /api/v1/teacher/questions/{question_id}/versions/{version}/rubric",
        token=admin_token,
        expect=200,
        json={"rubric": {"partial_credit": True}, "rubricVersion": "r1"},
    )
    api(
        admin_client,
        "PUT",
        f"/api/v1/questions/{test_question_id}/versions/{version2}/rubric",
        "PUT /api/v1/questions/{question_id}/versions/{version}/rubric",
        token=admin_token,
        expect=200,
        json={"rubric": {"partial_credit": True}, "rubricVersion": "r1"},
    )

    case_prefix = f"audit_{RUN}"
    sample_ids = [f"{case_prefix}_a", f"{case_prefix}_b", f"{case_prefix}_c", f"{case_prefix}_d"]
    for index, test_id in enumerate(sample_ids[:2]):
        api(
            admin_client,
            "POST",
            f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}/cases",
            "POST /api/v1/teacher/questions/{question_id}/versions/{version}/cases",
            token=admin_token,
            expect=200,
            json={
                "testId": test_id,
                "kind": "sample",
                "points": 0,
                "layer": "L4",
                "validator": "stdout",
                "timeoutMs": 1000,
                "dependencies": [],
                "inputContent": "1\n",
                "expectedContent": "1\n",
            },
        )
    for test_id in sample_ids[2:]:
        api(
            admin_client,
            "POST",
            f"/api/v1/questions/{test_question_id}/versions/{version2}/cases",
            "POST /api/v1/questions/{question_id}/versions/{version}/cases",
            token=admin_token,
            expect=200,
            json={
                "testId": test_id,
                "kind": "sample",
                "points": 0,
                "layer": "L4",
                "validator": "stdout",
                "timeoutMs": 1000,
                "dependencies": [],
                "inputContent": "2\n",
                "expectedContent": "2\n",
            },
        )
    api(
        admin_client,
        "PUT",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}/cases",
        "PUT /api/v1/teacher/questions/{question_id}/versions/{version}/cases",
        token=admin_token,
        expect=200,
        json={"testId": sample_ids[0], "timeoutMs": 1234},
    )
    api(
        admin_client,
        "PUT",
        f"/api/v1/questions/{test_question_id}/versions/{version2}/cases",
        "PUT /api/v1/questions/{question_id}/versions/{version}/cases",
        token=admin_token,
        expect=200,
        json={"testId": sample_ids[1], "timeoutMs": 1234},
    )
    api(
        admin_client,
        "PUT",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}/cases/{sample_ids[0]}",
        "PUT /api/v1/teacher/questions/{question_id}/versions/{version}/cases/{test_id}",
        token=admin_token,
        expect=200,
        json={"timeoutMs": 2345},
    )
    api(
        admin_client,
        "PUT",
        f"/api/v1/questions/{test_question_id}/versions/{version2}/cases/{sample_ids[1]}",
        "PUT /api/v1/questions/{question_id}/versions/{version}/cases/{test_id}",
        token=admin_token,
        expect=200,
        json={"timeoutMs": 2345},
    )
    db = SessionLocal()
    try:
        point_payload = {"cases": qv_points(db, qv2_id)}
        if not point_payload["cases"]:
            raise AuditFailure("no validation cases available for points endpoint")
    finally:
        db.close()
    api(
        admin_client,
        "PATCH",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}/cases",
        "PATCH /api/v1/teacher/questions/{question_id}/versions/{version}/cases",
        token=admin_token,
        expect=200,
        json=point_payload,
    )
    api(
        admin_client,
        "PATCH",
        f"/api/v1/questions/{test_question_id}/versions/{version2}/cases",
        "PATCH /api/v1/questions/{question_id}/versions/{version}/cases",
        token=admin_token,
        expect=200,
        json=point_payload,
    )
    api(
        admin_client,
        "DELETE",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}/cases",
        "DELETE /api/v1/teacher/questions/{question_id}/versions/{version}/cases",
        token=admin_token,
        expect=200,
        params={"testId": sample_ids[0]},
    )
    api(
        admin_client,
        "DELETE",
        f"/api/v1/questions/{test_question_id}/versions/{version2}/cases",
        "DELETE /api/v1/questions/{question_id}/versions/{version}/cases",
        token=admin_token,
        expect=200,
        params={"testId": sample_ids[1]},
    )
    api(
        admin_client,
        "DELETE",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}/cases/{sample_ids[2]}",
        "DELETE /api/v1/teacher/questions/{question_id}/versions/{version}/cases/{test_id}",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "DELETE",
        f"/api/v1/questions/{test_question_id}/versions/{version2}/cases/{sample_ids[3]}",
        "DELETE /api/v1/questions/{question_id}/versions/{version}/cases/{test_id}",
        token=admin_token,
        expect=200,
    )

    api(
        admin_client,
        "POST",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}/validate",
        "POST /api/v1/teacher/questions/{question_id}/versions/{version}/validate",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "POST",
        f"/api/v1/questions/{test_question_id}/versions/{version2}/validate",
        "POST /api/v1/questions/{question_id}/versions/{version}/validate",
        token=admin_token,
        expect=200,
    )
    golden_teacher = api(
        admin_client,
        "POST",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}/golden-run",
        "POST /api/v1/teacher/questions/{question_id}/versions/{version}/golden-run",
        token=admin_token,
        expect=200,
    ).json()
    golden_plain = api(
        admin_client,
        "POST",
        f"/api/v1/questions/{test_question_id}/versions/{version2}/golden-run",
        "POST /api/v1/questions/{question_id}/versions/{version}/golden-run",
        token=admin_token,
        expect=200,
    ).json()
    for label, golden_data in (("teacher", golden_teacher), ("plain", golden_plain)):
        if not golden_data.get("goldenPassed"):
            result = golden_data.get("result") or {}
            logical_failure(
                "POST /api/v1/questions/{question_id}/versions/{version}/golden-run" if label == "plain" else "POST /api/v1/teacher/questions/{question_id}/versions/{version}/golden-run",
                f"HTTP 200 but goldenPassed=false: status={result.get('status')} errorKind={result.get('errorKind')} score={result.get('score')} maxScore={result.get('maxScore')}",
            )
    if not (golden_teacher.get("goldenPassed") and golden_plain.get("goldenPassed")):
        raise AuditFailure(
            "golden-run failed; refusing to inject a golden fixture: "
            f"teacher={golden_teacher.get('result')} plain={golden_plain.get('result')}"
        )
    api(
        admin_client,
        "POST",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}/publish",
        "POST /api/v1/teacher/questions/{question_id}/versions/{version}/publish",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "POST",
        f"/api/v1/questions/{test_question_id}/versions/{version2}/publish",
        "POST /api/v1/questions/{question_id}/versions/{version}/publish",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "POST",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version2}/archive",
        "POST /api/v1/teacher/questions/{question_id}/versions/{version}/archive",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "POST",
        f"/api/v1/questions/{test_question_id}/versions/{version2}/archive",
        "POST /api/v1/questions/{question_id}/versions/{version}/archive",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "DELETE",
        f"/api/v1/teacher/questions/{test_question_id}/versions/{version3}",
        "DELETE /api/v1/teacher/questions/{question_id}/versions/{version}",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "DELETE",
        f"/api/v1/questions/{test_question_id}/versions/1",
        "DELETE /api/v1/questions/{question_id}/versions/{version}",
        token=admin_token,
        expect=200,
    )

    # ---- assignment + student lifecycle ----------------------------------
    set_phase("assignment")
    api(admin_client, "GET", "/api/v1/teacher/assignments", "GET /api/v1/teacher/assignments", token=admin_token)
    now = datetime.now(timezone.utc)
    assignment_title = f"API核对作业 {RUN}"
    assignment_response = api(
        admin_client,
        "POST",
        "/api/v1/teacher/assignments",
        "POST /api/v1/teacher/assignments",
        token=admin_token,
        expect=200,
        json={
            "courseId": course_id,
            "title": assignment_title,
            "opensAt": (now - timedelta(hours=2)).isoformat(),
            "dueAt": (now + timedelta(days=1)).isoformat(),
        },
    )
    assignment_id = assignment_response.json()["id"]
    ids["assignmentId"] = assignment_id
    api(
        admin_client,
        "GET",
        f"/api/v1/teacher/assignments/{assignment_id}",
        "GET /api/v1/teacher/assignments/{assignment_id}",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "PUT",
        f"/api/v1/teacher/assignments/{assignment_id}/schedule",
        "PUT /api/v1/teacher/assignments/{assignment_id}/schedule",
        token=admin_token,
        expect=200,
        json={
            "opensAt": (now - timedelta(hours=1)).isoformat(),
            "dueAt": (now + timedelta(days=2)).isoformat(),
            "reason": "API audit schedule update",
        },
    )
    api(
        admin_client,
        "PUT",
        f"/api/v1/teacher/assignments/{assignment_id}/due",
        "PUT /api/v1/teacher/assignments/{assignment_id}/due",
        token=admin_token,
        expect=200,
        json={"dueAt": (now + timedelta(days=3)).isoformat(), "reason": "API audit due update"},
    )
    add_question_response = api(
        admin_client,
        "POST",
        f"/api/v1/teacher/assignments/{assignment_id}/questions",
        "POST /api/v1/teacher/assignments/{assignment_id}/questions",
        token=admin_token,
        expect=200,
        json={"questionVersionId": seed_qv_id, "maxScore": 100},
    )
    assignment_question_id = add_question_response.json()["assignmentQuestionId"]
    ids["assignmentQuestionId"] = assignment_question_id
    api(
        admin_client,
        "POST",
        f"/api/v1/teacher/assignments/{assignment_id}/publish",
        "POST /api/v1/teacher/assignments/{assignment_id}/publish",
        token=admin_token,
        expect=200,
    )
    api(admin_client, "GET", "/api/v1/teacher/assignments", "GET /api/v1/teacher/assignments", token=admin_token)

    # ---- student sees assignment; session, compile, submit, SSE ---------
    set_phase("student-session")
    api(student_client, "GET", "/api/v1/assignments", "GET /api/v1/assignments", token=student_token, expect=200)
    api(
        student_client,
        "GET",
        f"/api/v1/assignments/{assignment_id}",
        "GET /api/v1/assignments/{assignment_id}",
        token=student_token,
        expect=200,
    )
    api(
        student_client,
        "GET",
        f"/api/v1/assignments/{assignment_id}/questions/{assignment_question_id}",
        "GET /api/v1/assignments/{assignment_id}/questions/{aqid}",
        token=student_token,
        expect=200,
    )
    api(
        student_client,
        "GET",
        f"/api/v1/assignments/{assignment_id}/progress",
        "GET /api/v1/assignments/{assignment_id}/progress",
        token=student_token,
        expect=200,
    )

    session_response = api(
        student_client,
        "POST",
        f"/api/v1/assignment-questions/{assignment_question_id}/sessions",
        "POST /api/v1/assignment-questions/{aq_id}/sessions",
        token=student_token,
        expect=200,
        json={"mode": "terminal", "gdb": False},
    )
    session_data = session_response.json()
    session_id = session_data["id"]
    ids["sessionId"] = session_id
    terminal_url = session_data["terminalUrl"]
    api(
        student_client,
        "GET",
        f"/api/v1/sessions/{session_id}",
        "GET /api/v1/sessions/{session_id}",
        token=student_token,
        expect=200,
    )
    api(
        student_client,
        "POST",
        f"/api/v1/sessions/{session_id}/compile",
        "POST /api/v1/sessions/{session_id}/compile",
        token=student_token,
        expect=200,
    )
    api(
        student_client,
        "GET",
        f"/api/v1/sessions/{session_id}/processes",
        "GET /api/v1/sessions/{session_id}/processes",
        token=student_token,
        expect=200,
    )
    resume_response = api(
        student_client,
        "POST",
        f"/api/v1/sessions/{session_id}/resume",
        "POST /api/v1/sessions/{session_id}/resume",
        token=student_token,
        expect=200,
    )
    terminal_url = resume_response.json()["terminalUrl"]
    ticket = parse_qs(urlsplit(terminal_url).query)["ticket"][0]
    terminal_client = httpx.Client(base_url=BASE, timeout=HTTP_TIMEOUT, trust_env=False, follow_redirects=False)
    enter_response = api(
        terminal_client,
        "GET",
        "/api/v1/terminal/enter",
        "GET /api/v1/terminal/enter",
        token=None,
        expect=303,
        params={"sessionId": session_id, "ticket": ticket},
    )
    terminal_cookie = parse_cookie_header(enter_response, "oslab_terminal")
    api(
        terminal_client,
        "GET",
        "/api/v1/internal/terminal-auth",
        "GET /api/v1/internal/terminal-auth",
        token=None,
        expect=204,
        headers={
            "Cookie": f"oslab_terminal={terminal_cookie}",
            "X-Original-URI": f"/terminal/{session_id}/",
        },
    )
    # A 204 from terminal-auth currently raises an ASGI content-length error in
    # the API process. Probe a second request on the same connection so the
    # broken keep-alive state is not mistaken for a later endpoint failure.
    try:
        terminal_client.post("/api/v1/healthz", timeout=10)
    except Exception as exc:  # noqa: BLE001
        logical_failure(
            "GET /api/v1/internal/terminal-auth",
            f"returned 204 but the next request on the same connection failed: {type(exc).__name__}: {exc}",
        )
    terminal_client.close()

    idem_initial = f"audit-{RUN}-initial"
    submit_response = api(
        student_client,
        "POST",
        "/api/v1/submissions",
        "POST /api/v1/submissions",
        token=student_token,
        expect=202,
        json={
            "assignmentQuestionId": assignment_question_id,
            "labSessionId": session_id,
            "idempotencyKey": idem_initial,
        },
    )
    submit_data = submit_response.json()
    submission_id = submit_data["submissionId"]
    initial_run_id = submit_data.get("gradeRunId")
    ids["submissionId"] = submission_id
    ids["initialRunId"] = initial_run_id
    if not initial_run_id:
        raise AuditFailure(f"submit did not create a grade run: {submit_data}")

    sse = sse_events(student_client, student_token, submission_id)
    if not sse or sse[-1] != "done" or "error" in sse:
        raise AuditFailure(f"initial SSE stream did not end in done: {sse}")
    api(
        student_client,
        "GET",
        f"/api/v1/submissions/{submission_id}",
        "GET /api/v1/submissions/{submission_id}",
        token=student_token,
        expect=200,
    )
    require_run_done(
        wait_submission(student_client, student_token, submission_id),
        "initial submission",
    )
    api(
        student_client,
        "GET",
        f"/api/v1/grade-runs/{initial_run_id}",
        "GET /api/v1/grade-runs/{run_id}",
        token=student_token,
        expect=200,
    )

    api(
        admin_client,
        "GET",
        "/api/v1/teacher/submissions",
        "GET /api/v1/teacher/submissions",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "GET",
        f"/api/v1/teacher/submissions/{submission_id}/source",
        "GET /api/v1/teacher/submissions/{submission_id}/source",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "GET",
        f"/api/v1/teacher/submissions/{submission_id}/snapshot",
        "GET /api/v1/teacher/submissions/{submission_id}/snapshot",
        token=admin_token,
        expect=200,
    )

    # End the session before changing the assignment question (which invalidates active sessions).
    api(
        student_client,
        "DELETE",
        f"/api/v1/sessions/{session_id}",
        "DELETE /api/v1/sessions/{session_id}",
        token=student_token,
        expect=200,
    )
    ids["sessionEnded"] = True

    # ---- auto regrade batch, forced retry, manual regrade ---------------
    set_phase("regrade")
    update_response = api(
        admin_client,
        "PUT",
        f"/api/v1/teacher/assignments/{assignment_id}/questions/{assignment_question_id}",
        "PUT /api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}",
        token=admin_token,
        expect=200,
        json={"maxScore": 90},
    )
    batch_id = update_response.json().get("regradeBatchId")
    if not batch_id:
        raise AuditFailure(f"assignment question update did not return regradeBatchId: {update_response.json()}")
    batch_done = require_run_done(wait_batch(admin_client, admin_token, batch_id), "auto regrade batch")
    api(
        admin_client,
        "GET",
        f"/api/v1/teacher/regrade-batches/{batch_id}",
        "GET /api/v1/teacher/regrade-batches/{batch_id}",
        token=admin_token,
        expect=200,
    )
    runs_in_batch = batch_done.get("runs") or []
    if not runs_in_batch:
        raise AuditFailure("regrade batch has no runs to force for retry test")
    force_run_error(runs_in_batch[0]["runId"])
    failed_batch = api(
        admin_client,
        "GET",
        f"/api/v1/teacher/regrade-batches/{batch_id}",
        "GET /api/v1/teacher/regrade-batches/{batch_id}",
        token=admin_token,
        expect=200,
    ).json()
    if failed_batch.get("status") not in {"failed", "partial_failed"}:
        raise AuditFailure(f"forced regrade batch failure was not reflected: {failed_batch.get('status')}")
    api(
        admin_client,
        "POST",
        f"/api/v1/teacher/regrade-batches/{batch_id}/retry",
        "POST /api/v1/teacher/regrade-batches/{batch_id}/retry",
        token=admin_token,
        expect=200,
    )
    require_run_done(wait_batch(admin_client, admin_token, batch_id), "retried auto regrade batch")

    manual_response = api(
        admin_client,
        "POST",
        f"/api/v1/teacher/submissions/{submission_id}/regrades",
        "POST /api/v1/teacher/submissions/{submission_id}/regrades",
        token=admin_token,
        expect=200,
        json={"reason": "API audit manual regrade"},
    )
    manual_run_id = manual_response.json().get("runId")
    if not manual_run_id:
        raise AuditFailure(f"manual regrade returned no runId: {manual_response.json()}")
    require_run_done(wait_run(admin_client, admin_token, manual_run_id), "manual regrade")
    api(
        admin_client,
        "GET",
        f"/api/v1/grade-runs/{manual_run_id}",
        "GET /api/v1/grade-runs/{run_id}",
        token=admin_token,
        expect=200,
    )

    # ---- appeals ---------------------------------------------------------
    set_phase("appeals")
    appeal_response = api(
        student_client,
        "POST",
        f"/api/v1/submissions/{submission_id}/appeals",
        "POST /api/v1/submissions/{submission_id}/appeals",
        token=student_token,
        expect=201,
        json={"reason": "API audit appeal", "target": "review"},
    )
    appeal_id = appeal_response.json()["id"]
    api(
        student_client,
        "GET",
        f"/api/v1/submissions/{submission_id}/appeals",
        "GET /api/v1/submissions/{submission_id}/appeals",
        token=student_token,
        expect=200,
    )
    api(
        admin_client,
        "GET",
        "/api/v1/teacher/appeals",
        "GET /api/v1/teacher/appeals",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "GET",
        f"/api/v1/teacher/appeals/{appeal_id}",
        "GET /api/v1/teacher/appeals/{appeal_id}",
        token=admin_token,
        expect=200,
    )
    resolve_response = api(
        admin_client,
        "POST",
        f"/api/v1/teacher/appeals/{appeal_id}",
        "POST /api/v1/teacher/appeals/{appeal_id}",
        token=admin_token,
        expect=200,
        json={"action": "regrade", "note": "API audit appeal regrade"},
    )
    appeal_run_id = resolve_response.json().get("regradeRunId")
    if not appeal_run_id:
        raise AuditFailure(f"appeal regrade returned no regradeRunId: {resolve_response.json()}")
    require_run_done(wait_run(admin_client, admin_token, appeal_run_id), "appeal regrade")

    # ---- grades, gradebook, adjustment, exports -------------------------
    set_phase("grades")
    api(
        admin_client,
        "GET",
        f"/api/v1/teacher/courses/{course_id}/gradebook",
        "GET /api/v1/teacher/courses/{course_id}/gradebook",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "POST",
        "/api/v1/teacher/grade-adjustments",
        "POST /api/v1/teacher/grade-adjustments",
        token=admin_token,
        expect=201,
        json={
            "courseId": course_id,
            "studentId": student_id,
            "delta": 5,
            "reason": "API audit adjustment",
        },
    )
    api(
        student_client,
        "GET",
        f"/api/v1/courses/{course_id}/my-grade",
        "GET /api/v1/courses/{course_id}/my-grade",
        token=student_token,
        expect=200,
    )
    api(
        admin_client,
        "GET",
        f"/api/v1/teacher/courses/{course_id}/gradebook",
        "GET /api/v1/teacher/courses/{course_id}/gradebook",
        token=admin_token,
        expect=200,
    )
    api(
        admin_client,
        "GET",
        f"/api/v1/teacher/appeals",
        "GET /api/v1/teacher/appeals",
        token=admin_token,
        expect=200,
    )

    # ---- exports: normal job and forced-failure retry -------------------
    set_phase("exports")
    export_response = api(
        admin_client,
        "POST",
        "/api/v1/exports",
        "POST /api/v1/exports",
        token=admin_token,
        expect=202,
        json={"type": "gradebook", "format": "xlsx", "courseId": course_id},
    )
    export_id = export_response.json()["id"]
    ids["exportJobId"] = export_id
    api(
        admin_client,
        "GET",
        f"/api/v1/exports/{export_id}",
        "GET /api/v1/exports/{export_id}",
        token=admin_token,
        expect=200,
    )
    wait_export(admin_client, admin_token, export_id)
    api(
        admin_client,
        "GET",
        f"/api/v1/exports/{export_id}/download",
        "GET /api/v1/exports/{export_id}/download",
        token=admin_token,
        expect=200,
    )

    forced_export_id = insert_failed_export(ids["adminUserId"], course_id)
    ids["forcedExportJobId"] = forced_export_id
    api(
        admin_client,
        "POST",
        f"/api/v1/exports/{forced_export_id}/retry",
        "POST /api/v1/exports/{export_id}/retry",
        token=admin_token,
        expect=200,
    )
    wait_export(admin_client, admin_token, forced_export_id)
    api(
        admin_client,
        "GET",
        f"/api/v1/exports/{forced_export_id}",
        "GET /api/v1/exports/{export_id}",
        token=admin_token,
        expect=200,
    )

    # ---- final node fence and cleanup -----------------------------------
    set_phase("nodes")
    api(
        admin_client,
        "POST",
        "/api/v1/teacher/nodes/A/fence",
        "POST /api/v1/teacher/nodes/{node_id}/fence",
        token=admin_token,
        expect=200,
        json={"reason": "API audit fence"},
    )
    api(
        admin_client,
        "POST",
        "/api/v1/teacher/nodes/A/unfence",
        "POST /api/v1/teacher/nodes/{node_id}/unfence",
        token=admin_token,
        expect=200,
        json={"reason": "API audit unfence"},
    )

    # Finish the assignment question cleanup after all student-facing tests.
    api(
        admin_client,
        "DELETE",
        f"/api/v1/teacher/assignments/{assignment_id}/questions/{assignment_question_id}",
        "DELETE /api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}",
        token=admin_token,
        expect=200,
    )

    api(admin_client, "GET", "/api/v1/healthz", "GET /api/v1/healthz", expect=200)
    ids["completed"] = True

    # Save a small, non-secret fixture summary for later cleanup/reporting.
    Path("/tmp/ospilot-api-audit-fixtures.json").write_text(
        json.dumps({"run": RUN, **ids}, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    error = None
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    finally:
        try:
            openapi = httpx.get(f"{BASE}/openapi.json", timeout=30).json()
            all_ops = {
                f"{method.upper()} {path}"
                for path, methods in openapi.get("paths", {}).items()
                for method in methods
            }
        except Exception as exc:  # noqa: BLE001
            all_ops = set()
            print(f"OPENAPI_READ_ERROR: {type(exc).__name__}: {exc}")
        failures = [row for row in RESULTS if not row.get("ok")]
        summary = {
            "run": RUN,
            "startedAt": STARTED,
            "finishedAt": datetime.now(timezone.utc).isoformat(),
            "base": BASE,
            "phase": PHASE,
            "error": error,
            "operationsAttempted": len(COVERED),
            "operationsTotal": len(all_ops),
            "missingOperations": sorted(all_ops - COVERED),
            "failedCalls": failures,
            "logicalFailures": LOGICAL_FAILURES,
            "results": RESULTS,
        }
        Path("/tmp/ospilot-api-audit-results.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("=== API_AUDIT_RESULT_JSON ===")
        print(json.dumps(summary, ensure_ascii=False))
        print("=== API_AUDIT_RESULT_END ===")
