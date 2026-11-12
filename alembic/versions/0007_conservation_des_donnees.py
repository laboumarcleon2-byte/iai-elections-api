"""conservation des données (§16.1)

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-12 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('elections', sa.Column('personal_data_purged_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('election_rounds', sa.Column('definitive_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('election_rounds', sa.Column('registered_count', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('election_rounds', 'registered_count')
    op.drop_column('election_rounds', 'definitive_at')
    op.drop_column('elections', 'personal_data_purged_at')
