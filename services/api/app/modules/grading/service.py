"""Grading read models, run creation and course gradebook computation."""

import uuid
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


def course_grade_questions(
    db: Session,
    course_id: uuid.UUID,
    student_visible: bool = False,
    assignment_id: uuid.UUID | None = None,
    assignment_question_id: uuid.UUID | None = None,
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
        # The student list is only allowed to reveal assignments that have
        # already opened. Teachers still need to plan future assignments.
        now = now_utc()
        query = query.filter(or_(Assignment.opens_at.is_(None), Assignment.opens_at <= now))
    if assignment_id:
        query = query.filter(Assignment.id == assignment_id)
    if assignment_question_id:
        query = query.filter(AssignmentQuestion.id == assignment_question_id)
    return query.order_by(Assignment.created_at.asc(), AssignmentQuestion.ordinal.asc()).all()


def build_submission_grade_stats(
    db: Session, submissions: list[Submission]
) -> dict[tuple[uuid.UUID, uuid.UUID], dict]:
    """Read-only per-(student, assignment question) grade statistics.

    ``attempts`` counts every accepted submission. ``best``/``first_pass_at``
    only consider a done current run of an on-time submission; ties on best
    score keep the earliest achieved time. ``last`` follows the newest
    submission's current run regardless of the due-deadline rule. The same
    snapshot carries the best submission and the newest submission/run
    metadata consumed by the gradebook. Callers own any surrounding
    transaction; this function never commits.
    """

    stats: dict[tuple[uuid.UUID, uuid.UUID], dict] = {}
    for submission in submissions:
        key = (submission.user_id, submission.assignment_question_id)
        state = stats.setdefault(
            key,
            {
                "attempts": 0,
                "best": None,
                "best_submission": None,
                "best_at": None,
                "first_pass_at": None,
                "latest": None,
                "latest_run": None,
                "has_active_run": False,
            },
        )
        state["attempts"] += 1
        latest_run = get_latest_run(db, submission)
        previous_latest = state["latest"]
        if previous_latest is None or (
            as_utc(submission.created_at),
            submission.attempt_no or 0,
        ) > (
            as_utc(previous_latest.created_at),
            previous_latest.attempt_no or 0,
        ):
            state["latest"] = submission
            state["latest_run"] = latest_run
        if latest_run is not None and latest_run.status in ("queued", "preparing", "running"):
            state["has_active_run"] = True
        if submission.due_at_snapshot and as_utc(submission.created_at) > as_utc(submission.due_at_snapshot):
            continue
        run = db.get(GradeRun, submission.current_grade_run_id) if submission.current_grade_run_id else None
        if not run or run.status != "done" or run.score is None:
            continue
        achieved_at = as_utc(run.finished_at) if run.finished_at else as_utc(submission.created_at)
        if (
            state["best"] is None
            or run.score > state["best"]
            or (run.score == state["best"] and as_utc(achieved_at) < as_utc(state["best_at"]))
        ):
            state["best"] = run.score
            state["best_submission"] = submission
            state["best_at"] = achieved_at
        if run.max_score > 0 and run.score == run.max_score:
            if state["first_pass_at"] is None or as_utc(achieved_at) < as_utc(state["first_pass_at"]):
                state["first_pass_at"] = achieved_at
    for state in stats.values():
        latest = state["latest"]
        run = (
            db.get(GradeRun, latest.current_grade_run_id)
            if latest is not None and latest.current_grade_run_id
            else None
        )
        if run and run.status == "done" and run.score is not None:
            state["last"] = run.score
        else:
            state["last"] = None
        state["last_submit_at"] = latest.created_at if latest else None
    return stats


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
        submissions = db.query(Submission).filter(Submission.assignment_question_id == aq.id).all()
        stats = build_submission_grade_stats(db, submissions)
        per_question.append((aq, assignment, aqv, qv, question, stats))

    out_students = []
    for student in students:
        items = []
        auto_total = 0
        total_attempts = 0
        for aq, assignment, aqv, qv, question, stats in per_question:
            state = stats.get((student.id, aq.id), {})
            best_score = state.get("best")
            if best_score is not None:
                auto_total += best_score
            item_attempts = int(state.get("attempts", 0))
            best_submission = state.get("best_submission")
            latest_submission = state.get("latest")
            latest_run = state.get("latest_run")
            total_attempts += item_attempts
            items.append(
                {
                    "assignmentId": str(assignment.id),
                    "assignmentTitle": assignment.title,
                    "assignmentQuestionId": str(aq.id),
                    "questionTitle": question.title,
                    "maxScore": aqv.max_score,
                    "bestScore": best_score,
                    "bestAttemptNo": best_submission.attempt_no if best_submission else None,
                    "bestSubmissionId": str(best_submission.id) if best_submission else None,
                    "bestAt": iso(state.get("best_at")) if best_submission else None,
                    "latestAttemptNo": latest_submission.attempt_no if latest_submission else None,
                    "latestStatus": latest_run.status if latest_run else None,
                    "hasActiveRun": bool(state.get("has_active_run", False)),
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
