"""HTTP routes for platform administration (users, roles, profiles, settings, nodes)."""

import secrets
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...env_profiles import active_profile_map, validate_image_ref
from ...models import (
    Assignment,
    AssignmentQuestion,
    Course,
    Enrollment,
    EnvironmentProfile,
    GradeRun,
    LabSession,
    PlatformSetting,
    Question,
    QuestionVersion,
    Role,
    SnapshotBlob,
    Submission,
    User,
)
from ...security import (
    current_role_set,
    get_db,
    hash_password,
    require_roles,
)
from ...services.node_scheduler import set_node_fence
from ...shared.audit import audit
from ...shared.db_errors import is_unique_violation
from ...shared.time import iso, now_utc
from ..auth.service import bump_session_epoch, revoke_all_auth_sessions, revoke_all_refresh_tokens
from ..courses.roster import (
    import_roster_bytes,
    lock_course_for_roster,
    roster_template_response,
)
from ..sessions.constants import LIVE_SESSION_STATES
from ..sessions.service import terminate_user_sessions
from .schemas import (
    AdminUserCreateRequest,
    AdminUserUpdateRequest,
    EnvProfileCreateRequest,
    NodeFenceRequest,
    PlatformSettingsRequest,
)
from .service import (
    _active_admin_count,
    _admin_user_view,
    _configured_node_ids,
    _env_profile_view,
    _node_health_view,
    _platform_settings_view,
    _replace_user_roles,
    _role_codes,
    lock_admin_role,
)

router = APIRouter()


@router.get("/api/v1/admin/users")
def admin_list_users(actor: User = Depends(require_roles("admin")), db: Session = Depends(get_db)) -> list[dict]:
    users = db.query(User).order_by(User.username.asc()).all()
    return [_admin_user_view(db, user) for user in users]


@router.get("/api/v1/admin/users/import/template")
def admin_users_import_template(
    actor: User = Depends(require_roles("admin")),
) -> Response:
    return roster_template_response()


@router.post("/api/v1/admin/users/import")
async def admin_import_users(
    file: UploadFile = File(...),
    mode: str = Form(default="safe"),
    courseId: str | None = Form(default=None),
    actor: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    if mode not in {"safe", "update_profile"}:
        raise HTTPException(status_code=400, detail="mode must be safe or update_profile")
    course = None
    if courseId:
        try:
            course_uuid = uuid.UUID(courseId)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid courseId") from exc
        course = lock_course_for_roster(db, course_uuid)
    raw = await file.read()
    return import_roster_bytes(
        db,
        actor=actor,
        course=course,
        raw=raw,
        mode=mode,
        audit_scope="users",
    )


@router.post("/api/v1/admin/users", status_code=201)
def admin_create_user(
    payload: AdminUserCreateRequest,
    actor: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    username = payload.username.strip()
    display_name = payload.display_name.strip()
    if not username:
        raise HTTPException(status_code=400, detail="username is required")
    if not display_name:
        raise HTTPException(status_code=400, detail="displayName is required")
    if db.query(User).filter(User.username == username).first():
        raise HTTPException(status_code=409, detail="username already exists")
    codes = set(payload.roles)
    if not codes:
        raise HTTPException(status_code=400, detail="at least one role is required")
    if codes - _role_codes(db):
        raise HTTPException(status_code=400, detail="unknown role")
    generated = payload.password is None
    raw_password = payload.password or secrets.token_urlsafe(12)
    user = User(
        username=username,
        display_name=display_name,
        password_hash=hash_password(raw_password),
        must_change_password=True,
        is_active=True,
    )
    if "admin" in codes:
        lock_admin_role(db)
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        # The pre-check above handles the common case; the unique constraint
        # remains the source of truth when two admins submit the same username
        # concurrently.
        db.rollback()
        if is_unique_violation(exc):
            raise HTTPException(status_code=409, detail="username already exists") from exc
        raise
    _replace_user_roles(db, user, codes)
    audit(
        db,
        actor.id,
        "user.create",
        "user",
        str(user.id),
        after={"username": username, "roles": sorted(codes)},
    )
    db.commit()
    result = _admin_user_view(db, user)
    if generated:
        result["temporaryPassword"] = raw_password
    return result


@router.patch("/api/v1/admin/users/{user_id}")
def admin_update_user(
    user_id: uuid.UUID,
    payload: AdminUserUpdateRequest,
    actor: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    target = db.query(User).filter(User.id == user_id).with_for_update().first()
    if target is None:
        raise HTTPException(status_code=404, detail="user not found")
    before = _admin_user_view(db, target)
    if payload.display_name is not None and not payload.display_name.strip():
        raise HTTPException(status_code=400, detail="displayName is required")
    new_roles = set(payload.roles) if payload.roles is not None else set(before["roles"])
    if payload.roles is not None:
        if not new_roles:
            raise HTTPException(status_code=400, detail="at least one role is required")
        if new_roles - _role_codes(db):
            raise HTTPException(status_code=400, detail="unknown role")
    new_active = target.is_active if payload.is_active is None else payload.is_active
    if target.id == actor.id and not new_active:
        raise HTTPException(status_code=400, detail="cannot deactivate your own account")
    if "admin" in before["roles"] or "admin" in new_roles:
        lock_admin_role(db)
    removes_teacher = "teacher" in before["roles"] and "teacher" not in new_roles
    if removes_teacher:
        teacher_enrollment = (
            db.query(Enrollment.id)
            .filter(
                Enrollment.user_id == target.id,
                Enrollment.role == "teacher",
            )
            .first()
        )
        if teacher_enrollment is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "cannot remove the teacher role while the user is assigned as "
                    "a course teacher; remove all course teacher assignments first"
                ),
            )
    loses_admin = "admin" in before["roles"] and "admin" not in new_roles
    deactivates_admin = "admin" in before["roles"] and before["isActive"] and not new_active
    if (loses_admin or deactivates_admin) and target.is_active and _active_admin_count(db) <= 1:
        raise HTTPException(status_code=400, detail="at least one active administrator is required")
    role_change = new_roles != set(before["roles"])
    active_change = new_active != target.is_active
    if payload.display_name is not None:
        target.display_name = payload.display_name.strip()
    target.is_active = new_active
    target.updated_at = now_utc()
    if payload.roles is not None:
        _replace_user_roles(db, target, new_roles)
    if role_change or (active_change and not new_active):
        revoke_all_refresh_tokens(db, target.id)
        revoke_all_auth_sessions(db, target.id)
        terminate_user_sessions(db, target.id)
        bump_session_epoch(target)
    after = _admin_user_view(db, target)
    audit(
        db,
        actor.id,
        "user.update",
        "user",
        str(target.id),
        before=before,
        after=after,
    )
    db.commit()
    return after


@router.get("/api/v1/admin/roles")
def admin_list_roles(actor: User = Depends(require_roles("admin")), db: Session = Depends(get_db)) -> list[dict]:
    return [
        {"id": str(role.id), "code": role.code, "name": role.name}
        for role in db.query(Role).order_by(Role.code.asc()).all()
    ]


@router.get("/api/v1/admin/env-profiles")
def admin_list_env_profiles(
    actor: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    profiles = (
        db.query(EnvironmentProfile)
        .order_by(EnvironmentProfile.code.asc(), EnvironmentProfile.version.desc())
        .all()
    )
    return [_env_profile_view(profile) for profile in profiles]


@router.get("/api/v1/env-profiles")
def list_env_profiles(
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> list[dict]:
    profiles = sorted(active_profile_map(db).values(), key=lambda item: item.code)
    return [_env_profile_view(profile) for profile in profiles]


@router.post("/api/v1/admin/env-profiles", status_code=201)
def admin_create_env_profile(
    payload: EnvProfileCreateRequest,
    actor: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    try:
        terminal_image = validate_image_ref(payload.terminal_image, "terminalImage")
        ide_image = validate_image_ref(payload.ide_image, "ideImage")
        toolchain_image = validate_image_ref(payload.toolchain_image, "toolchainImage")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    max_version = (
        db.query(func.max(EnvironmentProfile.version))
        .filter(EnvironmentProfile.code == payload.code)
        .scalar()
        or 0
    )
    now = now_utc()
    db.query(EnvironmentProfile).filter(
        EnvironmentProfile.code == payload.code,
        EnvironmentProfile.status == "active",
    ).update({EnvironmentProfile.status: "archived", EnvironmentProfile.updated_at: now}, synchronize_session=False)
    profile = EnvironmentProfile(
        code=payload.code,
        version=int(max_version) + 1,
        name=payload.name.strip(),
        description=payload.description.strip(),
        terminal_image=terminal_image,
        ide_image=ide_image,
        toolchain_image=toolchain_image,
        status="active",
        created_by=actor.id,
        updated_at=now,
    )
    db.add(profile)
    db.flush()
    audit(
        db,
        actor.id,
        "env_profile.create",
        "environment_profile",
        str(profile.id),
        after={"code": profile.code, "version": profile.version, "images": {
            "terminal": terminal_image,
            "ide": ide_image,
            "toolchain": toolchain_image,
        }},
    )
    db.commit()
    return _env_profile_view(profile)


@router.post("/api/v1/admin/env-profiles/{profile_id}/archive")
def admin_archive_env_profile(
    profile_id: uuid.UUID,
    actor: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    profile = db.get(EnvironmentProfile, profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="environment profile not found")
    if profile.status != "archived":
        profile.status = "archived"
        profile.updated_at = now_utc()
        audit(
            db,
            actor.id,
            "env_profile.archive",
            "environment_profile",
            str(profile.id),
            after={"code": profile.code, "version": profile.version},
        )
        db.commit()
    return _env_profile_view(profile)


@router.get("/api/v1/admin/settings")
def admin_get_settings(
    actor: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    return {"settings": _platform_settings_view(db)}


@router.put("/api/v1/admin/settings")
def admin_update_settings(
    payload: PlatformSettingsRequest,
    actor: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    import re

    existing = {row.key: row for row in db.query(PlatformSetting).all()}
    now = now_utc()
    changed: list[str] = []
    for key, value in payload.settings.items():
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,127}", key):
            raise HTTPException(status_code=400, detail="invalid setting key")
        row = existing.get(key)
        if value is None:
            if row is not None:
                db.delete(row)
                changed.append(key)
            continue
        if row is None:
            db.add(PlatformSetting(key=key, value=value, updated_by=actor.id, updated_at=now))
        else:
            row.value = value
            row.updated_by = actor.id
            row.updated_at = now
        changed.append(key)
    audit(
        db,
        actor.id,
        "platform_settings.update",
        "platform_settings",
        "platform",
        after={"keys": sorted(set(changed))},
    )
    db.commit()
    return {"settings": _platform_settings_view(db)}


@router.get("/api/v1/admin/nodes")
def admin_nodes(
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    return {"nodes": [_node_health_view(db, node_id) for node_id in _configured_node_ids()]}


@router.get("/api/v1/admin/overview")
def admin_overview(
    user: User = Depends(require_roles("teacher", "admin")),
    db: Session = Depends(get_db),
) -> dict:
    roles = current_role_set(db, user.id)
    is_admin = "admin" in roles
    now = now_utc()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    def count(model, *filters) -> int:
        query = db.query(func.count(model.id))
        if filters:
            query = query.filter(*filters)
        return int(query.scalar() or 0)

    grade_runs = {
        key: 0
        for key in ("queued", "preparing", "running", "done", "error", "timeout", "cancelled")
    }
    for status_value, value in (
        db.query(GradeRun.status, func.count(GradeRun.id))
        .group_by(GradeRun.status)
        .all()
    ):
        grade_runs[str(status_value)] = int(value)

    recent_experiments = []
    recent_rows = (
        db.query(Assignment, Course)
        .join(Course, Course.id == Assignment.course_id)
        .order_by(Assignment.created_at.desc(), Assignment.id.desc())
        .limit(5)
        .all()
    )
    for assignment, course in recent_rows:
        recent_experiments.append(
            {
                "id": str(assignment.id),
                "title": assignment.title,
                "courseCode": course.code,
                "courseTitle": course.title,
                "status": assignment.status,
                "opensAt": iso(assignment.opens_at),
                "dueAt": iso(assignment.due_at),
                "questions": count(
                    AssignmentQuestion,
                    AssignmentQuestion.assignment_id == assignment.id,
                    AssignmentQuestion.status == "active",
                ),
            }
        )

    snapshot_bytes = db.query(func.coalesce(func.sum(SnapshotBlob.size), 0)).scalar() or 0
    return {
        "stats": {
            "users": {
                "total": count(User),
                "active": count(User, User.is_active.is_(True)),
            },
            "courses": count(Course),
            "questions": {
                "total": count(Question),
                "publishedVersions": count(QuestionVersion, QuestionVersion.status == "published"),
                "draftVersions": count(QuestionVersion, QuestionVersion.status == "draft"),
            },
            "experiments": {
                "total": count(Assignment),
                "draft": count(Assignment, Assignment.status == "draft"),
                "published": count(Assignment, Assignment.status == "published"),
            },
            "submissions": {
                "total": count(Submission),
                "today": count(Submission, Submission.created_at >= day_start),
            },
            "gradeRuns": grade_runs,
            "sessions": {
                "active": count(LabSession, LabSession.status.in_(LIVE_SESSION_STATES)),
                "ideActive": count(
                    LabSession,
                    LabSession.status.in_(LIVE_SESSION_STATES),
                    LabSession.mode == "ide",
                ),
            },
            "storage": {
                "snapshots": count(SnapshotBlob),
                "snapshotBytes": int(snapshot_bytes),
            },
        },
        "recentExperiments": recent_experiments,
        "nodes": [_node_health_view(db, node_id) for node_id in _configured_node_ids()] if is_admin else [],
    }


@router.post("/api/v1/teacher/nodes/{node_id}/fence")
def fence_node(
    node_id: str,
    payload: NodeFenceRequest,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    return set_node_fence(db, node_id.upper(), True, payload.reason, user)


@router.post("/api/v1/teacher/nodes/{node_id}/unfence")
def unfence_node(
    node_id: str,
    payload: NodeFenceRequest,
    user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict:
    return set_node_fence(db, node_id.upper(), False, payload.reason, user)
