"""HTTP routes for grade exports."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from ...exports import export_file_path, export_view
from ...models import (
    Assignment,
    AssignmentQuestion,
    Course,
    ExportJob,
    User,
)
from ...security import current_role_set, get_current_user, get_db
from ...shared.audit import audit
from ...shared.time import as_utc, now_utc
from ..courses.service import can_student_access_course
from .schemas import ExportCreateRequest
from .service import can_access_export, export_media_type

router = APIRouter()


@router.post("/api/v1/exports", status_code=202)
def create_export(
    payload: ExportCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    roles = current_role_set(db, user.id)
    privileged = bool(roles & {"teacher", "admin"})
    if not privileged and "student" not in roles:
        raise HTTPException(status_code=403, detail="forbidden")
    course = db.get(Course, payload.course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    student_filter = payload.student_id
    if not privileged:
        if payload.type not in {"gradebook", "submissions"}:
            raise HTTPException(status_code=403, detail="students may export only own gradebook or submissions")
        if student_filter and student_filter != user.id:
            raise HTTPException(status_code=403, detail="forbidden")
        if not can_student_access_course(db, user, course):
            raise HTTPException(status_code=403, detail="not enrolled")
        student_filter = user.id
    elif student_filter:
        if not db.get(User, student_filter):
            raise HTTPException(status_code=404, detail="student not found")

    assignment = None
    assignment_question = None
    if payload.assignment_id:
        assignment = db.get(Assignment, payload.assignment_id)
        if not assignment or assignment.course_id != course.id:
            raise HTTPException(status_code=422, detail="assignment is not in course")
    if payload.assignment_question_id:
        assignment_question = db.get(AssignmentQuestion, payload.assignment_question_id)
        if not assignment_question:
            raise HTTPException(status_code=404, detail="assignment question not found")
        owner_assignment = db.get(Assignment, assignment_question.assignment_id)
        if not owner_assignment or owner_assignment.course_id != course.id:
            raise HTTPException(status_code=422, detail="assignment question is not in course")
        if assignment and assignment.id != owner_assignment.id:
            raise HTTPException(status_code=422, detail="assignment question is not in assignment")
        assignment = assignment or owner_assignment
    if payload.type == "question":
        if not assignment_question:
            raise HTTPException(status_code=422, detail="assignmentQuestionId is required for question export")
        if assignment_question.status != "active" or assignment is None or assignment.status != "published":
            raise HTTPException(status_code=422, detail="assignment question is not active")

    filters = {}
    if student_filter:
        filters["studentId"] = str(student_filter)
    if payload.assignment_id:
        filters["assignmentId"] = str(payload.assignment_id)
    if payload.assignment_question_id:
        filters["assignmentQuestionId"] = str(payload.assignment_question_id)
    if not privileged:
        # Keep the student's own export consistent with the student-facing
        # grade view: assignments that have not opened yet are not revealed.
        filters["studentVisible"] = True
    now = now_utc()
    job = ExportJob(
        requested_by=user.id,
        course_id=course.id,
        type=payload.type,
        format=payload.format,
        filters=filters,
        status="queued",
        data_cutoff_at=now,
    )
    db.add(job)
    db.flush()
    audit(
        db,
        user.id,
        "export.create",
        "export_job",
        str(job.id),
        course.id,
        after={"type": payload.type, "format": payload.format, "filters": filters},
    )
    db.commit()
    return export_view(job)


@router.get("/api/v1/exports/{export_id}")
def export_detail(
    export_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    job = db.get(ExportJob, export_id)
    if not job:
        raise HTTPException(status_code=404, detail="export not found")
    if not can_access_export(db, user, job):
        raise HTTPException(status_code=403, detail="forbidden")
    return export_view(job)


@router.get("/api/v1/exports/{export_id}/download")
def download_export(
    export_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    job = db.get(ExportJob, export_id)
    if not job:
        raise HTTPException(status_code=404, detail="export not found")
    if not can_access_export(db, user, job):
        raise HTTPException(status_code=403, detail="forbidden")
    if job.status != "done" or not job.file_key:
        raise HTTPException(status_code=409, detail="export not ready")
    if job.expires_at and now_utc() >= as_utc(job.expires_at):
        raise HTTPException(status_code=410, detail="export expired")
    path = export_file_path(job)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="export file not found")
    audit(
        db,
        user.id,
        "export.download",
        "export_job",
        str(job.id),
        job.course_id,
        after={"fileName": job.file_name},
    )
    db.commit()
    return FileResponse(path, filename=job.file_name or path.name, media_type=export_media_type(path))


@router.post("/api/v1/exports/{export_id}/retry")
def retry_export(
    export_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    job = db.get(ExportJob, export_id)
    if not job:
        raise HTTPException(status_code=404, detail="export not found")
    if not can_access_export(db, user, job):
        raise HTTPException(status_code=403, detail="forbidden")
    if job.status != "failed":
        raise HTTPException(status_code=409, detail="only failed exports can be retried")
    before = {"status": job.status, "error": job.error}
    job.status = "queued"
    job.error = None
    job.file_key = None
    job.file_name = None
    job.row_count = 0
    job.started_at = None
    job.finished_at = None
    job.expires_at = None
    job.data_cutoff_at = now_utc()
    audit(
        db,
        user.id,
        "export.retry",
        "export_job",
        str(job.id),
        job.course_id,
        before=before,
        after={"status": "queued"},
    )
    db.commit()
    return export_view(job)
