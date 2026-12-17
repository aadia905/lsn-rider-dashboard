"""WPS salary file: each rider's MOHRE person code (encrypted) and bank routing code.

Revision ID: d1e6f8a2b453
Revises: c9d3e5f7a210
"""
import sqlalchemy as sa
from alembic import op

revision = "d1e6f8a2b453"
down_revision = "c9d3e5f7a210"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("rider") as batch:
        batch.add_column(sa.Column("wps_person_id", sa.Text(), nullable=True))
        batch.add_column(sa.Column("bank_routing_code", sa.String(9), nullable=True))


def downgrade():
    with op.batch_alter_table("rider") as batch:
        batch.drop_column("bank_routing_code")
        batch.drop_column("wps_person_id")
