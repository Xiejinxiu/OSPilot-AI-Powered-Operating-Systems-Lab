"""merge M2 and main migration heads

Revision ID: a0acdee727c0
Revises: c4f5a6b7d8e9, e1f2a3b4c5d6
Create Date: 2027-01-02 18:26:23.392198
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a0acdee727c0'
down_revision: Union[str, None] = ('c4f5a6b7d8e9', 'e1f2a3b4c5d6')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
