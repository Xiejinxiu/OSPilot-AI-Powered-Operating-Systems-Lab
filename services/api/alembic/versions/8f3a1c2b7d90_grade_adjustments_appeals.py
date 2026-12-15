"""grade adjustments and appeals

Revision ID: 8f3a1c2b7d90
Revises: 4d03cdbc8955
Create Date: 2026-12-15 10:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '8f3a1c2b7d90'
down_revision: Union[str, None] = '4d03cdbc8955'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'grade_adjustments',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('course_id', sa.UUID(), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('actor_id', sa.UUID(), nullable=True),
        sa.Column('auto_total', sa.Integer(), nullable=False),
        sa.Column('adjustment_total', sa.Integer(), nullable=False),
        sa.Column('course_max', sa.Integer(), nullable=False),
        sa.Column('delta', sa.Integer(), nullable=False),
        sa.Column('final_total', sa.Integer(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['actor_id'], ['users.id']),
        sa.ForeignKeyConstraint(['course_id'], ['courses.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_grade_adjustments_course_user_created', 'grade_adjustments', ['course_id', 'user_id', 'created_at'], unique=False)
    op.create_table(
        'appeals',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('submission_id', sa.UUID(), nullable=False),
        sa.Column('course_id', sa.UUID(), nullable=False),
        sa.Column('assignment_question_id', sa.UUID(), nullable=False),
        sa.Column('student_id', sa.UUID(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('target', sa.String(length=16), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('handler_id', sa.UUID(), nullable=True),
        sa.Column('resolution_note', sa.Text(), nullable=True),
        sa.Column('regrade_run_id', sa.UUID(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['assignment_question_id'], ['assignment_questions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['course_id'], ['courses.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['handler_id'], ['users.id']),
        sa.ForeignKeyConstraint(['regrade_run_id'], ['grade_runs.id']),
        sa.ForeignKeyConstraint(['student_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['submission_id'], ['submissions.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_appeals_status_created', 'appeals', ['status', 'created_at'], unique=False)
    op.create_index('ix_appeals_submission_created', 'appeals', ['submission_id', 'created_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_appeals_submission_created', table_name='appeals')
    op.drop_index('ix_appeals_status_created', table_name='appeals')
    op.drop_table('appeals')
    op.drop_index('ix_grade_adjustments_course_user_created', table_name='grade_adjustments')
    op.drop_table('grade_adjustments')
