"""validation de la liste électorale (§4.5)

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-12 12:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('elections', sa.Column('list_validated_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('elections', sa.Column('list_validated_by', sa.String(200), nullable=True))
    op.add_column('elections', sa.Column('list_validated_count', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('elections', 'list_validated_count')
    op.drop_column('elections', 'list_validated_by')
    op.drop_column('elections', 'list_validated_at')
