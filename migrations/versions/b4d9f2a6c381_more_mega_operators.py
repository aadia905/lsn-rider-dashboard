"""More mega operators: record who granted each one, so the original (granted by nobody) stays apart.

Revision ID: b4d9f2a6c381
Revises: a8f4c2e6d913
Create Date: 2026-12-18
"""
import sqlalchemy as sa
from alembic import op

revision = "b4d9f2a6c381"
down_revision = "a8f4c2e6d913"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("user") as batch:
        batch.add_column(sa.Column("super_granted_by", sa.Uuid(), nullable=True))


def downgrade():
    op.execute('UPDATE "user" SET is_super = false WHERE super_granted_by IS NOT NULL')  # only the original is left
    with op.batch_alter_table("user") as batch:
        batch.drop_column("super_granted_by")
