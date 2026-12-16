"""Shift end: optional; empty means 10 hours after the start

Revision ID: f4b2d8e6a1c7
Revises: e1a9c4d7b302
Create Date: 2026-12-16
"""
import sqlalchemy as sa
from alembic import op

revision = 'f4b2d8e6a1c7'
down_revision = 'e1a9c4d7b302'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('roster_shift') as batch_op:
        batch_op.add_column(sa.Column('end_set', sa.Time(), nullable=True))


def downgrade():
    with op.batch_alter_table('roster_shift') as batch_op:
        batch_op.drop_column('end_set')
