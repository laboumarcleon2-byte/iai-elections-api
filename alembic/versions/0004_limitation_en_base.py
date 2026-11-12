"""limitation anti-abus en base (partagée entre instances)

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-12 02:40:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'rate_limit_hits',
        sa.Column('id', sa.Uuid(), primary_key=True),
        sa.Column('bucket', sa.String(16), nullable=False),
        sa.Column('key_hash', sa.String(64), nullable=False),
        sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_rate_limit_lookup', 'rate_limit_hits', ['bucket', 'key_hash', 'at'])


def downgrade() -> None:
    op.drop_index('ix_rate_limit_lookup', table_name='rate_limit_hits')
    op.drop_table('rate_limit_hits')
