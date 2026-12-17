"""Rate card version notes: why each version exists, and when it was drafted.

Revision ID: c9d3e5f7a210
Revises: b7e4c2a9d105
"""
import sqlalchemy as sa
from alembic import op

revision = "c9d3e5f7a210"
down_revision = "b7e4c2a9d105"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("rate_card") as batch:
        batch.add_column(sa.Column("change_note", sa.String(200), nullable=True))
        batch.add_column(sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()))


def downgrade():
    with op.batch_alter_table("rate_card") as batch:
        batch.drop_column("created_at")
        batch.drop_column("change_note")
