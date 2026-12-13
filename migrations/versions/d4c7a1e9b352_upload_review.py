"""operator review of rider uploads

Revision ID: d4c7a1e9b352
Revises: 8b2e4d6f1a93
Create Date: 2026-12-13 22:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'd4c7a1e9b352'
down_revision = '8b2e4d6f1a93'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('document') as batch:
        batch.add_column(sa.Column('reviewed_at', sa.DateTime(), nullable=True))
        batch.add_column(sa.Column('reviewed_by', sa.Uuid(), nullable=True))
        batch.add_column(sa.Column('rejection_reason', sa.String(length=200), nullable=True))
    # Operators' own earlier uploads count as checked; riders' wait in the queue.
    op.execute('UPDATE document SET reviewed_at = file_uploaded_at, reviewed_by = file_uploaded_by '
               'WHERE file_uploaded_by IN (SELECT id FROM "user" WHERE role = \'operator\')')


def downgrade():
    with op.batch_alter_table('document') as batch:
        for column in ('rejection_reason', 'reviewed_by', 'reviewed_at'):
            batch.drop_column(column)
