"""Appeal read model."""

from sqlalchemy.orm import Session

from ...models import (
    Appeal,
    Assignment,
    AssignmentQuestionVersion,
    GradeRun,
    Question,
    QuestionVersion,
    Submission,
    User,
)
from ...shared.time import iso


def appeal_view(db: Session, appeal: Appeal) -> dict:
    submission = db.get(Submission, appeal.submission_id)
    student = db.get(User, appeal.student_id)
    handler = db.get(User, appeal.handler_id) if appeal.handler_id else None
    assignment = db.get(Assignment, submission.assignment_id) if submission else None
    aqv = db.get(AssignmentQuestionVersion, submission.assignment_question_version_id) if submission else None
    qv = db.get(QuestionVersion, aqv.question_version_id) if aqv else None
    question = db.get(Question, qv.question_id) if qv else None
    run = (
        db.get(GradeRun, submission.current_grade_run_id)
        if submission and submission.current_grade_run_id
        else None
    )
    return {
        "id": str(appeal.id),
        "submissionId": str(appeal.submission_id),
        "courseId": str(appeal.course_id),
        "assignmentQuestionId": str(appeal.assignment_question_id),
        "studentId": str(appeal.student_id),
        "username": student.username if student else None,
        "displayName": student.display_name if student else None,
        "attemptNo": submission.attempt_no if submission else None,
        "assignmentTitle": assignment.title if assignment else None,
        "questionTitle": question.title if question else None,
        "reason": appeal.reason,
        "target": appeal.target,
        "status": appeal.status,
        "handlerId": str(appeal.handler_id) if appeal.handler_id else None,
        "handlerName": handler.display_name if handler else None,
        "resolutionNote": appeal.resolution_note,
        "resolvedAt": iso(appeal.resolved_at),
        "regradeRunId": str(appeal.regrade_run_id) if appeal.regrade_run_id else None,
        "createdAt": iso(appeal.created_at),
        "updatedAt": iso(appeal.updated_at),
        "currentScore": run.score if run else None,
        "currentMaxScore": run.max_score if run else None,
        "currentRunStatus": run.status if run else None,
    }
