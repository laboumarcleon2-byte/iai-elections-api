"""un étudiant ne se présente qu'à un seul poste par élection (§5.4)

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-12 11:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0005'
down_revision: Union[str, Sequence[str], None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        'uq_candidate_student', 'candidates', ['election_id', 'student_id'], unique=True,
        postgresql_where=sa.text('student_id IS NOT NULL'), sqlite_where=sa.text('student_id IS NOT NULL'),
    )


def downgrade() -> None:
    op.drop_index('uq_candidate_student', table_name='candidates')
