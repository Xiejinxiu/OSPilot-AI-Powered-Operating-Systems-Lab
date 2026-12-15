"""export jobs

Revision ID: b1d2e3f4a5c6
Revises: 8f3a1c2b7d90
Create Date: 2026-12-15 11:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'b1d2e3f4a5c6'
down_revision: Union[str, None] = '8f3a1c2b7d90'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'export_jobs',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('requested_by', sa.UUID(), nullable=False),
        sa.Column('course_id', sa.UUID(), nullable=False),
        sa.Column('type', sa.String(length=32), nullable=False),
        sa.Column('format', sa.String(length=16), nullable=False),
        sa.Column('filters', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('file_key', sa.String(length=512), nullable=True),
        sa.Column('file_name', sa.String(length=256), nullable=True),
        sa.Column('row_count', sa.Integer(), nullable=False),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('data_cutoff_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['course_id'], ['courses.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['requested_by'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_export_jobs_requested_created', 'export_jobs', ['requested_by', 'created_at'], unique=False)
    op.create_index('ix_export_jobs_status_created', 'export_jobs', ['status', 'created_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_export_jobs_status_created', table_name='export_jobs')
    op.drop_index('ix_export_jobs_requested_created', table_name='export_jobs')
    op.drop_table('export_jobs')
