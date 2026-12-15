"""submission node affinity

Revision ID: c3d4e5f6a7b8
Revises: b1d2e3f4a5c6
Create Date: 2026-12-15 11:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'c3d4e5f6a7b8'
down_revision: Union[str, None] = 'b1d2e3f4a5c6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('submissions', sa.Column('node_id', sa.String(length=32), server_default='A', nullable=False))
    op.execute("UPDATE grade_runs SET node_id = 'A' WHERE node_id IS NULL")


def downgrade() -> None:
    op.drop_column('submissions', 'node_id')
