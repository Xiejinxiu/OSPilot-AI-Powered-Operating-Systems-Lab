from __future__ import annotations

import csv
import os
import shutil
import tempfile
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from openpyxl import Workbook
from sqlalchemy import or_
from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal
from .models import (
    Assignment,
    AssignmentQuestion,
    AssignmentQuestionVersion,
    AuditLog,
    Course,
    Enrollment,
    ExportJob,
    GradeAdjustment,
    GradeRun,
    Question,
    QuestionVersion,
    SnapshotBlob,
    Submission,
    TestResult,
    User,
    WorkspaceSnapshot,
)

settings = get_settings()
EXPORT_TTL_HOURS = 24


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def safe_cell(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    if text.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def export_view(job: ExportJob) -> dict:
    now = utcnow()
    available = bool(
        job.status == "done"
        and job.file_key
        and job.expires_at
        and as_utc(job.expires_at) > now
    )
    return {
        "id": str(job.id),
        "requestedBy": str(job.requested_by),
        "courseId": str(job.course_id),
        "type": job.type,
        "format": job.format,
        "filters": job.filters or {},
        "status": job.status,
        "fileName": job.file_name,
        "rowCount": job.row_count,
        "error": job.error,
        "dataCutoffAt": iso(job.data_cutoff_at),
        "createdAt": iso(job.created_at),
        "startedAt": iso(job.started_at),
        "finishedAt": iso(job.finished_at),
        "expiresAt": iso(job.expires_at),
        "downloadAvailable": available,
    }


def export_directory(job_id: UUID) -> Path:
    return Path(settings.data_root) / "exports" / str(job_id)


def export_file_path(job: ExportJob) -> Path:
    if not job.file_key:
        return export_directory(job.id)
    return export_directory(job.id) / job.file_key


def _current_run(db: Session, submission: Submission) -> GradeRun | None:
    if not submission.current_grade_run_id:
        return None
    return db.get(GradeRun, submission.current_grade_run_id)


def _run_for_submission(db: Session, submission: Submission) -> GradeRun | None:
    run = _current_run(db, submission)
    if run:
        return run
    return (
        db.query(GradeRun)
        .filter(GradeRun.submission_id == submission.id)
        .order_by(GradeRun.queued_at.desc())
        .first()
    )


def _snapshot_sha(db: Session, submission: Submission) -> str:
    snapshot = db.get(WorkspaceSnapshot, submission.snapshot_id)
    if not snapshot:
        return ""
    blob = db.get(SnapshotBlob, snapshot.blob_id)
    return blob.sha256 if blob else ""


def _rate_text(value: float) -> str:
    return f"{value:.2f}%"


def _due_status(assignment: Assignment) -> str:
    if not assignment.due_at:
        return "unset"
    return "closed" if utcnow() >= as_utc(assignment.due_at) else "open"


def _active_questions(
    db: Session,
    course_id: UUID,
    assignment_id: UUID | None = None,
    assignment_question_id: UUID | None = None,
    student_visible: bool = False,
):
    query = (
        db.query(AssignmentQuestion, Assignment, AssignmentQuestionVersion, QuestionVersion, Question)
        .join(Assignment, Assignment.id == AssignmentQuestion.assignment_id)
        .join(AssignmentQuestionVersion, AssignmentQuestionVersion.id == AssignmentQuestion.current_version_id)
        .join(QuestionVersion, QuestionVersion.id == AssignmentQuestionVersion.question_version_id)
        .join(Question, Question.id == QuestionVersion.question_id)
        .filter(
            Assignment.course_id == course_id,
            Assignment.status == "published",
            AssignmentQuestion.status == "active",
        )
    )
    if student_visible:
        now = utcnow()
        query = query.filter(or_(Assignment.opens_at.is_(None), Assignment.opens_at <= now))
    if assignment_id:
        query = query.filter(Assignment.id == assignment_id)
    if assignment_question_id:
        query = query.filter(AssignmentQuestion.id == assignment_question_id)
    return query.order_by(Assignment.created_at.asc(), AssignmentQuestion.ordinal.asc()).all()


def _students(db: Session, course_id: UUID, student_id: UUID | None = None) -> list[User]:
    query = (
        db.query(User)
        .join(Enrollment, Enrollment.user_id == User.id)
        .filter(Enrollment.course_id == course_id, Enrollment.role == "student")
    )
    if student_id:
        query = query.filter(User.id == student_id)
    return query.order_by(User.username.asc()).all()


def _submission_stats(db: Session, submissions: list[Submission]) -> dict[tuple[UUID, UUID], dict]:
    stats: dict[tuple[UUID, UUID], dict] = {}
    for submission in submissions:
        key = (submission.user_id, submission.assignment_question_id)
        state = stats.setdefault(
            key,
            {
                "attempts": 0,
                "best": None,
                "best_at": None,
                "first_pass_at": None,
                "latest": None,
            },
        )
        state["attempts"] += 1
        if state["latest"] is None or as_utc(submission.created_at) > as_utc(state["latest"].created_at):
            state["latest"] = submission
        if submission.due_at_snapshot and as_utc(submission.created_at) > as_utc(submission.due_at_snapshot):
            continue
        run = _current_run(db, submission)
        if not run or run.status != "done" or run.score is None:
            continue
        achieved_at = as_utc(run.finished_at) if run.finished_at else as_utc(submission.created_at)
        if (
            state["best"] is None
            or run.score > state["best"]
            or (run.score == state["best"] and as_utc(achieved_at) < as_utc(state["best_at"]))
        ):
            state["best"] = run.score
            state["best_at"] = achieved_at
        if run.max_score > 0 and run.score == run.max_score:
            if state["first_pass_at"] is None or as_utc(achieved_at) < as_utc(state["first_pass_at"]):
                state["first_pass_at"] = achieved_at
    for state in stats.values():
        latest = state["latest"]
        run = _current_run(db, latest) if latest else None
        if run and run.status == "done" and run.score is not None:
            state["last"] = run.score
        else:
            state["last"] = None
        state["last_submit_at"] = latest.created_at if latest else None
    return stats


def _clamp(value: int, upper: int) -> int:
    return max(0, min(upper, value))


def _adjustment_summary(db: Session, adjustments: list[GradeAdjustment]) -> str:
    parts = []
    for adjustment in adjustments:
        parts.append(
            f"{iso(adjustment.created_at)}: auto={adjustment.auto_total}, "
            f"delta={adjustment.delta:+d}, final={adjustment.final_total}, reason={adjustment.reason}"
        )
    return "; ".join(parts)


def _build_gradebook(db: Session, job: ExportJob, course: Course):
    filters = job.filters or {}
    student_filter = UUID(filters["studentId"]) if filters.get("studentId") else None
    qrows = _active_questions(db, course.id, student_visible=bool(filters.get("studentVisible")))
    students = _students(db, course.id, student_filter)
    submissions = db.query(Submission).filter(Submission.course_id == course.id).all()
    stats = _submission_stats(db, submissions)
    by_student = defaultdict(list)
    for submission in submissions:
        by_student[submission.user_id].append(submission)
    question_ids = [row[0].id for row in qrows]
    assignment_ids = {row[1].id for row in qrows}
    course_max = sum(row[2].max_score for row in qrows)

    headers = [
        "课程代码",
        "课程名称",
        "学号",
        "姓名",
        "作业",
        "题目",
        "题目满分",
        "题目best",
        "题目attempts",
        "作业分",
        "课程满分",
        "自动总分",
        "调整累计",
        "最终总分",
        "百分比",
        "总attempts",
        "最后提交",
        "作业截止",
        "截止状态",
        "调整次数",
        "调整前后摘要",
    ]
    rows = []
    for student in students:
        adjustments = (
            db.query(GradeAdjustment)
            .filter(GradeAdjustment.course_id == course.id, GradeAdjustment.user_id == student.id)
            .order_by(GradeAdjustment.created_at.asc(), GradeAdjustment.id.asc())
            .all()
        )
        adjustment_total = sum(item.delta for item in adjustments)
        auto_total = 0
        assignment_scores = defaultdict(int)
        total_attempts = 0
        for aq, assignment, aqv, qv, question in qrows:
            state = stats.get((student.id, aq.id), {})
            best = state.get("best")
            if best is not None:
                auto_total += best
                assignment_scores[assignment.id] += best
            total_attempts += int(state.get("attempts", 0))
        final_total = _clamp(auto_total + adjustment_total, course_max)
        percentage = _rate_text((final_total / course_max) * 100) if course_max else ""
        latest_submission = max(
            by_student.get(student.id, []),
            key=lambda item: as_utc(item.created_at),
            default=None,
        )
        last_submit = iso(latest_submission.created_at) if latest_submission else ""
        summary = _adjustment_summary(db, adjustments)
        if not qrows:
            rows.append(
                [
                    course.code,
                    course.title,
                    student.username,
                    student.display_name,
                    "",
                    "",
                    "",
                    "",
                    0,
                    0,
                    course_max,
                    auto_total,
                    adjustment_total,
                    final_total,
                    percentage,
                    total_attempts,
                    last_submit,
                    "",
                    "",
                    len(adjustments),
                    summary,
                ]
            )
            continue
        for aq, assignment, aqv, qv, question in qrows:
            state = stats.get((student.id, aq.id), {})
            best = state.get("best")
            rows.append(
                [
                    course.code,
                    course.title,
                    student.username,
                    student.display_name,
                    assignment.title,
                    question.title,
                    aqv.max_score,
                    best if best is not None else "",
                    int(state.get("attempts", 0)),
                    assignment_scores.get(assignment.id, 0),
                    course_max,
                    auto_total,
                    adjustment_total,
                    final_total,
                    percentage,
                    total_attempts,
                    last_submit,
                    iso(assignment.due_at) or "",
                    _due_status(assignment),
                    len(adjustments),
                    summary,
                ]
            )
    return headers, rows


def _build_question(db: Session, job: ExportJob, course: Course):
    filters = job.filters or {}
    student_filter = UUID(filters["studentId"]) if filters.get("studentId") else None
    question_filter = UUID(filters["assignmentQuestionId"]) if filters.get("assignmentQuestionId") else None
    if not question_filter:
        raise ValueError("assignmentQuestionId is required for question export")
    qrows = _active_questions(db, course.id, assignment_question_id=question_filter)
    if not qrows:
        raise ValueError("assignment question not found in active published assignment")
    aq, assignment, aqv, qv, question = qrows[0]
    students = _students(db, course.id, student_filter)
    submissions = (
        db.query(Submission)
        .filter(Submission.course_id == course.id, Submission.assignment_question_id == aq.id)
        .all()
    )
    stats = _submission_stats(db, submissions)
    headers = [
        "课程代码",
        "课程名称",
        "学号",
        "姓名",
        "作业",
        "题目",
        "题目满分",
        "best",
        "last",
        "attempts",
        "首次满分时间",
        "作业截止",
        "截止状态",
    ]
    rows = []
    for student in students:
        state = stats.get((student.id, aq.id), {})
        best = state.get("best")
        rows.append(
            [
                course.code,
                course.title,
                student.username,
                student.display_name,
                assignment.title,
                question.title,
                aqv.max_score,
                best if best is not None else "",
                state.get("last") if state.get("last") is not None else "",
                int(state.get("attempts", 0)),
                iso(state.get("first_pass_at")) or "",
                iso(assignment.due_at) or "",
                _due_status(assignment),
            ]
        )
    return headers, rows


def _submission_scope(db: Session, job: ExportJob, course: Course) -> list[Submission]:
    filters = job.filters or {}
    query = db.query(Submission).filter(Submission.course_id == course.id)
    if filters.get("assignmentId"):
        query = query.filter(Submission.assignment_id == UUID(filters["assignmentId"]))
    if filters.get("assignmentQuestionId"):
        query = query.filter(Submission.assignment_question_id == UUID(filters["assignmentQuestionId"]))
    if filters.get("studentId"):
        query = query.filter(Submission.user_id == UUID(filters["studentId"]))
    return query.order_by(Submission.created_at.asc(), Submission.id.asc()).all()


def _submission_titles(db: Session, submissions: list[Submission]):
    assignments: dict[UUID, Assignment] = {}
    questions: dict[UUID, Question] = {}
    for submission in submissions:
        if submission.assignment_id not in assignments:
            assignment = db.get(Assignment, submission.assignment_id)
            if assignment:
                assignments[submission.assignment_id] = assignment
        if submission.assignment_question_id not in questions:
            aqv = db.get(AssignmentQuestionVersion, submission.assignment_question_version_id)
            qv = db.get(QuestionVersion, aqv.question_version_id) if aqv else None
            question = db.get(Question, qv.question_id) if qv else None
            if question:
                questions[submission.assignment_question_id] = question
    return assignments, questions


def _build_submissions(db: Session, job: ExportJob, course: Course):
    submissions = _submission_scope(db, job, course)
    assignments, questions = _submission_titles(db, submissions)
    students = {
        user.id: user
        for user in db.query(User).filter(User.id.in_({s.user_id for s in submissions})).all()
    } if submissions else {}
    headers = [
        "课程代码",
        "课程名称",
        "学号",
        "姓名",
        "作业",
        "题目",
        "提交ID",
        "attempt_no",
        "提交时间",
        "截止快照",
        "snapshot_sha256",
        "grade_run_id",
        "run_kind",
        "run_status",
        "score",
        "max_score",
        "queued_at",
        "started_at",
        "finished_at",
        "duration_ms",
    ]
    rows = []
    for submission in submissions:
        student = students.get(submission.user_id)
        assignment = assignments.get(submission.assignment_id)
        question = questions.get(submission.assignment_question_id)
        run = _run_for_submission(db, submission)
        duration_ms = ""
        if run and run.started_at and run.finished_at:
            duration_ms = int((as_utc(run.finished_at) - as_utc(run.started_at)).total_seconds() * 1000)
        rows.append(
            [
                course.code,
                course.title,
                student.username if student else "",
                student.display_name if student else "",
                assignment.title if assignment else "",
                question.title if question else "",
                str(submission.id),
                submission.attempt_no,
                iso(submission.created_at) or "",
                iso(submission.due_at_snapshot) or "",
                _snapshot_sha(db, submission),
                str(run.id) if run else "",
                run.kind if run else "",
                run.status if run else "",
                run.score if run and run.score is not None else "",
                run.max_score if run else "",
                iso(run.queued_at) if run else "",
                iso(run.started_at) if run else "",
                iso(run.finished_at) if run else "",
                duration_ms,
            ]
        )
    return headers, rows


def _build_cases(db: Session, job: ExportJob, course: Course):
    submissions = _submission_scope(db, job, course)
    assignments, questions = _submission_titles(db, submissions)
    students = {
        user.id: user
        for user in db.query(User).filter(User.id.in_({s.user_id for s in submissions})).all()
    } if submissions else {}
    headers = [
        "课程代码",
        "课程名称",
        "学号",
        "姓名",
        "作业",
        "题目",
        "提交ID",
        "attempt_no",
        "grade_run_id",
        "run_status",
        "test_id",
        "kind",
        "layer",
        "status",
        "points",
        "max_points",
        "message",
    ]
    rows = []
    for submission in submissions:
        run = _current_run(db, submission)
        if not run:
            continue
        tests = (
            db.query(TestResult)
            .filter(TestResult.grade_run_id == run.id)
            .order_by(TestResult.test_id.asc(), TestResult.id.asc())
            .all()
        )
        if not tests:
            continue
        student = students.get(submission.user_id)
        assignment = assignments.get(submission.assignment_id)
        question = questions.get(submission.assignment_question_id)
        for test in tests:
            rows.append(
                [
                    course.code,
                    course.title,
                    student.username if student else "",
                    student.display_name if student else "",
                    assignment.title if assignment else "",
                    question.title if question else "",
                    str(submission.id),
                    submission.attempt_no,
                    str(run.id),
                    run.status,
                    test.test_id,
                    test.kind,
                    test.layer,
                    test.status,
                    test.points,
                    test.max_points,
                    test.message or "",
                ]
            )
    return headers, rows


def build_export_rows(db: Session, job: ExportJob) -> tuple[list[str], list[list[Any]]]:
    course = db.get(Course, job.course_id)
    if not course:
        raise ValueError("course not found")
    if job.type == "gradebook":
        return _build_gradebook(db, job, course)
    if job.type == "question":
        return _build_question(db, job, course)
    if job.type == "submissions":
        return _build_submissions(db, job, course)
    if job.type == "cases":
        return _build_cases(db, job, course)
    raise ValueError("unknown export type")


def _write_xlsx(path: Path, headers: list[str], rows: list[list[Any]]) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "导出"
    sheet.append([safe_cell(value) for value in headers])
    for row in rows:
        sheet.append([safe_cell(value) for value in row])
    for row in sheet.iter_rows():
        for cell in row:
            cell.number_format = "@"
    workbook.save(path)


def _write_csv(path: Path, headers: list[str], rows: list[list[Any]]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([safe_cell(value) for value in headers])
        for row in rows:
            writer.writerow([safe_cell(value) for value in row])


def _atomic_write(path: Path, writer) -> None:
    handle = tempfile.NamedTemporaryFile(
        delete=False,
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    temp_path = Path(handle.name)
    handle.close()
    try:
        writer(temp_path)
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def write_export_file(job: ExportJob, headers: list[str], rows: list[list[Any]]) -> tuple[str, str]:
    directory = export_directory(job.id)
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"{job.type}-{str(job.id)[:8]}"
    if job.format == "both":
        xlsx_path = directory / f"{stem}.xlsx"
        csv_path = directory / f"{stem}.csv"
        _atomic_write(xlsx_path, lambda path: _write_xlsx(path, headers, rows))
        _atomic_write(csv_path, lambda path: _write_csv(path, headers, rows))
        zip_name = f"{stem}.zip"
        zip_path = directory / zip_name
        temp_zip = tempfile.NamedTemporaryFile(
            delete=False, dir=str(directory), prefix=".export.", suffix=".zip"
        )
        temp_zip_path = Path(temp_zip.name)
        temp_zip.close()
        try:
            with zipfile.ZipFile(temp_zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.write(xlsx_path, arcname=xlsx_path.name)
                archive.write(csv_path, arcname=csv_path.name)
            os.replace(temp_zip_path, zip_path)
        finally:
            if temp_zip_path.exists():
                temp_zip_path.unlink()
            xlsx_path.unlink(missing_ok=True)
            csv_path.unlink(missing_ok=True)
        return zip_name, zip_name
    extension = "xlsx" if job.format == "xlsx" else "csv"
    file_name = f"{stem}.{extension}"
    path = directory / file_name
    if job.format == "xlsx":
        _atomic_write(path, lambda temp: _write_xlsx(temp, headers, rows))
    else:
        _atomic_write(path, lambda temp: _write_csv(temp, headers, rows))
    return file_name, file_name


def process_export_job(job_id: str) -> None:
    db = SessionLocal()
    try:
        job = db.get(ExportJob, UUID(job_id))
        if not job:
            return
        job.data_cutoff_at = utcnow()
        try:
            headers, rows = build_export_rows(db, job)
            file_key, file_name = write_export_file(job, headers, rows)
            now = utcnow()
            job.status = "done"
            job.file_key = file_key
            job.file_name = file_name
            job.row_count = len(rows)
            job.error = None
            job.finished_at = now
            job.expires_at = now + timedelta(hours=EXPORT_TTL_HOURS)
            db.add(
                AuditLog(
                    actor_id=job.requested_by,
                    action="export.complete",
                    resource_type="export_job",
                    resource_id=str(job.id),
                    course_id=job.course_id,
                    request_id="worker",
                    before_summary={"status": "processing"},
                    after_summary={"status": "done", "rows": len(rows)},
                    result="ok",
                )
            )
            db.commit()
        except Exception as exc:
            db.rollback()
            job = db.get(ExportJob, UUID(job_id))
            if job:
                job.status = "failed"
                job.error = str(exc)[:2000]
                job.file_key = None
                job.file_name = None
                job.row_count = 0
                job.finished_at = utcnow()
                job.expires_at = None
                db.add(
                    AuditLog(
                        actor_id=job.requested_by,
                        action="export.fail",
                        resource_type="export_job",
                        resource_id=str(job.id),
                        course_id=job.course_id,
                        request_id="worker",
                        before_summary={"status": "processing"},
                        after_summary={"status": "failed", "error": job.error},
                        result="error",
                    )
                )
                db.commit()
            shutil.rmtree(export_directory(UUID(job_id)), ignore_errors=True)
            print(f"export worker: job {job_id} failed: {exc}", flush=True)
    finally:
        db.close()
