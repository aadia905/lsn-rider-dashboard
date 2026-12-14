"""document types typed in under "Other" are not required, so they never show as missing

Revision ID: a3c9e1f4b7d2
Revises: f2a8d5c1e7b6
Create Date: 2026-12-14 14:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'a3c9e1f4b7d2'
down_revision = 'f2a8d5c1e7b6'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('document_type', schema=None) as batch_op:
        batch_op.add_column(sa.Column('required', sa.Boolean(), server_default=sa.true(), nullable=False))


def downgrade():
    with op.batch_alter_table('document_type', schema=None) as batch_op:
        batch_op.drop_column('required')
