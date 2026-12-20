"""environment profiles, platform settings, idempotency and grading metadata

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-12-20 20:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d0e1f2a3b4c5"
down_revision: Union[str, None] = "c9d0e1f2a3b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("question_versions", sa.Column("title", sa.String(length=256), nullable=True))
    op.add_column("question_versions", sa.Column("env_profile_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("question_versions", sa.Column("golden_result", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("question_versions", sa.Column("golden_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(
        "UPDATE question_versions qv SET title = q.title "
        "FROM questions q WHERE q.id = qv.question_id AND qv.title IS NULL"
    )

    op.add_column("refresh_tokens", sa.Column("parent_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_refresh_token_parent",
        "refresh_tokens",
        "refresh_tokens",
        ["parent_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column("sandbox_instances", sa.Column("mode", sa.String(length=16), nullable=True))
    op.add_column(
        "sandbox_instances",
        sa.Column("gdb_enabled", sa.Boolean(), server_default="false", nullable=False),
    )

    op.create_table(
        "environment_profiles",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("terminal_image", sa.String(length=512), nullable=False),
        sa.Column("ide_image", sa.String(length=512), nullable=False),
        sa.Column("toolchain_image", sa.String(length=512), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code", "version", name="uq_env_profile_code_version"),
    )
    op.create_index("ix_environment_profiles_code", "environment_profiles", ["code"], unique=False)

    op.create_table(
        "platform_settings",
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("key"),
    )

    op.create_table(
        "idempotency_records",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("scope", sa.String(length=256), nullable=False),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.String(length=128), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False, server_default="200"),
        sa.Column("content_type", sa.String(length=128), nullable=False, server_default="application/json"),
        sa.Column("response", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "scope", "key", name="uq_idempotency_user_scope_key"),
    )
    op.create_index("ix_idempotency_created", "idempotency_records", ["created_at"], unique=False)

    op.create_table(
        "session_processes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("kind", sa.String(length=32), nullable=False, server_default="compile"),
        sa.Column("command", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("stdout", sa.Text(), nullable=False, server_default=""),
        sa.Column("stderr", sa.Text(), nullable=False, server_default=""),
        sa.Column("timed_out", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["lab_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_session_processes_session_created",
        "session_processes",
        ["session_id", "created_at"],
        unique=False,
    )

    # The one profile used by the five seed questions. Administrators can add
    # new versions through the admin API; existing question versions freeze a
    # snapshot of the profile they were created with.
    op.execute(
        """
        INSERT INTO environment_profiles
            (id, code, version, name, description, terminal_image, ide_image, toolchain_image, status)
        VALUES
            ('11111111-1111-1111-1111-111111111111'::uuid, 'cpp-toolchain', 1,
             'C/C++ toolchain', 'gcc/g++/make/gdb/valgrind/python3',
             'ospilot-toolchain:dev', 'ospilot-ide:dev', 'ospilot-toolchain:dev', 'active')
        """
    )
    # Freeze the current profile into existing question versions so a later
    # administrator image change cannot silently change in-flight questions.
    op.execute(
        """
        UPDATE question_versions
        SET env_profile_snapshot = jsonb_build_object(
            'id', '11111111-1111-1111-1111-111111111111',
            'code', 'cpp-toolchain',
            'version', 1,
            'name', 'C/C++ toolchain',
            'description', 'gcc/g++/make/gdb/valgrind/python3',
            'terminalImage', 'ospilot-toolchain:dev',
            'ideImage', 'ospilot-ide:dev',
            'toolchainImage', 'ospilot-toolchain:dev'
        )
        WHERE env_profile = 'cpp-toolchain' AND env_profile_snapshot IS NULL
        """
    )


def downgrade() -> None:
    op.drop_index("ix_session_processes_session_created", table_name="session_processes")
    op.drop_table("session_processes")
    op.drop_index("ix_idempotency_created", table_name="idempotency_records")
    op.drop_table("idempotency_records")
    op.drop_table("platform_settings")
    op.drop_index("ix_environment_profiles_code", table_name="environment_profiles")
    op.drop_table("environment_profiles")

    op.drop_column("sandbox_instances", "gdb_enabled")
    op.drop_column("sandbox_instances", "mode")
    op.drop_constraint("fk_refresh_token_parent", "refresh_tokens", type_="foreignkey")
    op.drop_column("refresh_tokens", "parent_id")

    op.drop_column("question_versions", "golden_at")
    op.drop_column("question_versions", "golden_result")
    op.drop_column("question_versions", "env_profile_snapshot")
    op.drop_column("question_versions", "title")
