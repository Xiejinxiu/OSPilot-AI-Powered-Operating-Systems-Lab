"""question taxonomy (category tree + tags) and repeatable regrade batches

Revision ID: a7b8c9d0e1f2
Revises: d0e1f2a3b4c5
Create Date: 2026-12-26 10:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a7b8c9d0e1f2"
down_revision: Union[str, None] = "d0e1f2a3b4c5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DEFAULT_CATEGORIES = [
    ("unit-1-os-overview", "第一单元 操作系统概述", 10),
    ("unit-2-interface-service", "第二单元 接口服务", 20),
    ("unit-3-process-management", "第三单元 进程管理", 30),
    ("unit-4-memory-management", "第四单元 存储管理", 40),
    ("unit-5-file-management", "第五单元 文件管理", 50),
    ("unit-6-device-management", "第六单元 设备管理", 60),
    ("unit-7-harmonyos", "第七单元 鸿蒙操作系统", 70),
    ("unit-8-distributed-cloud", "第八单元 分布式系统和云计算系统", 80),
    ("practice-lab", "上机实践模块", 90),
    ("kaoyan-upgrade", "考研升级模块", 100),
]


def upgrade() -> None:
    op.add_column("question_categories", sa.Column("parent_id", sa.UUID(), nullable=True))
    op.add_column(
        "question_categories",
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_foreign_key(
        "fk_question_category_parent",
        "question_categories",
        "question_categories",
        ["parent_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_question_categories_parent", "question_categories", ["parent_id"], unique=False)

    op.create_table(
        "question_tags",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code", name="uq_question_tags_code"),
    )
    op.create_table(
        "question_tag_links",
        sa.Column("question_id", sa.UUID(), nullable=False),
        sa.Column("tag_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["question_id"], ["questions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tag_id"], ["question_tags.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("question_id", "tag_id"),
    )

    for code, name, order in DEFAULT_CATEGORIES:
        op.execute(
            sa.text(
                "INSERT INTO question_categories (id, code, name, sort_order) "
                "VALUES (gen_random_uuid(), :code, :name, :order) "
                "ON CONFLICT (code) DO NOTHING"
            ).bindparams(code=code, name=name, order=order)
        )

    # Manual reruns must be allowed repeatedly for the same assignment question
    # and target version, so drop the old uniqueness constraint and keep an index.
    op.drop_constraint("uq_regrade_batch", "regrade_batches", type_="unique")
    op.create_index(
        "ix_regrade_batches_aq_target",
        "regrade_batches",
        ["assignment_question_id", "to_assignment_question_version_id"],
        unique=False,
    )


def downgrade() -> None:
    for code, _name, _order in DEFAULT_CATEGORIES:
        op.execute(sa.text("DELETE FROM question_categories WHERE code = :code").bindparams(code=code))
    op.drop_index("ix_regrade_batches_aq_target", table_name="regrade_batches")
    op.create_unique_constraint(
        "uq_regrade_batch",
        "regrade_batches",
        ["assignment_question_id", "to_assignment_question_version_id", "trigger"],
    )
    op.drop_table("question_tag_links")
    op.drop_table("question_tags")
    op.drop_index("ix_question_categories_parent", table_name="question_categories")
    op.drop_constraint("fk_question_category_parent", "question_categories", type_="foreignkey")
    op.drop_column("question_categories", "sort_order")
    op.drop_column("question_categories", "parent_id")
