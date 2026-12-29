"""Grading read models, run creation and course gradebook computation."""

import uuid
from datetime import datetime
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ...models import (
    Assignment,
    AssignmentQuestion,
    AssignmentQuestionVersion,
    Course,
    Enrollment,
    GradeAdjustment,
    GradeEvent,
    GradeRun,
    LabSession,
    Question,
    QuestionVersion,
    Submission,
    TestResult,
    User,
)
from ...shared.time import as_utc, iso, now_utc
from ...state_rules import is_build_case
from ..assignments.rules import build_rubric_snapshot


def create_initial_grade_run(
    db: Session,
    submission: Submission,
    aqv: AssignmentQuestionVersion,
    session: LabSession,
) -> GradeRun:
    """Queue the first grade run of a submission in the caller's transaction.

    Nothing is committed here: the submission, its snapshot and the run must
    become visible atomically.
    """
    qv = db.get(QuestionVersion, aqv.question_version_id)
    run = GradeRun(
        submission_id=submission.id,
        node_id=session.node_id,
        kind="initial",
        status="queued",
        assignment_question_version_id=aqv.id,
        question_version_id=aqv.question_version_id,
        rubric_version=aqv.rubric_version,
        rubric_snapshot=build_rubric_snapshot(qv, aqv, aqv.max_score),
        params_seed=session.params_seed,
        max_score=aqv.max_score,
    )
    db.add(run)
    db.flush()
    db.add(
        GradeEvent(
            grade_run_id=run.id,
            seq=1,
            type="stage",
            student_payload={"runId": str(run.id), "stage": "queued", "seq": 1, "ts": iso(now_utc())},
            teacher_payload={"runId": str(run.id), "stage": "queued", "seq": 1, "ts": iso(now_utc())},
        )
    )
    return run


def get_latest_run(db: Session, submission: Submission) -> Optional[GradeRun]:
    if submission.current_grade_run_id:
        run = db.get(GradeRun, submission.current_grade_run_id)
        if run:
            return run
    return (
        db.query(GradeRun)
        .filter(GradeRun.submission_id == submission.id)
        .order_by(GradeRun.queued_at.desc())
        .first()
    )


def build_run_view(db: Session, run: GradeRun, teacher_view: bool) -> dict:
    results = (
        db.query(TestResult)
        .filter(TestResult.grade_run_id == run.id, TestResult.kind == "validation")
        .order_by(TestResult.test_id.asc())
        .all()
    )
    passed = sum(1 for t in results if t.status == "pass")
    total = len(results)
    compile_error = ""
    for t in results:
        if is_build_case(t.test_id, t.detail) and t.status != "pass":
            compile_error = (t.message or "")[:4096]
            break
    data = {
        "runId": str(run.id),
        "status": run.status,
        "score": run.score,
        "maxScore": run.max_score,
        "validationsPassed": passed,
        "validationsTotal": total,
        "compileError": compile_error,
        "errorKind": run.error_code,
        "kind": run.kind,
        "createdAt": iso(run.queued_at),
        "finishedAt": iso(run.finished_at),
    }
    if not teacher_view:
        # Students see the aggregate result and the compiler error only.
        # Per-case ids, layers and messages describe the hidden validation set
        # and must not leave the teacher/admin side, exactly like the SSE
        # 'test' events which are already withheld from students.
        return data
    data["tests"] = [
        {
            "testId": t.test_id,
            "kind": t.kind,
            "layer": t.layer,
            "status": t.status,
            "points": t.points,
            "maxPoints": t.max_points,
            "message": t.message,
            "detail": t.detail,
        }
        for t in results
    ]
    return data


def submission_view(db: Session, submission: Submission, teacher_view: bool) -> dict:
    run = get_latest_run(db, submission)
    return {
        "id": str(submission.id),
        "attemptNo": submission.attempt_no,
        "assignmentQuestionId": str(submission.assignment_question_id),
        "questionVersionId": str(submission.question_version_id),
        "assignmentQuestionVersionId": str(submission.assignment_question_version_id),
        "createdAt": iso(submission.created_at),
        "dueAtSnapshot": iso(submission.due_at_snapshot),
        "currentGradeRunId": str(submission.current_grade_run_id) if submission.current_grade_run_id else None,
        "run": build_run_view(db, run, teacher_view) if run else None,
    }


def clamp_final_total(auto_total: int, adjustment_total: int, course_max: int) -> int:
    return max(0, min(course_max, auto_total + adjustment_total))


def course_grade_questions(db: Session, course_id: uuid.UUID, student_visible: bool = False):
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
        # The student list is only allowed to reveal assignments that have
        # already opened. Teachers still need to plan future assignments.
        now = now_utc()
        query = query.filter(or_(Assignment.opens_at.is_(None), Assignment.opens_at <= now))
    return query.order_by(Assignment.created_at.asc(), AssignmentQuestion.ordinal.asc()).all()


def grade_adjustment_view(db: Session, adjustment: GradeAdjustment) -> dict:
    actor = db.get(User, adjustment.actor_id) if adjustment.actor_id else None
    return {
        "id": str(adjustment.id),
        "delta": adjustment.delta,
        "autoTotal": adjustment.auto_total,
        "adjustmentTotal": adjustment.adjustment_total,
        "courseMax": adjustment.course_max,
        "finalTotal": adjustment.final_total,
        "reason": adjustment.reason,
        "actorId": str(adjustment.actor_id) if adjustment.actor_id else None,
        "actorName": actor.display_name if actor else None,
        "createdAt": iso(adjustment.created_at),
    }


def build_course_gradebook(
    db: Session,
    course_id: uuid.UUID,
    only_user_id: Optional[uuid.UUID] = None,
    student_visible: bool = False,
) -> dict:
    course = db.get(Course, course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    question_rows = course_grade_questions(db, course_id, student_visible=student_visible)
    course_max = sum(row[2].max_score for row in question_rows)
    student_query = (
        db.query(User)
        .join(Enrollment, Enrollment.user_id == User.id)
        .filter(Enrollment.course_id == course_id, Enrollment.role == "student")
    )
    if only_user_id is not None:
        student_query = student_query.filter(User.id == only_user_id)
    students = student_query.order_by(User.username.asc()).all()

    per_question = []
    for aq, assignment, aqv, qv, question in question_rows:
        attempts: dict[uuid.UUID, int] = {}
        # (score, achieved_at, submission, run)
        best: dict[uuid.UUID, tuple[int, datetime, Submission, GradeRun]] = {}
        latest: dict[uuid.UUID, tuple[Submission, Optional[GradeRun]]] = {}
        active: dict[uuid.UUID, uuid.UUID] = {}
        submissions = db.query(Submission).filter(Submission.assignment_question_id == aq.id).all()
        for submission in submissions:
            attempts[submission.user_id] = attempts.get(submission.user_id, 0) + 1
            latest_run = get_latest_run(db, submission)
            previous_latest = latest.get(submission.user_id)
            if previous_latest is None or (
                as_utc(submission.created_at),
                submission.attempt_no or 0,
            ) > (
                as_utc(previous_latest[0].created_at),
                previous_latest[0].attempt_no or 0,
            ):
                latest[submission.user_id] = (submission, latest_run)
            if latest_run is not None and latest_run.status in ("queued", "preparing", "running"):
                active.setdefault(submission.user_id, latest_run.id)
            if not submission.current_grade_run_id:
                continue
            if (
                submission.due_at_snapshot
                and submission.created_at
                and as_utc(submission.created_at) > as_utc(submission.due_at_snapshot)
            ):
                continue
            run = db.get(GradeRun, submission.current_grade_run_id)
            if not run or run.status != "done" or run.score is None:
                continue
            current = best.get(submission.user_id)
            achieved_at = as_utc(run.finished_at) if run.finished_at else as_utc(submission.created_at)
            if (
                current is None
                or run.score > current[0]
                or (run.score == current[0] and achieved_at < as_utc(current[1]))
            ):
                best[submission.user_id] = (run.score, achieved_at, submission, run)
        per_question.append((aq, assignment, aqv, qv, question, attempts, best, latest, active))

    out_students = []
    for student in students:
        items = []
        auto_total = 0
        total_attempts = 0
        for aq, assignment, aqv, qv, question, attempts, best, latest, active in per_question:
            best_value = best.get(student.id)
            best_score = best_value[0] if best_value else None
            if best_score is not None:
                auto_total += best_score
            latest_value = latest.get(student.id)
            latest_submission = latest_value[0] if latest_value else None
            latest_run = latest_value[1] if latest_value else None
            item_attempts = attempts.get(student.id, 0)
            total_attempts += item_attempts
            items.append(
                {
                    "assignmentId": str(assignment.id),
                    "assignmentTitle": assignment.title,
                    "assignmentQuestionId": str(aq.id),
                    "questionTitle": question.title,
                    "maxScore": aqv.max_score,
                    "bestScore": best_score,
                    "bestAttemptNo": best_value[2].attempt_no if best_value else None,
                    "bestSubmissionId": str(best_value[2].id) if best_value else None,
                    "bestAt": iso(best_value[1]) if best_value else None,
                    "latestAttemptNo": latest_submission.attempt_no if latest_submission else None,
                    "latestStatus": latest_run.status if latest_run else None,
                    "hasActiveRun": student.id in active,
                    "attempts": item_attempts,
                    "opensAt": iso(assignment.opens_at),
                    "dueAt": iso(assignment.due_at),
                }
            )
        adjustments = (
            db.query(GradeAdjustment)
            .filter(GradeAdjustment.course_id == course_id, GradeAdjustment.user_id == student.id)
            .order_by(GradeAdjustment.created_at.asc(), GradeAdjustment.id.asc())
            .all()
        )
        adjustment_total = sum(item.delta for item in adjustments)
        final_total = clamp_final_total(auto_total, adjustment_total, course_max)
        out_students.append(
            {
                "studentId": str(student.id),
                "username": student.username,
                "displayName": student.display_name,
                "autoTotal": auto_total,
                "adjustmentTotal": adjustment_total,
                "courseMax": course_max,
                "finalTotal": final_total,
                "attempts": total_attempts,
                "items": items,
                "adjustments": [grade_adjustment_view(db, item) for item in adjustments],
            }
        )
    return {
        "courseId": str(course.id),
        "courseCode": course.code,
        "courseTitle": course.title,
        "courseMax": course_max,
        "questions": [
            {
                "assignmentId": str(assignment.id),
                "assignmentTitle": assignment.title,
                "assignmentQuestionId": str(aq.id),
                "questionTitle": question.title,
                "maxScore": aqv.max_score,
            }
            for aq, assignment, aqv, qv, question in question_rows
        ],
        "students": out_students,
    }


def latest_runs_by_submission(runs: list[GradeRun]) -> list[GradeRun]:
    latest: dict[uuid.UUID, GradeRun] = {}
    for run in runs:
        current = latest.get(run.submission_id)
        if current is None or (
            (as_utc(run.queued_at), str(run.id)) > (as_utc(current.queued_at), str(current.id))
        ):
            latest[run.submission_id] = run
    return sorted(latest.values(), key=lambda item: as_utc(item.queued_at))
