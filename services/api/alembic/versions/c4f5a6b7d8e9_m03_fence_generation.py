"""M03 fence generation and GradeRun node generation

Revision ID: c4f5a6b7d8e9
Revises: b2c3d4e5f6a7
Create Date: 2026-12-28 11:35:00.000000

Rollout/backfill rules:
- Existing node_fences rows receive generation 0 from the NOT NULL default.
  Node rows are created lazily under a row lock by the application
  (INSERT ... ON CONFLICT DO NOTHING + SELECT ... FOR UPDATE), so no node rows
  are seeded or rewritten here.
- Existing grade_runs rows keep node_generation NULL.  NULL is intentionally
  "unknown/legacy": it is never interpreted as the current node generation.
  Terminal historical runs are never claimed again.  Existing queued runs get
  the current generation when a new Worker claims them; existing preparing or
  running rows with an expired lease can be reclaimed and rebound.  A live
  task claimed by an old Worker before this migration cannot be validated by
  the new final-commit checks and must not be allowed to commit.
- Mixed old/new deployments are therefore unsafe: stop all old Workers (and
  drain old fence-writing API instances) before relying on the new fence
  semantics.  Old Workers do not check generation/lease freshness and could
  still commit stale results.
- Downgrade only removes the additive columns/index; it does not rewrite data.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c4f5a6b7d8e9"
down_revision: Union[str, None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "node_fences",
        sa.Column("generation", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "grade_runs",
        sa.Column("node_generation", sa.BigInteger(), nullable=True),
    )
    op.create_index(
        "ix_grade_runs_node_status",
        "grade_runs",
        ["node_id", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_grade_runs_node_status", table_name="grade_runs")
    op.drop_column("grade_runs", "node_generation")
    op.drop_column("node_fences", "generation")
