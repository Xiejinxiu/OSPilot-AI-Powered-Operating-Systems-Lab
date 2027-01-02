import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Role(Base):
    __tablename__ = "roles"
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = Column(String(32), nullable=False, unique=True)
    name = Column(String(64), nullable=False)


class User(Base):
    __tablename__ = "users"
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    username = Column(String(128), nullable=False, unique=True)
    password_hash = Column(Text, nullable=False)
    display_name = Column(String(128), nullable=False)
    must_change_password = Column(Boolean, nullable=False, default=False, server_default="false")
    is_active = Column(Boolean, nullable=False, default=True, server_default="true")
    failed_login_count = Column(Integer, nullable=False, default=0, server_default="0")
    locked_until = Column(DateTime(timezone=True), nullable=True)
    # Incremented on logout / password change / refresh-token reuse. Terminal
    # cookies carry this value so those events revoke existing terminals too.
    session_epoch = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class UserRole(Base):
    __tablename__ = "user_roles"
    user_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role_id = Column(PGUUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class Course(Base):
    __tablename__ = "courses"
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = Column(String(64), nullable=False, unique=True)
    title = Column(String(256), nullable=False)
    term = Column(String(64), nullable=False, default="2026-2027-1")
    status = Column(String(32), nullable=False, default="active")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class Enrollment(Base):
    __tablename__ = "enrollments"
    __table_args__ = (UniqueConstraint("course_id", "user_id", name="uq_enrollment_course_user"),)
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    course_id = Column(PGUUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role = Column(String(16), nullable=False, default="student")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class CourseInvite(Base):
    """A shareable link that lets existing student accounts join a course."""

    __tablename__ = "course_invites"
    __table_args__ = (
        Index("ix_course_invites_course_created", "course_id", "created_at"),
        UniqueConstraint("token_hash", name="uq_course_invites_token_hash"),
    )
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    course_id = Column(PGUUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False)
    token_hash = Column(String(64), nullable=False)
    created_by = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    max_uses = Column(Integer, nullable=False, default=100, server_default="100")
    used_count = Column(Integer, nullable=False, default=0, server_default="0")
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    revoked_by = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class CourseInviteUse(Base):
    __tablename__ = "course_invite_uses"
    __table_args__ = (
        UniqueConstraint("invite_id", "user_id", name="uq_course_invite_use_invite_user"),
        Index("ix_course_invite_uses_user", "user_id"),
    )
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    invite_id = Column(PGUUID(as_uuid=True), ForeignKey("course_invites.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(128), nullable=False, unique=True)
    parent_id = Column(PGUUID(as_uuid=True), ForeignKey("refresh_tokens.id", ondelete="SET NULL"), nullable=True)
    # Rotation successor.  Concurrent requests that present the same parent
    # token within a short grace window can be resolved idempotently to this
    # child instead of being mistaken for token theft.
    replaced_by_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "refresh_tokens.id",
            name="fk_refresh_token_replaced_by",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    jti = Column(String(64), nullable=False, unique=True, index=True)
    refresh_token_id = Column(
        PGUUID(as_uuid=True), ForeignKey("refresh_tokens.id", ondelete="SET NULL"), nullable=True, index=True
    )
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class NodeFence(Base):
    __tablename__ = "node_fences"
    node_id = Column(String(32), primary_key=True)
    fenced = Column(Boolean, nullable=False, default=False, server_default="false")
    # Monotonic node-isolation epoch.  Bumped in the same transaction as a
    # successful fence; never reset by unfence so pre-fence work cannot become
    # valid again.
    generation = Column(BigInteger, nullable=False, default=0, server_default="0")
    reason = Column(String(512), nullable=True)
    updated_by = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class QuestionCategory(Base):
    __tablename__ = "question_categories"
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = Column(String(64), nullable=False, unique=True)
    name = Column(String(128), nullable=False)
    parent_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey("question_categories.id", ondelete="SET NULL"),
        nullable=True,
    )
    sort_order = Column(Integer, nullable=False, default=0, server_default="0")


class QuestionTag(Base):
    __tablename__ = "question_tags"
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = Column(String(64), nullable=False, unique=True)
    name = Column(String(128), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class QuestionTagLink(Base):
    __tablename__ = "question_tag_links"
    question_id = Column(PGUUID(as_uuid=True), ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True)
    tag_id = Column(PGUUID(as_uuid=True), ForeignKey("question_tags.id", ondelete="CASCADE"), primary_key=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class Question(Base):
    __tablename__ = "questions"
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug = Column(String(64), nullable=False, unique=True)
    title = Column(String(256), nullable=False)
    category_id = Column(PGUUID(as_uuid=True), ForeignKey("question_categories.id"), nullable=False)
    status = Column(String(32), nullable=False, default="draft")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class QuestionVersion(Base):
    __tablename__ = "question_versions"
    __table_args__ = (UniqueConstraint("question_id", "version", name="uq_question_version"),)
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    question_id = Column(PGUUID(as_uuid=True), ForeignKey("questions.id", ondelete="CASCADE"), nullable=False)
    version = Column(Integer, nullable=False)
    title = Column(String(256), nullable=True)
    content_hash = Column(String(128), nullable=False)
    max_score = Column(Integer, nullable=False, default=100)
    rubric = Column(JSONB, nullable=False, default=dict)
    rubric_version = Column(String(32), nullable=False, default="r1")
    env_profile = Column(String(64), nullable=False, default="cpp-toolchain")
    env_profile_snapshot = Column(JSONB, nullable=True)
    gdb_required = Column(Boolean, nullable=False, default=False, server_default="false")
    status = Column(String(32), nullable=False, default="published")
    package_path = Column(String(512), nullable=False, default="")
    golden_result = Column(JSONB, nullable=True)
    golden_at = Column(DateTime(timezone=True), nullable=True)
    published_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class QuestionCase(Base):
    __tablename__ = "question_cases"
    __table_args__ = (UniqueConstraint("question_version_id", "test_id", name="uq_question_case"),)
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    question_version_id = Column(PGUUID(as_uuid=True), ForeignKey("question_versions.id", ondelete="CASCADE"), nullable=False)
    test_id = Column(String(128), nullable=False)
    kind = Column(String(16), nullable=False)
    points = Column(Integer, nullable=False, default=0)
    layer = Column(String(4), nullable=False, default="L0")
    validator = Column(String(32), nullable=False, default="stdout")
    config = Column(JSONB, nullable=False, default=dict)
    input_key = Column(String(512), nullable=True)
    expected_key = Column(String(512), nullable=True)
    ordinal = Column(Integer, nullable=False, default=0)
    timeout_ms = Column(Integer, nullable=False, default=5000)
    dependencies = Column(JSONB, nullable=False, default=list)


class Assignment(Base):
    __tablename__ = "assignments"
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    course_id = Column(PGUUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(256), nullable=False)
    status = Column(String(32), nullable=False, default="draft")
    opens_at = Column(DateTime(timezone=True), nullable=True)
    due_at = Column(DateTime(timezone=True), nullable=True)
    schedule_version = Column(Integer, nullable=False, default=1)
    created_by = Column(PGUUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class AssignmentQuestion(Base):
    __tablename__ = "assignment_questions"
    __table_args__ = (UniqueConstraint("assignment_id", "ordinal", name="uq_assignment_ordinal"),)
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    assignment_id = Column(PGUUID(as_uuid=True), ForeignKey("assignments.id", ondelete="CASCADE"), nullable=False)
    ordinal = Column(Integer, nullable=False, default=0)
    status = Column(String(16), nullable=False, default="active")
    current_version_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "assignment_question_versions.id",
            name="fk_aq_current_version",
            use_alter=True,
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class AssignmentQuestionVersion(Base):
    __tablename__ = "assignment_question_versions"
    __table_args__ = (UniqueConstraint("assignment_question_id", "version", name="uq_aq_version"),)
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    assignment_question_id = Column(PGUUID(as_uuid=True), ForeignKey("assignment_questions.id", ondelete="CASCADE"), nullable=False)
    version = Column(Integer, nullable=False, default=1)
    question_version_id = Column(PGUUID(as_uuid=True), ForeignKey("question_versions.id"), nullable=False)
    max_score = Column(Integer, nullable=False, default=100)
    rubric_version = Column(String(32), nullable=False, default="r1")
    status = Column(String(16), nullable=False, default="published")
    created_by = Column(PGUUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    published_at = Column(DateTime(timezone=True), nullable=True)


class RegradeBatch(Base):
    __tablename__ = "regrade_batches"
    __table_args__ = (
        Index("ix_regrade_batches_aq_target", "assignment_question_id", "to_assignment_question_version_id"),
    )
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    assignment_question_id = Column(PGUUID(as_uuid=True), ForeignKey("assignment_questions.id"), nullable=False)
    from_assignment_question_version_id = Column(PGUUID(as_uuid=True), nullable=True)
    to_assignment_question_version_id = Column(PGUUID(as_uuid=True), ForeignKey("assignment_question_versions.id"), nullable=False)
    trigger = Column(String(32), nullable=False, default="question_change")
    status = Column(String(32), nullable=False, default="queued")
    total_submissions = Column(Integer, nullable=False, default=0)
    completed = Column(Integer, nullable=False, default=0)
    failed = Column(Integer, nullable=False, default=0)
    created_by = Column(PGUUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (UniqueConstraint("user_id", "assignment_question_id", name="uq_workspace_user_aq"),)
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    course_id = Column(PGUUID(as_uuid=True), ForeignKey("courses.id"), nullable=False)
    node_id = Column(String(32), nullable=False, default="A", server_default="A")
    assignment_question_id = Column(PGUUID(as_uuid=True), ForeignKey("assignment_questions.id"), nullable=False)
    quota_bytes = Column(Integer, nullable=False, default=1024 * 1024 * 1024)
    used_bytes = Column(Integer, nullable=False, default=0)
    status = Column(String(16), nullable=False, default="active")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class LabSession(Base):
    __tablename__ = "lab_sessions"
    __table_args__ = (
        Index("ix_lab_sessions_user_aq_status", "user_id", "assignment_question_id", "status"),
        Index(
            "uq_lab_sessions_active_user_aq",
            "user_id",
            "assignment_question_id",
            unique=True,
            postgresql_where=text("status IN ('creating', 'ready', 'idle', 'stopped')"),
        ),
    )
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    course_id = Column(PGUUID(as_uuid=True), ForeignKey("courses.id"), nullable=False)
    assignment_id = Column(PGUUID(as_uuid=True), ForeignKey("assignments.id"), nullable=False)
    assignment_question_id = Column(PGUUID(as_uuid=True), ForeignKey("assignment_questions.id"), nullable=False)
    assignment_question_version_id = Column(PGUUID(as_uuid=True), ForeignKey("assignment_question_versions.id"), nullable=False)
    question_version_id = Column(PGUUID(as_uuid=True), ForeignKey("question_versions.id"), nullable=False)
    workspace_id = Column(PGUUID(as_uuid=True), ForeignKey("workspaces.id"), nullable=False)
    generation = Column(Integer, nullable=False, default=1)
    params_seed = Column(String(128), nullable=False, default="seed")
    mode = Column(String(16), nullable=False, default="terminal")
    gdb_enabled = Column(Boolean, nullable=False, default=False, server_default="false")
    status = Column(String(16), nullable=False, default="creating")
    node_id = Column(String(128), nullable=False, default="A")
    terminal_ticket_hash = Column(String(128), nullable=True)
    terminal_ticket_expires_at = Column(DateTime(timezone=True), nullable=True)
    terminal_ticket_consumed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class SandboxInstance(Base):
    __tablename__ = "sandbox_instances"
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(PGUUID(as_uuid=True), ForeignKey("lab_sessions.id", ondelete="CASCADE"), nullable=False)
    generation = Column(Integer, nullable=False, default=1)
    node_id = Column(String(128), nullable=False, default="A")
    container_id = Column(String(128), nullable=False, default="")
    host_port = Column(Integer, nullable=True)
    profile_digest = Column(String(128), nullable=False, default="")
    mode = Column(String(16), nullable=True)
    gdb_enabled = Column(Boolean, nullable=False, default=False, server_default="false")
    status = Column(String(32), nullable=False, default="creating")
    health = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class SessionProcess(Base):
    """Bounded compile/process interaction data; never a grading fact."""

    __tablename__ = "session_processes"
    __table_args__ = (Index("ix_session_processes_session_created", "session_id", "created_at"),)
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(PGUUID(as_uuid=True), ForeignKey("lab_sessions.id", ondelete="CASCADE"), nullable=False)
    generation = Column(Integer, nullable=False, default=0)
    kind = Column(String(32), nullable=False, default="compile")
    command = Column(JSONB, nullable=False, default=list)
    exit_code = Column(Integer, nullable=True)
    stdout = Column(Text, nullable=False, default="")
    stderr = Column(Text, nullable=False, default="")
    timed_out = Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class ActionLock(Base):
    """Short-lived server-side mutex for workbench actions (run/compile)."""

    __tablename__ = "action_locks"
    scope_key = Column(String(160), primary_key=True)
    token = Column(String(64), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class SnapshotBlob(Base):
    __tablename__ = "snapshot_blobs"
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sha256 = Column(String(64), nullable=False, unique=True)
    storage_key = Column(String(512), nullable=False)
    reliable_key = Column(String(512), nullable=True)
    size = Column(Integer, nullable=False, default=0)
    manifest = Column(JSONB, nullable=False, default=dict)
    reliable_status = Column(String(32), nullable=False, default="pending")
    ref_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class WorkspaceSnapshot(Base):
    __tablename__ = "workspace_snapshots"
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id = Column(PGUUID(as_uuid=True), ForeignKey("workspaces.id"), nullable=False)
    user_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    assignment_question_id = Column(PGUUID(as_uuid=True), ForeignKey("assignment_questions.id"), nullable=False)
    blob_id = Column(PGUUID(as_uuid=True), ForeignKey("snapshot_blobs.id"), nullable=False)
    generation = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class Submission(Base):
    __tablename__ = "submissions"
    __table_args__ = (
        UniqueConstraint("user_id", "assignment_question_id", "idempotency_key", name="uq_submission_idempotency"),
        UniqueConstraint("assignment_question_id", "user_id", "attempt_no", name="uq_submission_attempt"),
    )
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    course_id = Column(PGUUID(as_uuid=True), ForeignKey("courses.id"), nullable=False)
    node_id = Column(String(32), nullable=False, default="A", server_default="A")
    assignment_id = Column(PGUUID(as_uuid=True), ForeignKey("assignments.id"), nullable=False)
    assignment_question_id = Column(PGUUID(as_uuid=True), ForeignKey("assignment_questions.id"), nullable=False)
    assignment_question_version_id = Column(PGUUID(as_uuid=True), ForeignKey("assignment_question_versions.id"), nullable=False)
    question_version_id = Column(PGUUID(as_uuid=True), ForeignKey("question_versions.id"), nullable=False)
    snapshot_id = Column(PGUUID(as_uuid=True), ForeignKey("workspace_snapshots.id"), nullable=False)
    attempt_no = Column(Integer, nullable=False)
    idempotency_key = Column(String(128), nullable=False)
    request_fingerprint = Column(String(128), nullable=False)
    due_at_snapshot = Column(DateTime(timezone=True), nullable=True)
    current_grade_run_id = Column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "grade_runs.id",
            name="fk_submission_current_grade_run",
            use_alter=True,
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class GradeRun(Base):
    __tablename__ = "grade_runs"
    __table_args__ = (
        Index("ix_grade_runs_status_queued", "status", "queued_at"),
        Index("ix_grade_runs_node_status", "node_id", "status"),
    )
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    submission_id = Column(PGUUID(as_uuid=True), ForeignKey("submissions.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(16), nullable=False, default="initial")
    status = Column(String(16), nullable=False, default="queued")
    worker_id = Column(String(128), nullable=True)
    node_id = Column(String(64), nullable=True)
    # Node fence generation captured when this run was claimed.  NULL means a
    # legacy/pre-migration row with unknown validity; it must never be treated
    # as the current node generation.
    node_generation = Column(BigInteger, nullable=True)
    lease_token = Column(String(128), nullable=True)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    assignment_question_version_id = Column(PGUUID(as_uuid=True), ForeignKey("assignment_question_versions.id"), nullable=False)
    question_version_id = Column(PGUUID(as_uuid=True), ForeignKey("question_versions.id"), nullable=False)
    rubric_version = Column(String(32), nullable=False, default="r1")
    rubric_snapshot = Column(JSONB, nullable=False, default=dict)
    regrade_batch_id = Column(PGUUID(as_uuid=True), ForeignKey("regrade_batches.id"), nullable=True)
    params_seed = Column(String(128), nullable=False, default="seed")
    image_digest = Column(String(128), nullable=False, default="")
    result_schema = Column(String(32), nullable=False, default="2.0")
    score = Column(Integer, nullable=True)
    max_score = Column(Integer, nullable=False, default=100)
    by_layer = Column(JSONB, nullable=True)
    error_code = Column(String(64), nullable=True)
    superseded_by = Column(
        PGUUID(as_uuid=True),
        ForeignKey("grade_runs.id", name="fk_grade_run_superseded_by", ondelete="SET NULL"),
        nullable=True,
    )
    queued_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)


class TestResult(Base):
    __tablename__ = "test_results"
    __table_args__ = (UniqueConstraint("grade_run_id", "test_id", name="uq_test_result"),)
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    grade_run_id = Column(PGUUID(as_uuid=True), ForeignKey("grade_runs.id", ondelete="CASCADE"), nullable=False)
    test_id = Column(String(128), nullable=False)
    kind = Column(String(16), nullable=False, default="validation")
    layer = Column(String(4), nullable=False, default="L0")
    status = Column(String(16), nullable=False)
    points = Column(Integer, nullable=False, default=0)
    max_points = Column(Integer, nullable=False, default=0)
    message = Column(Text, nullable=True)
    detail = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class GradeEvent(Base):
    __tablename__ = "grade_events"
    __table_args__ = (UniqueConstraint("grade_run_id", "seq", name="uq_grade_event"),)
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    grade_run_id = Column(PGUUID(as_uuid=True), ForeignKey("grade_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    seq = Column(Integer, nullable=False)
    type = Column(String(32), nullable=False)
    student_payload = Column(JSONB, nullable=False, default=dict)
    teacher_payload = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class GradeAdjustment(Base):
    __tablename__ = "grade_adjustments"
    __table_args__ = (
        Index("ix_grade_adjustments_course_user_created", "course_id", "user_id", "created_at"),
    )
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    course_id = Column(PGUUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    actor_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    auto_total = Column(Integer, nullable=False)
    adjustment_total = Column(Integer, nullable=False, default=0)
    course_max = Column(Integer, nullable=False, default=0)
    delta = Column(Integer, nullable=False)
    final_total = Column(Integer, nullable=False)
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class Appeal(Base):
    __tablename__ = "appeals"
    __table_args__ = (
        Index("ix_appeals_status_created", "status", "created_at"),
        Index("ix_appeals_submission_created", "submission_id", "created_at"),
    )
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    submission_id = Column(PGUUID(as_uuid=True), ForeignKey("submissions.id", ondelete="CASCADE"), nullable=False)
    course_id = Column(PGUUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False)
    assignment_question_id = Column(PGUUID(as_uuid=True), ForeignKey("assignment_questions.id", ondelete="CASCADE"), nullable=False)
    student_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    reason = Column(Text, nullable=False)
    target = Column(String(16), nullable=False, default="review")
    status = Column(String(16), nullable=False, default="open")
    handler_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    resolution_note = Column(Text, nullable=True)
    regrade_run_id = Column(PGUUID(as_uuid=True), ForeignKey("grade_runs.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    resolved_at = Column(DateTime(timezone=True), nullable=True)


class ExportJob(Base):
    __tablename__ = "export_jobs"
    __table_args__ = (
        Index("ix_export_jobs_requested_created", "requested_by", "created_at"),
        Index("ix_export_jobs_status_created", "status", "created_at"),
    )
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    requested_by = Column(PGUUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    course_id = Column(PGUUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False)
    type = Column(String(32), nullable=False)
    format = Column(String(16), nullable=False)
    filters = Column(JSONB, nullable=False, default=dict)
    status = Column(String(16), nullable=False, default="queued")
    file_key = Column(String(512), nullable=True)
    file_name = Column(String(256), nullable=True)
    row_count = Column(Integer, nullable=False, default=0)
    error = Column(Text, nullable=True)
    data_cutoff_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_course_created", "course_id", "created_at"),)
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    actor_id = Column(PGUUID(as_uuid=True), nullable=True)
    action = Column(String(128), nullable=False)
    resource_type = Column(String(64), nullable=False)
    resource_id = Column(String(128), nullable=True)
    course_id = Column(PGUUID(as_uuid=True), nullable=True)
    request_id = Column(String(128), nullable=True)
    before_summary = Column(JSONB, nullable=True)
    after_summary = Column(JSONB, nullable=True)
    result = Column(String(32), nullable=False, default="ok")
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class EnvironmentProfile(Base):
    """An administrator-approved runtime image/toolchain profile.

    Profiles are versioned: a new image set is a new ``(code, version)`` row so
    existing question versions keep their frozen snapshot.
    """

    __tablename__ = "environment_profiles"
    __table_args__ = (UniqueConstraint("code", "version", name="uq_env_profile_code_version"),)
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = Column(String(64), nullable=False, index=True)
    version = Column(Integer, nullable=False, default=1)
    name = Column(String(128), nullable=False)
    description = Column(Text, nullable=False, default="")
    terminal_image = Column(String(512), nullable=False)
    ide_image = Column(String(512), nullable=False)
    toolchain_image = Column(String(512), nullable=False)
    status = Column(String(16), nullable=False, default="active")
    created_by = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class PlatformSetting(Base):
    __tablename__ = "platform_settings"
    key = Column(String(128), primary_key=True)
    value = Column(JSONB, nullable=False, default=dict)
    updated_by = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("user_id", "scope", "key", name="uq_idempotency_user_scope_key"),
        Index("ix_idempotency_created", "created_at"),
    )
    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    scope = Column(String(256), nullable=False)
    key = Column(String(128), nullable=False)
    request_hash = Column(String(128), nullable=False)
    status_code = Column(Integer, nullable=False, default=200)
    content_type = Column(String(128), nullable=False, default="application/json")
    response = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=True)
