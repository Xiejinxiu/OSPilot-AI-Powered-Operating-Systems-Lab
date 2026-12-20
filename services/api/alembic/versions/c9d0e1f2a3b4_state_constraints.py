"""state constraints for current pointers and active sessions

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-12-20 17:10:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'c9d0e1f2a3b4'
down_revision: Union[str, None] = 'b8c9d0e1f2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _assert_no_active_session_duplicates() -> None:
    bind = op.get_bind()
    duplicate = bind.execute(
        sa.text(
            """
            SELECT user_id, assignment_question_id, count(*)
            FROM lab_sessions
            WHERE status IN ('creating', 'ready', 'idle', 'stopped')
            GROUP BY user_id, assignment_question_id
            HAVING count(*) > 1
            LIMIT 1
            """
        )
    ).first()
    if duplicate is not None:
        raise RuntimeError(
            "cannot enforce one active lab session per user/question: "
            f"duplicate rows exist for user={duplicate[0]} assignment_question={duplicate[1]} count={duplicate[2]}"
        )


def upgrade() -> None:
    _assert_no_active_session_duplicates()
    op.create_foreign_key(
        'fk_aq_current_version',
        'assignment_questions',
        'assignment_question_versions',
        ['current_version_id'],
        ['id'],
        ondelete='SET NULL',
    )
    op.create_foreign_key(
        'fk_submission_current_grade_run',
        'submissions',
        'grade_runs',
        ['current_grade_run_id'],
        ['id'],
        ondelete='SET NULL',
    )
    op.create_foreign_key(
        'fk_grade_run_superseded_by',
        'grade_runs',
        'grade_runs',
        ['superseded_by'],
        ['id'],
        ondelete='SET NULL',
    )
    op.create_index(
        'uq_lab_sessions_active_user_aq',
        'lab_sessions',
        ['user_id', 'assignment_question_id'],
        unique=True,
        postgresql_where=sa.text("status IN ('creating', 'ready', 'idle', 'stopped')"),
    )


def downgrade() -> None:
    op.drop_index('uq_lab_sessions_active_user_aq', table_name='lab_sessions')
    op.drop_constraint('fk_grade_run_superseded_by', 'grade_runs', type_='foreignkey')
    op.drop_constraint('fk_submission_current_grade_run', 'submissions', type_='foreignkey')
    op.drop_constraint('fk_aq_current_version', 'assignment_questions', type_='foreignkey')
