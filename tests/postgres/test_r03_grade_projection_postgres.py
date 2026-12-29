from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services" / "api"))

import app.exports as exports  # noqa: E402
import app.models as m  # noqa: E402
import app.modules.grading.service as grading_service  # noqa: E402

pytestmark = pytest.mark.postgres


def dt(day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(2025, 12, day, hour, minute, tzinfo=timezone.utc)


def _seed(env):
    with env.Session() as db:
        students = []
        for index in range(1, 5):
            student = m.User(
                username=f"student{index}",
                display_name=f"Student {index}",
                password_hash="x",
                must_change_password=False,
                is_active=True,
            )
            db.add(student)
            students.append(student)
        category = m.QuestionCategory(code="r03-cat", name="R03 category")
        course = m.Course(code="R03-001", title="R03 Course", term="2025-2026-1", status="active")
        db.add_all([category, course])
        db.flush()
        for student in students:
            db.add(m.Enrollment(course_id=course.id, user_id=student.id, role="student"))

        open_assignment = m.Assignment(
            course_id=course.id,
            title="Open Assignment",
            status="published",
            opens_at=datetime(2025, 11, 1, tzinfo=timezone.utc),
            due_at=dt(20, 23, 59),
            schedule_version=1,
            created_at=dt(1, 0, 0),
        )
        future_assignment = m.Assignment(
            course_id=course.id,
            title="Future Assignment",
            status="published",
            opens_at=datetime(2099, 1, 1, tzinfo=timezone.utc),
            due_at=None,
            schedule_version=1,
            created_at=dt(2, 0, 0),
        )
        db.add_all([open_assignment, future_assignment])
        db.flush()

        question_specs = [
            ("r03-q1", "Q1 scheduling", 100, open_assignment, 0),
            ("r03-q2", "Q2 banker", 50, open_assignment, 1),
            ("r03-q3", "Future Q3", 100, future_assignment, 0),
        ]
        aqs = []
        for idx, (slug, title, max_score, assignment, ordinal) in enumerate(question_specs, start=1):
            question = m.Question(slug=slug, title=title, category_id=category.id, status="published")
            db.add(question)
            db.flush()
            qv = m.QuestionVersion(
                question_id=question.id,
                version=1,
                title=title,
                content_hash=f"r03-hash-{idx}",
                max_score=max_score,
                rubric={},
                rubric_version="r1",
                env_profile="cpp-toolchain",
                gdb_required=False,
                status="published",
                package_path="",
                published_at=dt(1),
            )
            db.add(qv)
            db.flush()
            aq = m.AssignmentQuestion(assignment_id=assignment.id, ordinal=ordinal, status="active")
            db.add(aq)
            db.flush()
            aqv = m.AssignmentQuestionVersion(
                assignment_question_id=aq.id,
                version=1,
                question_version_id=qv.id,
                max_score=max_score,
                rubric_version="r1",
                status="published",
                published_at=dt(1),
            )
            db.add(aqv)
            db.flush()
            aq.current_version_id = aqv.id
            aqs.append((aq, aqv))

        db.add(m.Workspace(
            user_id=students[0].id,
            course_id=course.id,
            node_id="A",
            assignment_question_id=aqs[0][0].id,
            quota_bytes=1024 * 1024 * 1024,
            used_bytes=0,
            status="active",
        ))
        db.flush()
        blob = m.SnapshotBlob(
            sha256="a" * 64,
            storage_key="r03-baseline",
            reliable_key=None,
            size=123,
            manifest={"files": []},
            reliable_status="ok",
            ref_count=1,
        )
        db.add(blob)
        db.flush()
        workspace = db.query(m.Workspace).filter(m.Workspace.user_id == students[0].id).one()
        snap = m.WorkspaceSnapshot(
            workspace_id=workspace.id,
            user_id=students[0].id,
            assignment_question_id=aqs[0][0].id,
            blob_id=blob.id,
            generation=1,
        )
        db.add(snap)
        db.flush()

        submissions = []
        runs = []

        def add_submission(student, aq_index, created, status, score, finished, attempt):
            aq, aqv = aqs[aq_index]
            submission = m.Submission(
                user_id=student.id,
                course_id=course.id,
                node_id="A",
                assignment_id=aq.assignment_id,
                assignment_question_id=aq.id,
                assignment_question_version_id=aqv.id,
                question_version_id=aqv.question_version_id,
                snapshot_id=snap.id,
                attempt_no=attempt,
                idempotency_key=f"r03-{student.username}-{aq.id}-{attempt}",
                request_fingerprint=f"r03-fp-{len(submissions) + 1}",
                due_at_snapshot=open_assignment.due_at,
                created_at=created,
            )
            db.add(submission)
            db.flush()
            run = m.GradeRun(
                submission_id=submission.id,
                kind="initial",
                status=status,
                node_id="A",
                node_generation=1,
                assignment_question_version_id=aqv.id,
                question_version_id=aqv.question_version_id,
                rubric_version="r1",
                rubric_snapshot={"v": 1},
                max_score=aqv.max_score,
                score=score,
                queued_at=created,
                finished_at=finished,
            )
            db.add(run)
            db.flush()
            submission.current_grade_run_id = run.id
            db.flush()
            submissions.append(submission)
            runs.append(run)
            return submission, run

        # S1 Q1: best 80, tie keeps earliest finish, one invalid current run; attempts 4.
        add_submission(students[0], 0, dt(5, 9), "done", 60, dt(5, 9, 1), 1)
        s1_q1_second, s1_q1_second_run = add_submission(students[0], 0, dt(6, 9), "done", 80, dt(6, 9, 5), 2)
        add_submission(students[0], 0, dt(7, 9), "error", None, dt(7, 9, 1), 3)
        s1_q1_latest, _ = add_submission(students[0], 0, dt(8, 9), "done", 80, dt(8, 9, 5), 4)
        add_submission(students[0], 1, dt(9, 9), "done", 50, dt(9, 9, 2), 1)
        # S2: full score Q1 and partial Q2.
        add_submission(students[1], 0, dt(10, 9), "done", 100, dt(10, 9, 2), 1)
        add_submission(students[1], 1, dt(11, 9), "done", 40, dt(11, 9, 3), 1)
        # S3: on-time best 30; late 100 must not improve best, but is the newest/last.
        add_submission(students[2], 0, dt(12, 9), "done", 30, dt(12, 9, 1), 1)
        add_submission(students[2], 0, dt(21, 9), "done", 100, dt(21, 9, 2), 2)
        add_submission(students[2], 1, dt(13, 9), "error", None, dt(13, 9, 1), 1)
        # S4: no submissions.

        db.add(m.TestResult(
            grade_run_id=s1_q1_second_run.id,
            test_id="v1",
            kind="validation",
            layer="L2",
            status="pass",
            points=100,
            max_points=100,
            message="",
            detail={},
        ))
        db.add(m.GradeAdjustment(
            course_id=course.id,
            user_id=students[1].id,
            actor_id=None,
            auto_total=140,
            adjustment_total=50,
            course_max=250,
            delta=50,
            final_total=190,
            reason="R03 +50",
            created_at=dt(15, 12),
        ))
        db.add(m.GradeAdjustment(
            course_id=course.id,
            user_id=students[2].id,
            actor_id=None,
            auto_total=30,
            adjustment_total=-50,
            course_max=250,
            delta=-50,
            final_total=0,
            reason="R03 -50",
            created_at=dt(16, 12),
        ))
        db.commit()
        return {
            "course_id": course.id,
            "students": students,
            "aqs": [aq for aq, _ in aqs],
            "aq_ids": [aq.id for aq, _ in aqs],
            "latest_q1_s1": s1_q1_latest.id,
        }


def _job(course_id, export_type, filters=None):
    return SimpleNamespace(id=uuid.uuid4(), course_id=course_id, type=export_type, filters=filters or {})


def test_grade_stats_best_ties_deadline_invalid_and_empty(pg_env):
    ids = _seed(pg_env)
    with pg_env.Session() as db:
        submissions = db.query(m.Submission).all()
        stats = grading_service.build_submission_grade_stats(db, submissions)

        s1, s2, s3, s4 = ids["students"]
        q1, q2, _ = ids["aq_ids"]
        first = stats[(s1.id, q1)]
        assert first["attempts"] == 4
        assert first["best"] == 80
        # Both score-80 attempts tie; the older finish must win.
        assert first["best_at"] == dt(6, 9, 5)
        assert first["first_pass_at"] is None
        assert first["last"] == 80
        assert first["latest"].id == ids["latest_q1_s1"]

        s1_q2 = stats[(s1.id, q2)]
        assert s1_q2["best"] == 50
        assert s1_q2["first_pass_at"] == dt(9, 9, 2)
        assert s1_q2["last"] == 50

        s2_q1 = stats[(s2.id, q1)]
        assert s2_q1["best"] == 100
        assert s2_q1["first_pass_at"] == dt(10, 9, 2)
        s2_q2 = stats[(s2.id, q2)]
        assert s2_q2["best"] == 40
        assert s2_q2["first_pass_at"] is None

        late = stats[(s3.id, q1)]
        assert late["attempts"] == 2
        assert late["best"] == 30
        assert late["first_pass_at"] is None
        assert late["last"] == 100
        assert late["last_submit_at"] == dt(21, 9)

        invalid = stats[(s3.id, q2)]
        assert invalid["attempts"] == 1
        assert invalid["best"] is None
        assert invalid["last"] is None
        assert invalid["first_pass_at"] is None

        # No synthetic row for a student with no submissions.
        assert not any(student_id == s4.id for student_id, _ in stats)


def test_gradebook_and_exports_share_m10_projection_real_postgres(pg_env, monkeypatch):
    ids = _seed(pg_env)
    with pg_env.Session() as db:
        teacher = grading_service.build_course_gradebook(db, ids["course_id"])
        visible = grading_service.build_course_gradebook(db, ids["course_id"], student_visible=True)

        calls = {"gradebook": 0, "stats": 0, "questions": 0}
        original_gradebook = exports.build_course_gradebook
        original_stats = exports.build_submission_grade_stats
        original_questions = exports.course_grade_questions

        def gradebook_spy(*args, **kwargs):
            calls["gradebook"] += 1
            return original_gradebook(*args, **kwargs)

        def stats_spy(*args, **kwargs):
            calls["stats"] += 1
            return original_stats(*args, **kwargs)

        def questions_spy(*args, **kwargs):
            calls["questions"] += 1
            return original_questions(*args, **kwargs)

        monkeypatch.setattr(exports, "build_course_gradebook", gradebook_spy)
        monkeypatch.setattr(exports, "build_submission_grade_stats", stats_spy)
        monkeypatch.setattr(exports, "course_grade_questions", questions_spy)

        headers, rows = exports.build_export_rows(db, _job(ids["course_id"], "gradebook"))
        assert calls["gradebook"] == 1
        assert calls["questions"] == 1
        assert len(headers) == 21
        assert len(rows) == 12

        headers_visible, rows_visible = exports.build_export_rows(
            db, _job(ids["course_id"], "gradebook", {"studentVisible": True})
        )
        assert headers_visible == headers
        assert len(rows_visible) == 8
        assert calls["gradebook"] == 2
        assert calls["questions"] == 2

        headers_student, rows_student = exports.build_export_rows(
            db,
            _job(
                ids["course_id"],
                "gradebook",
                {"studentId": str(ids["students"][1].id)},
            ),
        )
        assert headers_student == headers
        assert len(rows_student) == 3
        assert {row[2] for row in rows_student} == {"student2"}
        assert calls["gradebook"] == 3
        assert calls["questions"] == 3

        question_headers, question_rows = exports.build_export_rows(
            db, _job(ids["course_id"], "question", {"assignmentQuestionId": str(ids["aq_ids"][0])})
        )
        assert calls["stats"] == 1
        assert len(question_headers) == 13
        assert len(question_rows) == 4

        # Other export types keep their schemas and are still readable.
        submissions_headers, submissions_rows = exports.build_export_rows(
            db, _job(ids["course_id"], "submissions")
        )
        cases_headers, cases_rows = exports.build_export_rows(db, _job(ids["course_id"], "cases"))
        assert len(submissions_headers) == 20
        assert len(submissions_rows) == 10
        assert len(cases_headers) == 17
        assert len(cases_rows) == 1

    def by_key(rows):
        return {(row[2], row[5]): row for row in rows}

    teacher_rows = by_key(rows)
    visible_rows = by_key(rows_visible)
    # M10 student totals drive the export columns; clamp uses the same course max.
    s2_q1 = teacher_rows[("student2", "Q1 scheduling")]
    assert s2_q1[7:17] == [100, 1, 140, 250, 140, 50, 190, "76.00%", 2, dt(11, 9).isoformat()]
    assert s2_q1[18:] == ["closed", 1, "2025-12-15T12:00:00+00:00: auto=140, delta=+50, final=190, reason=R03 +50"]
    s3_q1 = teacher_rows[("student3", "Q1 scheduling")]
    assert s3_q1[7] == 30  # late 100 must not improve best
    assert s3_q1[8] == 2
    assert s3_q1[13] == 0  # negative adjustment clamps to zero
    s3_q2 = teacher_rows[("student3", "Q2 banker")]
    assert s3_q2[7] == ""
    assert s3_q2[8] == 1
    s4_q1 = teacher_rows[("student4", "Q1 scheduling")]
    assert s4_q1[7] == ""
    assert s4_q1[8] == 0
    assert s4_q1[11:14] == [0, 0, 0]
    assert ("student4", "Future Q3") in teacher_rows
    assert ("student4", "Future Q3") not in visible_rows
    s2_visible = visible_rows[("student2", "Q1 scheduling")]
    assert s2_visible[10:14] == [150, 140, 50, 150]
    assert s2_visible[14] == "100.00%"

    # Export totals equal the direct M10 read model (same course max/student).
    m10_s2 = teacher["students"][1]
    assert teacher["courseMax"] == 250
    assert m10_s2["finalTotal"] == s2_q1[13]
    assert m10_s2["adjustmentTotal"] == s2_q1[12]
    assert visible["courseMax"] == 150
    assert visible["students"][1]["finalTotal"] == 150

    qrows = {(row[2], row[5]): row for row in question_rows}
    s2_row = qrows[("student2", "Q1 scheduling")]
    assert s2_row[7:11] == [100, 100, 1, dt(10, 9, 2).isoformat()]
    s3_row = qrows[("student3", "Q1 scheduling")]
    assert s3_row[7:11] == [30, 100, 2, ""]
    assert qrows[("student4", "Q1 scheduling")][7:11] == ["", "", 0, ""]


def test_gradebook_export_empty_course_keeps_headers(pg_env):
    with pg_env.Session() as db:
        course = m.Course(code="R03-EMPTY", title="Empty Course", term="2025-2026-1", status="active")
        db.add(course)
        db.flush()
        user = m.User(username="empty-student", display_name="Empty", password_hash="x")
        db.add(user)
        db.flush()
        db.add(m.Enrollment(course_id=course.id, user_id=user.id, role="student"))
        db.commit()
        headers, rows = exports.build_export_rows(db, _job(course.id, "gradebook"))
        assert len(headers) == 21
        assert len(rows) == 1
        assert rows[0][10:16] == [0, 0, 0, 0, "", 0]
        assert rows[0][18:21] == ["", 0, ""]
        assert db.execute(text("select 1")).scalar_one() == 1
