from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.models as m  # noqa: E402
import app.modules.assignments.router as assignments_router  # noqa: E402
import app.modules.questions.router as questions_router  # noqa: E402
from app.security import hash_password  # noqa: E402
from m03_support import create_learning_base, seed_grade_run  # noqa: E402

pytestmark = pytest.mark.postgres

ORIGIN = "http://testserver"
PASSWORD = "password123"


def _prepare_base(env, username: str):
    base = create_learning_base(
        env,
        username=username,
        create_workspace=True,
        session_status="ready",
        ticket=True,
    )
    with env.Session() as db:
        admin = db.get(m.User, base.admin_id)
        admin.password_hash = hash_password(PASSWORD)
        admin.must_change_password = False
        db.commit()
    return base


def _admin_login(client, student_username: str) -> str:
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": ORIGIN},
        json={"username": "admin-" + student_username, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text
    return response.json()["accessToken"]


def _headers(token: str) -> dict:
    return {"Origin": ORIGIN, "Authorization": f"Bearer {token}"}


def _add_question_version(
    env,
    base,
    *,
    version: int = 2,
    status: str = "published",
    golden: bool = False,
):
    with env.Session() as db:
        original = db.get(m.QuestionVersion, base.question_version_id)
        content_hash = uuid.uuid4().hex + uuid.uuid4().hex
        golden_result = (
            {"status": "done", "score": 100, "contentHash": content_hash}
            if golden
            else None
        )
        qv = m.QuestionVersion(
            question_id=original.question_id,
            version=version,
            title=original.title,
            content_hash=content_hash,
            max_score=100,
            rubric=original.rubric or {},
            rubric_version=original.rubric_version,
            env_profile=original.env_profile,
            env_profile_snapshot=original.env_profile_snapshot,
            gdb_required=original.gdb_required,
            status=status,
            package_path=original.package_path,
            golden_result=golden_result,
            golden_at=None,
            published_at=None,
        )
        db.add(qv)
        db.commit()
        return qv.id


def _add_second_published_assignment(env, base, *, max_score: int = 80):
    with env.Session() as db:
        assignment = m.Assignment(
            course_id=base.course_id,
            title="R04 second published assignment",
            status="published",
            schedule_version=1,
            created_by=base.admin_id,
        )
        db.add(assignment)
        db.flush()
        aq = m.AssignmentQuestion(
            assignment_id=assignment.id,
            ordinal=0,
            status="active",
        )
        db.add(aq)
        db.flush()
        aqv = m.AssignmentQuestionVersion(
            assignment_question_id=aq.id,
            version=1,
            question_version_id=base.question_version_id,
            max_score=max_score,
            rubric_version="r1",
            status="published",
            created_by=base.admin_id,
        )
        db.add(aqv)
        db.flush()
        aq.current_version_id = aqv.id
        db.commit()
        return assignment.id, aq.id, aqv.id


def _publish(client, base, token, *, version: int = 2):
    return client.post(
        f"/api/v1/questions/{base.question_id}/versions/{version}/publish",
        headers=_headers(token),
    )


def _update_question(client, base, token, payload):
    return client.put(
        f"/api/v1/teacher/assignments/{base.assignment_id}/questions/{base.assignment_question_id}",
        headers=_headers(token),
        json=payload,
    )


def test_publish_question_version_cascades_to_published_assignments_real_postgres(
    pg_env, monkeypatch
):
    base = _prepare_base(pg_env, "r04-publish")
    second_assignment_id, second_aq_id, second_aqv_id = _add_second_published_assignment(
        pg_env, base, max_score=80
    )
    qv2_id = _add_question_version(pg_env, base, status="draft", golden=True)
    seeded = seed_grade_run(pg_env, base, status="done")
    monkeypatch.setattr(
        questions_router.question_versions,
        "validate_version",
        lambda db, qv: {},
    )

    client = TestClient(pg_env.app)
    try:
        token = _admin_login(client, base.username)
        response = _publish(client, base, token)
        assert response.status_code == 200, response.text
        body = response.json()
    finally:
        client.close()

    assert body["questionVersionId"] == str(qv2_id)
    assert body["version"] == 2
    assert body["status"] == "published"
    assert len(body["appliedAssignments"]) == 2
    assert len(body["regradeBatchIds"]) == 2

    applied = {item["assignmentQuestionId"]: item for item in body["appliedAssignments"]}
    base_item = applied[str(base.assignment_question_id)]
    second_item = applied[str(second_aq_id)]
    assert base_item["assignmentId"] == str(base.assignment_id)
    assert base_item["fromQuestionVersionId"] == str(base.question_version_id)
    assert base_item["questionVersionId"] == str(qv2_id)
    assert base_item["invalidatedSessions"] == 1
    assert base_item["regradeStatus"] == "queued"
    assert base_item["totalSubmissions"] == 1
    assert base_item["regradeBatchId"]
    assert second_item["assignmentId"] == str(second_assignment_id)
    assert second_item["fromQuestionVersionId"] == str(base.question_version_id)
    assert second_item["questionVersionId"] == str(qv2_id)
    assert second_item["invalidatedSessions"] == 0
    assert second_item["regradeStatus"] == "done"
    assert second_item["totalSubmissions"] == 0
    assert second_item["regradeBatchId"]

    with pg_env.Session() as db:
        qv1 = db.get(m.QuestionVersion, base.question_version_id)
        qv2 = db.get(m.QuestionVersion, qv2_id)
        assert qv1.status == "published"
        assert qv2.status == "published"
        assert qv2.published_at is not None

        base_aq = db.get(m.AssignmentQuestion, base.assignment_question_id)
        assert base_aq.current_version_id != base.aqv_id
        base_aqv2 = db.get(m.AssignmentQuestionVersion, base_aq.current_version_id)
        assert base_aqv2.version == 2
        assert base_aqv2.question_version_id == qv2_id
        assert base_aqv2.max_score == 100
        assert base_aqv2.status == "published"
        assert db.get(m.AssignmentQuestionVersion, base.aqv_id) is not None

        second_aq = db.get(m.AssignmentQuestion, second_aq_id)
        assert second_aq.current_version_id != second_aqv_id
        second_aqv2 = db.get(m.AssignmentQuestionVersion, second_aq.current_version_id)
        assert second_aqv2.version == 2
        assert second_aqv2.question_version_id == qv2_id
        assert second_aqv2.max_score == 80
        assert second_aqv2.status == "published"
        assert db.get(m.AssignmentQuestionVersion, second_aqv_id) is not None

        session = db.get(m.LabSession, base.session_id)
        assert session.status == "stopped"
        assert session.terminal_ticket_hash is None
        assert session.terminal_ticket_expires_at is None
        assert session.terminal_ticket_consumed_at is None

        base_batch = (
            db.query(m.RegradeBatch)
            .filter(m.RegradeBatch.assignment_question_id == base.assignment_question_id)
            .one()
        )
        assert base_batch.status == "queued"
        assert base_batch.trigger == "question_change"
        assert base_batch.total_submissions == 1
        assert base_batch.from_assignment_question_version_id == base.aqv_id
        assert base_batch.to_assignment_question_version_id == base_aqv2.id

        auto_runs = (
            db.query(m.GradeRun)
            .filter(m.GradeRun.regrade_batch_id == base_batch.id)
            .all()
        )
        assert len(auto_runs) == 1
        assert auto_runs[0].kind == "auto_regrade"
        assert auto_runs[0].status == "queued"
        assert auto_runs[0].submission_id == seeded.submission_id
        assert auto_runs[0].assignment_question_version_id == base_aqv2.id
        assert auto_runs[0].question_version_id == qv2_id
        assert db.get(m.GradeRun, seeded.run_id).status == "done"

        second_batch = (
            db.query(m.RegradeBatch)
            .filter(m.RegradeBatch.assignment_question_id == second_aq_id)
            .one()
        )
        assert second_batch.status == "done"
        assert second_batch.trigger == "question_change"
        assert second_batch.total_submissions == 0
        assert second_batch.from_assignment_question_version_id == second_aqv_id
        assert second_batch.to_assignment_question_version_id == second_aqv2.id
        assert (
            db.query(m.GradeRun)
            .filter(m.GradeRun.regrade_batch_id == second_batch.id)
            .count()
            == 0
        )

        audit_row = (
            db.query(m.AuditLog)
            .filter(m.AuditLog.action == "question.publish")
            .one()
        )
        assert audit_row.resource_id == str(qv2_id)
        audited_applied = audit_row.after_summary["appliedAssignments"]
        assert {row["assignmentQuestionId"] for row in audited_applied} == {
            str(base.assignment_question_id),
            str(second_aq_id),
        }


def test_publish_question_version_rolls_back_cascade_when_audit_fails_real_postgres(
    pg_env, monkeypatch
):
    base = _prepare_base(pg_env, "r04-publish-rollback")
    qv2_id = _add_question_version(pg_env, base, status="draft", golden=True)
    seeded = seed_grade_run(pg_env, base, status="done")
    monkeypatch.setattr(
        questions_router.question_versions,
        "validate_version",
        lambda db, qv: {},
    )
    client = TestClient(pg_env.app, raise_server_exceptions=False)
    try:
        token = _admin_login(client, base.username)

        def boom(*args, **kwargs):
            raise RuntimeError("forced publish audit failure")

        monkeypatch.setattr(questions_router, "audit", boom)
        response = _publish(client, base, token)
        assert response.status_code == 500, response.text
    finally:
        client.close()

    with pg_env.Session() as db:
        qv2 = db.get(m.QuestionVersion, qv2_id)
        assert qv2.status == "draft"
        assert qv2.published_at is None

        aq = db.get(m.AssignmentQuestion, base.assignment_question_id)
        assert aq.current_version_id == base.aqv_id
        assert (
            db.query(m.AssignmentQuestionVersion)
            .filter(
                m.AssignmentQuestionVersion.assignment_question_id
                == base.assignment_question_id
            )
            .count()
            == 1
        )
        assert (
            db.query(m.RegradeBatch)
            .filter(m.RegradeBatch.assignment_question_id == base.assignment_question_id)
            .count()
            == 0
        )
        assert db.query(m.GradeRun).filter(m.GradeRun.kind == "auto_regrade").count() == 0
        session = db.get(m.LabSession, base.session_id)
        assert session.status == "ready"
        assert session.terminal_ticket_hash is not None
        assert (
            db.query(m.AuditLog)
            .filter(m.AuditLog.action == "question.publish")
            .count()
            == 0
        )


def test_update_published_assignment_question_question_change_real_postgres(pg_env):
    base = _prepare_base(pg_env, "r04-update-question")
    qv2_id = _add_question_version(pg_env, base, status="published")
    seeded = seed_grade_run(pg_env, base, status="done")

    client = TestClient(pg_env.app)
    try:
        token = _admin_login(client, base.username)
        response = _update_question(
            client,
            base,
            token,
            {"questionVersionId": str(qv2_id)},
        )
        assert response.status_code == 200, response.text
        body = response.json()
    finally:
        client.close()

    assert set(body) == {
        "assignmentQuestionId",
        "assignmentQuestionVersionId",
        "version",
        "questionVersionId",
        "maxScore",
        "regradeBatchId",
        "regradeStatus",
        "totalSubmissions",
        "invalidatedSessions",
    }
    assert body["assignmentQuestionId"] == str(base.assignment_question_id)
    assert body["version"] == 2
    assert body["questionVersionId"] == str(qv2_id)
    assert body["maxScore"] == 100
    assert body["regradeStatus"] == "queued"
    assert body["totalSubmissions"] == 1
    assert body["invalidatedSessions"] == 1
    assert body["regradeBatchId"]

    with pg_env.Session() as db:
        aq = db.get(m.AssignmentQuestion, base.assignment_question_id)
        new_aqv = db.get(m.AssignmentQuestionVersion, aq.current_version_id)
        assert new_aqv.id != base.aqv_id
        assert new_aqv.version == 2
        assert new_aqv.question_version_id == qv2_id
        assert new_aqv.max_score == 100
        assert db.get(m.AssignmentQuestionVersion, base.aqv_id) is not None

        batch = (
            db.query(m.RegradeBatch)
            .filter(m.RegradeBatch.assignment_question_id == base.assignment_question_id)
            .one()
        )
        assert batch.trigger == "question_change"
        assert batch.status == "queued"
        assert batch.total_submissions == 1
        assert batch.from_assignment_question_version_id == base.aqv_id
        assert batch.to_assignment_question_version_id == new_aqv.id

        auto_runs = (
            db.query(m.GradeRun).filter(m.GradeRun.regrade_batch_id == batch.id).all()
        )
        assert len(auto_runs) == 1
        assert auto_runs[0].submission_id == seeded.submission_id
        assert auto_runs[0].assignment_question_version_id == new_aqv.id
        assert auto_runs[0].question_version_id == qv2_id
        assert db.get(m.GradeRun, seeded.run_id).status == "done"

        session = db.get(m.LabSession, base.session_id)
        assert session.status == "stopped"
        assert session.terminal_ticket_hash is None

        audit_row = (
            db.query(m.AuditLog)
            .filter(m.AuditLog.action == "assignment_question.update")
            .one()
        )
        assert audit_row.after_summary["trigger"] == "question_change"
        assert audit_row.after_summary["invalidatedSessions"] == 1


def test_update_published_assignment_question_max_score_change_real_postgres(pg_env):
    base = _prepare_base(pg_env, "r04-update-score")
    seeded = seed_grade_run(pg_env, base, status="done")

    client = TestClient(pg_env.app)
    try:
        token = _admin_login(client, base.username)
        response = _update_question(client, base, token, {"maxScore": 80})
        assert response.status_code == 200, response.text
        body = response.json()
    finally:
        client.close()

    assert body["version"] == 2
    assert body["questionVersionId"] == str(base.question_version_id)
    assert body["maxScore"] == 80
    assert body["regradeStatus"] == "queued"
    assert body["totalSubmissions"] == 1
    assert body["invalidatedSessions"] == 1

    with pg_env.Session() as db:
        aq = db.get(m.AssignmentQuestion, base.assignment_question_id)
        new_aqv = db.get(m.AssignmentQuestionVersion, aq.current_version_id)
        assert new_aqv.version == 2
        assert new_aqv.question_version_id == base.question_version_id
        assert new_aqv.max_score == 80
        assert new_aqv.id != base.aqv_id

        batch = (
            db.query(m.RegradeBatch)
            .filter(m.RegradeBatch.assignment_question_id == base.assignment_question_id)
            .one()
        )
        assert batch.trigger == "max_score_change"
        assert batch.total_submissions == 1
        assert batch.to_assignment_question_version_id == new_aqv.id
        auto_runs = (
            db.query(m.GradeRun).filter(m.GradeRun.regrade_batch_id == batch.id).all()
        )
        assert len(auto_runs) == 1
        assert auto_runs[0].submission_id == seeded.submission_id
        assert auto_runs[0].assignment_question_version_id == new_aqv.id
        assert auto_runs[0].question_version_id == base.question_version_id
        assert db.get(m.GradeRun, seeded.run_id).status == "done"


def test_update_draft_assignment_question_keeps_in_place_aqv_without_regrade_real_postgres(
    pg_env,
):
    base = _prepare_base(pg_env, "r04-update-draft")
    with pg_env.Session() as db:
        assignment = db.get(m.Assignment, base.assignment_id)
        assignment.status = "draft"
        db.commit()
    qv2_id = _add_question_version(pg_env, base, status="published")
    with pg_env.Session() as db:
        before_session = db.get(m.LabSession, base.session_id)
        before_status = before_session.status
        before_updated_at = before_session.updated_at
        before_ticket_hash = before_session.terminal_ticket_hash
        before_ticket_expires_at = before_session.terminal_ticket_expires_at
        before_ticket_consumed_at = before_session.terminal_ticket_consumed_at
        assert before_status == "ready"
        assert before_ticket_hash is not None
        assert db.get(m.Assignment, base.assignment_id).status == "draft"

    client = TestClient(pg_env.app)
    try:
        token = _admin_login(client, base.username)
        response = _update_question(
            client,
            base,
            token,
            {"questionVersionId": str(qv2_id)},
        )
        assert response.status_code == 200, response.text
        body = response.json()
    finally:
        client.close()

    assert body["assignmentQuestionVersionId"] == str(base.aqv_id)
    assert body["version"] == 1
    assert body["questionVersionId"] == str(qv2_id)
    assert body["regradeBatchId"] is None
    assert body["regradeStatus"] == "not_applicable"
    assert body["totalSubmissions"] == 0
    assert body["invalidatedSessions"] == 0

    with pg_env.Session() as db:
        aq = db.get(m.AssignmentQuestion, base.assignment_question_id)
        assert aq.current_version_id == base.aqv_id
        current = db.get(m.AssignmentQuestionVersion, base.aqv_id)
        assert current.version == 1
        assert current.status == "draft"
        assert current.published_at is None
        assert current.question_version_id == qv2_id
        assert current.max_score == 100
        assert (
            db.query(m.AssignmentQuestionVersion)
            .filter(
                m.AssignmentQuestionVersion.assignment_question_id
                == base.assignment_question_id
            )
            .count()
            == 1
        )
        assert (
            db.query(m.RegradeBatch)
            .filter(m.RegradeBatch.assignment_question_id == base.assignment_question_id)
            .count()
            == 0
        )
        assert db.query(m.GradeRun).filter(m.GradeRun.kind == "auto_regrade").count() == 0
        session = db.get(m.LabSession, base.session_id)
        assert session.status == before_status
        assert session.updated_at == before_updated_at
        assert session.terminal_ticket_hash == before_ticket_hash
        assert session.terminal_ticket_expires_at == before_ticket_expires_at
        assert session.terminal_ticket_consumed_at == before_ticket_consumed_at
        assert db.get(m.Assignment, base.assignment_id).status == "draft"
        audit_row = (
            db.query(m.AuditLog)
            .filter(m.AuditLog.action == "assignment_question.update")
            .one()
        )
        assert audit_row.after_summary["trigger"] == "draft_edit"
        assert audit_row.after_summary["invalidatedSessions"] == 0


def test_update_assignment_question_rolls_back_cascade_when_audit_fails_real_postgres(
    pg_env, monkeypatch
):
    base = _prepare_base(pg_env, "r04-update-rollback")
    qv2_id = _add_question_version(pg_env, base, status="published")
    seed_grade_run(pg_env, base, status="done")
    client = TestClient(pg_env.app, raise_server_exceptions=False)
    try:
        token = _admin_login(client, base.username)

        def boom(*args, **kwargs):
            raise RuntimeError("forced assignment update audit failure")

        monkeypatch.setattr(assignments_router, "audit", boom)
        response = _update_question(
            client,
            base,
            token,
            {"questionVersionId": str(qv2_id)},
        )
        assert response.status_code == 500, response.text
    finally:
        client.close()

    with pg_env.Session() as db:
        aq = db.get(m.AssignmentQuestion, base.assignment_question_id)
        assert aq.current_version_id == base.aqv_id
        assert (
            db.query(m.AssignmentQuestionVersion)
            .filter(
                m.AssignmentQuestionVersion.assignment_question_id
                == base.assignment_question_id
            )
            .count()
            == 1
        )
        assert (
            db.query(m.RegradeBatch)
            .filter(m.RegradeBatch.assignment_question_id == base.assignment_question_id)
            .count()
            == 0
        )
        assert db.query(m.GradeRun).filter(m.GradeRun.kind == "auto_regrade").count() == 0
        session = db.get(m.LabSession, base.session_id)
        assert session.status == "ready"
        assert session.terminal_ticket_hash is not None
        assert (
            db.query(m.AuditLog)
            .filter(m.AuditLog.action == "assignment_question.update")
            .count()
            == 0
        )
