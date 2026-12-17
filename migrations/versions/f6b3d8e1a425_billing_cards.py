"""Client billing: a rate card is for rider pay or for billing the client.

Revision ID: f6b3d8e1a425
Revises: e5a2c7d9f314
Create Date: 2026-12-17
"""
import sqlalchemy as sa
from alembic import op

revision = "f6b3d8e1a425"
down_revision = "e5a2c7d9f314"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("rate_card") as batch:
        batch.add_column(sa.Column("side", sa.Enum("pay", "bill", name="card_side", native_enum=False, create_constraint=True, length=20),
                                   nullable=False, server_default="pay"))


def downgrade():
    op.execute("DELETE FROM rate_bucket WHERE card_id IN (SELECT id FROM rate_card WHERE side = 'bill')")
    op.execute("DELETE FROM rate_card WHERE side = 'bill'")
    with op.batch_alter_table("rate_card") as batch:
        batch.drop_constraint(op.f("ck_rate_card_card_side"), type_="check")
        batch.drop_column("side")
