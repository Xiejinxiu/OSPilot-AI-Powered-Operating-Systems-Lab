"""HTTP routes for assignments (student view and teacher management)."""

import uuid
from pathlib import Path

import yaml
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import (
    Assignment,
    AssignmentQuestion,
    AssignmentQuestionVersion,
    Course,
    GradeRun,
    Question,
    QuestionCase,
    QuestionVersion,
    Submission,
    User,
)
from ...security import (
    current_role_set,
    get_current_user,
    get_db,
    require_roles,
)
from ...services.regrade_service import enqueue_auto_regrade
from ...shared.audit import audit
from ...shared.time import (
    as_utc,
    iso,
    normalize_dt,
    now_utc,
)
from ..courses.service import (
    can_student_access_course,
    can_view_course_data,
    course_roles,
    require_course_content_editable,
)
from ..grading.service import get_latest_run
from ..sessions.service import invalidate_question_sessions
from .rules import assignment_visible_to_student, current_aqv
from .schemas import (
    AssignmentCopyRequest,
    AssignmentCreateRequest,
    AssignmentQuestionAddRequest,
    AssignmentQuestionUpdateRequest,
    DueUpdateRequest,
    QuestionRegradeRequest,
    ScheduleRequest,
)

settings = get_settings()

router = APIRouter()


@router.get("/api/v1/assignments")
def list_assignments(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    now = now_utc()
    rows = (
        db.query(Assignment)
        .filter(Assignment.status == "published")
        .order_by(Assignment.created_at.desc())
        .all()
    )
    out = []
    roles = current_role_set(db, user.id)
    for a in rows:
        if roles & {"teacher", "admin"}:
            pass
        elif "student" in roles:
            course = db.get(Course, a.course_id)
            if not course or not can_student_access_course(db, user, course):
                continue
            if a.opens_at and now < as_utc(a.opens_at):
                continue
        else:
            continue
        out.append(
            {
                "id": str(a.id),
                "courseId": str(a.course_id),
                "title": a.title,
                "status": a.status,
                "opensAt": iso(a.opens_at),
                "dueAt": iso(a.due_at),
                "scheduleVersion": a.schedule_version,
            }
        )
    return out


@router.get("/api/v1/assignments/{assignment_id}")
def assignment_detail(
    assignment_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    a = db.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="assignment not found")
    roles = current_role_set(db, user.id)
    if roles & {"teacher", "admin"}:
        pass
    elif "student" in roles:
        if not assignment_visible_to_student(db, user, a):
            raise HTTPException(status_code=403, detail="assignment not visible")
    else:
        raise HTTPException(status_code=403, detail="forbidden")
    aqs = (
        db.query(AssignmentQuestion)
        .filter(AssignmentQuestion.assignment_id == a.id, AssignmentQuestion.status == "active")
        .order_by(AssignmentQuestion.ordinal.asc())
        .all()
    )
    questions = []
    for aq in aqs:
        aqv = current_aqv(db, aq)
        if not aqv:
            continue
        qv = db.get(QuestionVersion, aqv.question_version_id)
        if not qv:
            continue
        q = db.get(Question, qv.question_id)
        questions.append(
            {
                "assignmentQuestionId": str(aq.id),
                "ordinal": aq.ordinal,
                "questionVersionId": str(qv.id),
                "assignmentQuestionVersionId": str(aqv.id),
                "title": q.title if q else "",
                "maxScore": aqv.max_score,
                "gdbRequired": qv.gdb_required,
                "samples": [
                    {"testId": c.test_id, "inputKey": c.input_key, "expectedKey": c.expected_key}
                    for c in db.query(QuestionCase)
                    .filter(QuestionCase.question_version_id == qv.id, QuestionCase.kind == "sample")
                    .order_by(QuestionCase.ordinal.asc())
                    .all()
                ],
            }
        )
    return {
        "id": str(a.id),
        "courseId": str(a.course_id),
        "title": a.title,
        "opensAt": iso(a.opens_at),
        "dueAt": iso(a.due_at),
        "questions": questions,
    }


@router.get("/api/v1/assignments/{assignment_id}/questions/{aqid}")
def assignment_question_detail(
    assignment_id: uuid.UUID,
    aqid: uuid.UUID,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
) -> dict:
    a = db.get(Assignment, assignment_id)
    if not a or not assignment_visible_to_student(db, user, a):
        raise HTTPException(status_code=404, detail="assignment not found")
    aq = db.get(AssignmentQuestion, aqid)
    if not aq or aq.assignment_id != a.id or aq.status != "active":
        raise HTTPException(status_code=404, detail="assignment question not found")
    aqv = current_aqv(db, aq)
    if not aqv:
        raise HTTPException(status_code=404, detail="assignment question has no published version")
    qv = db.get(QuestionVersion, aqv.question_version_id)
    q = db.get(Question, qv.question_id) if qv else None
    if not qv:
        raise HTTPException(status_code=404, detail="question version not found")
    samples = (
        db.query(QuestionCase)
        .filter(QuestionCase.question_version_id == qv.id, QuestionCase.kind == "sample")
        .order_by(QuestionCase.ordinal.asc())
        .all()
    )
    lab_dir = Path(qv.package_path) if qv.package_path else Path(settings.labs_root) / str(qv.id)
    readme = None
    binary = "sched"
    build_command: list[str] = ["make"]
    sample_id = None
    try:
        readme_path = lab_dir / "public" / "README.md"
        if readme_path.is_file():
            readme = readme_path.read_text(encoding="utf-8")[:200000]
        manifest_path = lab_dir / "question.yaml"
        if manifest_path.is_file():
            manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
            if isinstance(manifest, dict):
                build = manifest.get("build") if isinstance(manifest.get("build"), dict) else {}
                binary = str(build.get("binary") or binary)
                cmd = build.get("cmd")
                if isinstance(cmd, list) and cmd and all(isinstance(item, str) for item in cmd):
                    build_command = cmd
                manifest_samples = manifest.get("samples")
                if isinstance(manifest_samples, list) and manifest_samples and isinstance(manifest_samples[0], dict):
                    sample_id = str(manifest_samples[0].get("id")) if manifest_samples[0].get("id") else None
    except Exception:
        pass
    return {
        "assignmentId": str(a.id),
        "assignmentQuestionId": str(aq.id),
        "ordinal": aq.ordinal,
        "questionVersionId": str(qv.id),
        "assignmentQuestionVersionId": str(aqv.id),
        "title": q.title if q else "",
        "maxScore": aqv.max_score,
        "gdbRequired": qv.gdb_required,
        "samples": [
            {"testId": c.test_id, "inputKey": c.input_key, "expectedKey": c.expected_key}
            for c in samples
        ],
        "readme": readme,
        "binary": binary,
        "buildCommand": build_command,
        "sampleId": sample_id,
    }


@router.get("/api/v1/assignments/{assignment_id}/progress")
def assignment_progress(
    assignment_id: uuid.UUID,
    studentId: uuid.UUID | None = None,
    user: User = Depends(require_roles("student", "teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    a = db.get(Assignment, assignment_id)
    if not a:
        raise HTTPException(status_code=404, detail="assignment not found")
    privileged = bool(current_role_set(db, user.id) & {"teacher", "admin"})
    if privileged:
        if not can_view_course_data(db, user, a.course_id):
            raise HTTPException(status_code=404, detail="assignment not found")
        target_id = studentId or user.id
        target = db.get(User, target_id)
        if target is None:
            raise HTTPException(status_code=404, detail="student not found")
        if studentId is not None and target_id != user.id and not course_roles(db, target_id, a.course_id):
            raise HTTPException(status_code=404, detail="student not enrolled")
    else:
        if not assignment_visible_to_student(db, user, a):
            raise HTTPException(status_code=404, detail="assignment not found")
        target_id = user.id
    aqs = db.query(AssignmentQuestion).filter(
        AssignmentQuestion.assignment_id == a.id, AssignmentQuestion.status == "active"
    ).all()
    out = []
    for aq in aqs:
        submissions = db.query(Submission).filter(
            Submission.user_id == target_id, Submission.assignment_question_id == aq.id
        ).all()
        best = None
        latest = None
        for s in submissions:
            if latest is None or as_utc(s.created_at) > as_utc(latest.created_at):
                latest = s
            run = get_latest_run(db, s)
            if run and run.status == "done" and run.score is not None:
                if best is None or run.score > best:
                    best = run.score
        out.append(
            {
                "assignmentQuestionId": str(aq.id),
                "attempts": len(submissions),
                "bestScore": best,
                "latestSubmissionId": str(latest.id) if latest else None,
            }
        )
    return {"assignmentId": str(a.id), "studentId": str(target_id), "questions": out}


@router.get("/api/v1/teacher/assignments")
def teacher_assignments(
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    rows = db.query(Assignment).order_by(Assignment.created_at.desc()).all()
    return [
        {
            "id": str(a.id),
            "courseId": str(a.course_id),
            "title": a.title,
            "status": a.status,
            "opensAt": iso(a.opens_at),
            "dueAt": iso(a.due_at),
            "scheduleVersion": a.schedule_version,
        }
        for a in rows
    ]


@router.post("/api/v1/teacher/assignments")
def create_assignment(
    payload: AssignmentCreateRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    course = db.get(Course, payload.course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    require_course_content_editable(course)
    title = payload.title.strip()
    if not title or len(title) > 256:
        raise HTTPException(status_code=400, detail="title is required and must be <= 256 chars")
    opens_at = normalize_dt(payload.opens_at)
    due_at = normalize_dt(payload.due_at)
    if opens_at and due_at and due_at <= opens_at:
        raise HTTPException(status_code=400, detail="dueAt must be after opensAt")
    assignment = Assignment(
        course_id=course.id,
        title=title,
        status="draft",
        opens_at=opens_at,
        due_at=due_at,
        created_by=user.id,
    )
    db.add(assignment)
    db.flush()
    audit(
        db,
        user.id,
        "assignment.create",
        "assignment",
        str(assignment.id),
        course.id,
        after={"title": title, "opensAt": iso(opens_at), "dueAt": iso(due_at)},
    )
    db.commit()
    return {
        "id": str(assignment.id),
        "courseId": str(course.id),
        "title": assignment.title,
        "status": assignment.status,
        "opensAt": iso(assignment.opens_at),
        "dueAt": iso(assignment.due_at),
        "scheduleVersion": assignment.schedule_version,
    }


@router.post("/api/v1/teacher/assignments/{assignment_id}/copy", status_code=201)
def copy_assignment(
    assignment_id: uuid.UUID,
    payload: AssignmentCopyRequest | None = None,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    source = db.get(Assignment, assignment_id)
    if not source:
        raise HTTPException(status_code=404, detail="assignment not found")
    course = db.get(Course, source.course_id)
    if not course:
        raise HTTPException(status_code=404, detail="course not found")
    require_course_content_editable(course)
    custom_title = payload.title.strip() if payload and payload.title else ""
    title = (custom_title or f"{source.title}（副本）")[:256]
    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    copy_schedule = payload.copy_schedule if payload else True
    copied = Assignment(
        course_id=source.course_id,
        title=title,
        status="draft",
        opens_at=source.opens_at if copy_schedule else None,
        due_at=source.due_at if copy_schedule else None,
        created_by=user.id,
    )
    db.add(copied)
    db.flush()
    source_aqs = (
        db.query(AssignmentQuestion)
        .filter(AssignmentQuestion.assignment_id == source.id, AssignmentQuestion.status == "active")
        .order_by(AssignmentQuestion.ordinal.asc())
        .all()
    )
    question_count = 0
    for source_aq in source_aqs:
        source_aqv = current_aqv(db, source_aq)
        if not source_aqv:
            continue
        new_aq = AssignmentQuestion(
            assignment_id=copied.id,
            ordinal=source_aq.ordinal,
            status="active",
        )
        db.add(new_aq)
        db.flush()
        new_aqv = AssignmentQuestionVersion(
            assignment_question_id=new_aq.id,
            version=1,
            question_version_id=source_aqv.question_version_id,
            max_score=source_aqv.max_score,
            rubric_version=source_aqv.rubric_version,
            status="draft",
            created_by=user.id,
            published_at=None,
        )
        db.add(new_aqv)
        db.flush()
        new_aq.current_version_id = new_aqv.id
        question_count += 1
    audit(
        db,
        user.id,
        "assignment.copy",
        "assignment",
        str(copied.id),
        course.id,
        after={
            "sourceAssignmentId": str(source.id),
            "title": title,
            "questions": question_count,
            "copySchedule": copy_schedule,
        },
    )
    db.commit()
    return {
        "id": str(copied.id),
        "courseId": str(copied.course_id),
        "title": copied.title,
        "status": copied.status,
        "opensAt": iso(copied.opens_at),
        "dueAt": iso(copied.due_at),
        "scheduleVersion": copied.schedule_version,
        "questionCount": question_count,
    }


@router.get("/api/v1/teacher/assignments/{assignment_id}")
def teacher_assignment_detail(
    assignment_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    aqs = (
        db.query(AssignmentQuestion)
        .filter(AssignmentQuestion.assignment_id == assignment.id, AssignmentQuestion.status == "active")
        .order_by(AssignmentQuestion.ordinal.asc())
        .all()
    )
    questions = []
    for aq in aqs:
        aqv = current_aqv(db, aq)
        if not aqv:
            continue
        qv = db.get(QuestionVersion, aqv.question_version_id)
        q = db.get(Question, qv.question_id) if qv else None
        questions.append(
            {
                "assignmentQuestionId": str(aq.id),
                "ordinal": aq.ordinal,
                "status": aq.status,
                "title": q.title if q else "",
                "questionVersionId": str(aqv.question_version_id),
                "assignmentQuestionVersionId": str(aqv.id),
                "assignmentQuestionVersionStatus": aqv.status,
                "version": aqv.version,
                "maxScore": aqv.max_score,
                "gdbRequired": bool(qv.gdb_required) if qv else False,
            }
        )
    return {
        "id": str(assignment.id),
        "courseId": str(assignment.course_id),
        "title": assignment.title,
        "status": assignment.status,
        "opensAt": iso(assignment.opens_at),
        "dueAt": iso(assignment.due_at),
        "scheduleVersion": assignment.schedule_version,
        "questions": questions,
    }


@router.put("/api/v1/teacher/assignments/{assignment_id}/schedule")
def update_assignment_schedule(
    assignment_id: uuid.UUID,
    payload: ScheduleRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    course = db.get(Course, assignment.course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    require_course_content_editable(course)
    provided = payload.model_fields_set & {"opens_at", "due_at"}
    if not provided:
        raise HTTPException(status_code=400, detail="opensAt or dueAt is required")
    before = {"opensAt": iso(assignment.opens_at), "dueAt": iso(assignment.due_at)}
    if "opens_at" in payload.model_fields_set:
        assignment.opens_at = normalize_dt(payload.opens_at)
    if "due_at" in payload.model_fields_set:
        assignment.due_at = normalize_dt(payload.due_at)
    if assignment.opens_at and assignment.due_at and as_utc(assignment.due_at) <= as_utc(assignment.opens_at):
        raise HTTPException(status_code=400, detail="dueAt must be after opensAt")
    assignment.schedule_version += 1
    assignment.updated_at = now_utc()
    after = {"opensAt": iso(assignment.opens_at), "dueAt": iso(assignment.due_at)}
    audit(
        db,
        user.id,
        "assignment.schedule",
        "assignment",
        str(assignment.id),
        assignment.course_id,
        before=before,
        after={**after, "scheduleVersion": assignment.schedule_version, "reason": payload.reason},
    )
    db.commit()
    return {"id": str(assignment.id), **after, "scheduleVersion": assignment.schedule_version}


@router.put("/api/v1/teacher/assignments/{assignment_id}/due")
def update_assignment_due(
    assignment_id: uuid.UUID,
    payload: DueUpdateRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    schedule_payload = ScheduleRequest(dueAt=payload.due_at, reason=payload.reason)
    return update_assignment_schedule(assignment_id, schedule_payload, user, db)


@router.put("/api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}")
def update_assignment_question(
    assignment_id: uuid.UUID,
    aq_id: uuid.UUID,
    payload: AssignmentQuestionUpdateRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    course = db.get(Course, assignment.course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    require_course_content_editable(course)
    if assignment.status not in ("draft", "published"):
        raise HTTPException(status_code=409, detail="assignment is not editable")
    # Serialize with worker result commits: a run of an old version must not
    # become current after this version change, and this version change must
    # not be missed by a concurrently finishing run.
    aq = (
        db.query(AssignmentQuestion)
        .filter(AssignmentQuestion.id == aq_id)
        .with_for_update()
        .one_or_none()
    )
    if not aq or aq.assignment_id != assignment.id:
        raise HTTPException(status_code=404, detail="assignment question not found")
    if aq.status != "active":
        raise HTTPException(status_code=409, detail="assignment question is archived")
    if payload.question_version_id is None and payload.max_score is None:
        raise HTTPException(status_code=400, detail="questionVersionId or maxScore is required")
    current = current_aqv(db, aq)
    if not current:
        raise HTTPException(status_code=409, detail="assignment question has no published version")
    current_qv = db.get(QuestionVersion, current.question_version_id)
    if not current_qv:
        raise HTTPException(status_code=409, detail="current question version missing")
    new_qv = current_qv
    if payload.question_version_id is not None:
        new_qv = db.get(QuestionVersion, payload.question_version_id)
        if not new_qv:
            raise HTTPException(status_code=404, detail="question version not found")
        if new_qv.status != "published":
            raise HTTPException(status_code=409, detail="question version is not published")
        if new_qv.question_id != current_qv.question_id:
            raise HTTPException(status_code=400, detail="question version must belong to the same question")
    new_max_score = payload.max_score if payload.max_score is not None else current.max_score
    if new_qv.id == current_qv.id and new_max_score == current.max_score:
        raise HTTPException(status_code=400, detail="no effective change")
    now = now_utc()
    if assignment.status == "draft":
        current.question_version_id = new_qv.id
        current.max_score = new_max_score
        current.rubric_version = new_qv.rubric_version
        current.status = "draft"
        current.published_at = None
        invalidated = invalidate_question_sessions(db, aq.id, now)
        audit(
            db,
            user.id,
            "assignment_question.update",
            "assignment_question",
            str(aq.id),
            assignment.course_id,
            before={"questionVersionId": str(current_qv.id), "maxScore": current.max_score},
            after={
                "questionVersionId": str(new_qv.id),
                "maxScore": new_max_score,
                "version": current.version,
                "trigger": "draft_edit",
                "invalidatedSessions": invalidated,
            },
        )
        db.commit()
        return {
            "assignmentQuestionId": str(aq.id),
            "assignmentQuestionVersionId": str(current.id),
            "version": current.version,
            "questionVersionId": str(new_qv.id),
            "maxScore": new_max_score,
            "regradeBatchId": None,
            "regradeStatus": "not_applicable",
            "totalSubmissions": 0,
            "invalidatedSessions": invalidated,
        }
    max_version = (
        db.query(func.max(AssignmentQuestionVersion.version))
        .filter(AssignmentQuestionVersion.assignment_question_id == aq.id)
        .scalar()
        or 0
    )
    new_aqv = AssignmentQuestionVersion(
        assignment_question_id=aq.id,
        version=int(max_version) + 1,
        question_version_id=new_qv.id,
        max_score=new_max_score,
        rubric_version=new_qv.rubric_version,
        status="published",
        created_by=user.id,
        published_at=now,
    )
    db.add(new_aqv)
    db.flush()
    aq.current_version_id = new_aqv.id
    invalidated = invalidate_question_sessions(db, aq.id, now)
    trigger = "question_change" if new_qv.id != current_qv.id else "max_score_change"
    batch = enqueue_auto_regrade(db, user, aq, current, new_aqv, new_qv, trigger, now)
    audit(
        db,
        user.id,
        "assignment_question.update",
        "assignment_question",
        str(aq.id),
        assignment.course_id,
        before={
            "assignmentQuestionVersionId": str(current.id),
            "questionVersionId": str(current_qv.id),
            "maxScore": current.max_score,
        },
        after={
            "assignmentQuestionVersionId": str(new_aqv.id),
            "questionVersionId": str(new_qv.id),
            "maxScore": new_max_score,
            "version": new_aqv.version,
            "trigger": trigger,
            "regradeBatchId": str(batch.id),
            "invalidatedSessions": invalidated,
        },
    )
    db.commit()
    return {
        "assignmentQuestionId": str(aq.id),
        "assignmentQuestionVersionId": str(new_aqv.id),
        "version": new_aqv.version,
        "questionVersionId": str(new_qv.id),
        "maxScore": new_max_score,
        "regradeBatchId": str(batch.id),
        "regradeStatus": batch.status,
        "totalSubmissions": batch.total_submissions,
        "invalidatedSessions": invalidated,
    }


@router.get("/api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}/regrades/preview")
def preview_regrade_assignment_question(
    assignment_id: uuid.UUID,
    aq_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    aq = db.query(AssignmentQuestion).filter(
        AssignmentQuestion.id == aq_id, AssignmentQuestion.assignment_id == assignment.id
    ).first()
    if not aq:
        raise HTTPException(status_code=404, detail="assignment question not found")
    if aq.status != "active":
        raise HTTPException(status_code=409, detail="assignment question is archived")
    current = current_aqv(db, aq)
    if not current:
        raise HTTPException(status_code=409, detail="assignment question has no active version")
    current_qv = db.get(QuestionVersion, current.question_version_id)
    if not current_qv:
        raise HTTPException(status_code=409, detail="question version unavailable")
    question = db.get(Question, current_qv.question_id)
    rows = (
        db.query(Submission, User)
        .join(User, User.id == Submission.user_id)
        .filter(Submission.assignment_question_id == aq.id)
        .order_by(Submission.created_at.asc())
        .all()
    )
    distribution: dict[str, dict] = {}
    students: dict[uuid.UUID, dict] = {}
    scored = 0
    total_score = 0
    active_runs = 0
    for submission, student in rows:
        run = get_latest_run(db, submission)
        score = run.score if run is not None and run.status == "done" and run.score is not None else None
        status = run.status if run is not None else "none"
        if run is not None and run.status in {"queued", "preparing", "running"}:
            active_runs += 1
        bucket_key = str(score) if score is not None else "none"
        if bucket_key not in distribution:
            distribution[bucket_key] = {"score": score, "count": 0}
        distribution[bucket_key]["count"] += 1
        if score is not None:
            scored += 1
            total_score += score
        entry = students.setdefault(
            student.id,
            {
                "username": student.username,
                "displayName": student.display_name,
                "submissionCount": 0,
                "latestScore": None,
                "latestStatus": None,
            },
        )
        entry["submissionCount"] += 1
        entry["latestScore"] = score
        entry["latestStatus"] = status
    dist_rows = sorted(
        distribution.values(),
        key=lambda item: (item["score"] is None, -(item["score"] or 0)),
    )
    return {
        "assignmentId": str(assignment.id),
        "assignmentTitle": assignment.title,
        "assignmentQuestionId": str(aq.id),
        "questionTitle": question.title if question else "",
        "questionVersionId": str(current_qv.id),
        "questionVersion": current_qv.version,
        "maxScore": current.max_score,
        "totalSubmissions": len(rows),
        "studentCount": len(students),
        "scoredSubmissions": scored,
        "unscoredSubmissions": len(rows) - scored,
        "activeRuns": active_runs,
        "averageScore": round(total_score / scored, 2) if scored else None,
        "scoreDistribution": dist_rows,
        "students": list(students.values())[:200],
    }


@router.post("/api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}/regrades", status_code=202)
def regrade_assignment_question(
    assignment_id: uuid.UUID,
    aq_id: uuid.UUID,
    payload: QuestionRegradeRequest | None = None,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    aq = (
        db.query(AssignmentQuestion)
        .filter(AssignmentQuestion.id == aq_id, AssignmentQuestion.assignment_id == assignment.id)
        .with_for_update()
        .one_or_none()
    )
    if not aq:
        raise HTTPException(status_code=404, detail="assignment question not found")
    if aq.status != "active":
        raise HTTPException(status_code=409, detail="assignment question is archived")
    current = current_aqv(db, aq)
    if not current:
        raise HTTPException(status_code=409, detail="assignment question has no active version")
    current_qv = db.get(QuestionVersion, current.question_version_id)
    if not current_qv:
        raise HTTPException(status_code=409, detail="question version unavailable")
    reason = (payload.reason.strip() if payload and payload.reason else "") or "manual question regrade"
    now = now_utc()
    batch = enqueue_auto_regrade(
        db, user, aq, current, current, current_qv, "manual_rerun", now, dedupe=False
    )
    audit(
        db,
        user.id,
        "assignment_question.regrade",
        "assignment_question",
        str(aq.id),
        assignment.course_id,
        after={
            "assignmentId": str(assignment.id),
            "assignmentQuestionVersionId": str(current.id),
            "questionVersionId": str(current_qv.id),
            "regradeBatchId": str(batch.id),
            "totalSubmissions": batch.total_submissions,
            "reason": reason[:500],
        },
    )
    db.commit()
    return {
        "assignmentQuestionId": str(aq.id),
        "regradeBatchId": str(batch.id),
        "status": batch.status,
        "totalSubmissions": batch.total_submissions,
    }


@router.post("/api/v1/teacher/assignments/{assignment_id}/questions")
def add_assignment_question(
    assignment_id: uuid.UUID,
    payload: AssignmentQuestionAddRequest,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    course = db.get(Course, assignment.course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    require_course_content_editable(course)
    if assignment.status not in ("draft", "published"):
        raise HTTPException(status_code=409, detail="assignment is not editable")
    if payload.question_id is None and payload.question_version_id is None:
        raise HTTPException(status_code=400, detail="questionId or questionVersionId is required")
    if payload.question_version_id is not None:
        qv = db.get(QuestionVersion, payload.question_version_id)
        if not qv:
            raise HTTPException(status_code=404, detail="question version not found")
        if qv.status != "published":
            raise HTTPException(status_code=409, detail="question version is not published")
        if payload.question_id is not None and qv.question_id != payload.question_id:
            raise HTTPException(status_code=400, detail="questionId does not match questionVersionId")
    else:
        qv = (
            db.query(QuestionVersion)
            .filter(
                QuestionVersion.question_id == payload.question_id,
                QuestionVersion.status == "published",
            )
            .order_by(QuestionVersion.version.desc())
            .first()
        )
        if not qv:
            raise HTTPException(status_code=409, detail="question has no published version")
    for existing_aq in (
        db.query(AssignmentQuestion)
        .filter(AssignmentQuestion.assignment_id == assignment.id, AssignmentQuestion.status == "active")
        .all()
    ):
        existing_aqv = current_aqv(db, existing_aq)
        if not existing_aqv:
            continue
        existing_qv = db.get(QuestionVersion, existing_aqv.question_version_id)
        if existing_qv and existing_qv.question_id == qv.question_id:
            raise HTTPException(status_code=409, detail="question is already in the assignment")
    max_score = payload.max_score if payload.max_score is not None else qv.max_score
    now = now_utc()
    max_ordinal = (
        db.query(func.max(AssignmentQuestion.ordinal))
        .filter(AssignmentQuestion.assignment_id == assignment.id)
        .scalar()
    )
    aq = AssignmentQuestion(
        assignment_id=assignment.id,
        ordinal=int(max_ordinal) + 1 if max_ordinal is not None else 0,
        status="active",
    )
    db.add(aq)
    db.flush()
    aqv = AssignmentQuestionVersion(
        assignment_question_id=aq.id,
        version=1,
        question_version_id=qv.id,
        max_score=max_score,
        rubric_version=qv.rubric_version,
        status="published" if assignment.status == "published" else "draft",
        created_by=user.id,
        published_at=now if assignment.status == "published" else None,
    )
    db.add(aqv)
    db.flush()
    aq.current_version_id = aqv.id
    assignment.updated_at = now
    audit(
        db,
        user.id,
        "assignment_question.add",
        "assignment_question",
        str(aq.id),
        assignment.course_id,
        after={
            "assignmentId": str(assignment.id),
            "questionVersionId": str(qv.id),
            "maxScore": max_score,
            "ordinal": aq.ordinal,
            "assignmentQuestionVersionId": str(aqv.id),
        },
    )
    db.commit()
    return {
        "assignmentQuestionId": str(aq.id),
        "assignmentQuestionVersionId": str(aqv.id),
        "assignmentId": str(assignment.id),
        "ordinal": aq.ordinal,
        "questionVersionId": str(qv.id),
        "maxScore": max_score,
        "status": aqv.status,
    }


@router.delete("/api/v1/teacher/assignments/{assignment_id}/questions/{aq_id}")
def archive_assignment_question(
    assignment_id: uuid.UUID,
    aq_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    course = db.get(Course, assignment.course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    require_course_content_editable(course)
    aq = db.get(AssignmentQuestion, aq_id)
    if not aq or aq.assignment_id != assignment.id:
        raise HTTPException(status_code=404, detail="assignment question not found")
    if aq.status == "archived":
        return {"ok": True, "assignmentQuestionId": str(aq.id), "status": "archived"}
    now = now_utc()
    aq.status = "archived"
    assignment.updated_at = now
    invalidated = invalidate_question_sessions(db, aq.id, now)
    audit(
        db,
        user.id,
        "assignment_question.archive",
        "assignment_question",
        str(aq.id),
        assignment.course_id,
        after={"assignmentId": str(assignment.id), "invalidatedSessions": invalidated},
    )
    db.commit()
    return {"ok": True, "assignmentQuestionId": str(aq.id), "status": "archived", "invalidatedSessions": invalidated}


@router.post("/api/v1/teacher/assignments/{assignment_id}/publish")
def publish_assignment(
    assignment_id: uuid.UUID,
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="assignment not found")
    course = db.get(Course, assignment.course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    require_course_content_editable(course)
    if assignment.status == "published":
        return teacher_assignment_detail(assignment_id, user, db)
    if assignment.status != "draft":
        raise HTTPException(status_code=409, detail="assignment cannot be published")
    active_aqs = (
        db.query(AssignmentQuestion)
        .filter(AssignmentQuestion.assignment_id == assignment.id, AssignmentQuestion.status == "active")
        .all()
    )
    if not active_aqs:
        raise HTTPException(status_code=409, detail="assignment has no active questions")
    now = now_utc()
    for aq in active_aqs:
        aqv = current_aqv(db, aq)
        if aqv is None:
            raise HTTPException(status_code=409, detail="assignment question has no version")
        if aqv.status == "draft":
            aqv.status = "published"
            aqv.published_at = now
    assignment.status = "published"
    assignment.updated_at = now
    audit(
        db,
        user.id,
        "assignment.publish",
        "assignment",
        str(assignment.id),
        assignment.course_id,
        after={"questions": len(active_aqs)},
    )
    db.commit()
    return teacher_assignment_detail(assignment_id, user, db)
