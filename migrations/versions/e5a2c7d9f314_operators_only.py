"""Operators only: riders no longer log in. Drops rider logins, the rider upload review queue, locked contract PDFs and advances.

Revision ID: e5a2c7d9f314
Revises: d1e6f8a2b453
"""
import sqlalchemy as sa
from alembic import op

revision = "e5a2c7d9f314"
down_revision = "d1e6f8a2b453"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("DELETE FROM \"user\" WHERE role = 'rider'")
    op.execute("UPDATE liability_item SET head_code = 'loan' WHERE head_code = 'advance'")  # an advance is a salary advance
    op.execute("DELETE FROM deduction_head WHERE code = 'advance'")
    op.execute("DELETE FROM setting WHERE key = 'advance_share_pct'")
    with op.batch_alter_table("user") as batch:
        batch.drop_constraint(op.f("ck_user_rider_link_matches_role"), type_="check")
        batch.drop_constraint(op.f("ck_user_role"), type_="check")
        batch.drop_constraint(op.f("uq_user_rider_id"), type_="unique")
        batch.drop_constraint(op.f("fk_user_rider_id_rider"), type_="foreignkey")
        batch.drop_column("rider_id")
        batch.drop_column("role")
    with op.batch_alter_table("document_type") as batch:
        batch.drop_column("rider_uploads")
        batch.drop_column("password_protected")
    with op.batch_alter_table("document") as batch:
        for column in ("rejection_reason", "reviewed_by", "reviewed_at"):
            batch.drop_column(column)


def downgrade():
    """Brings the columns back; rider logins deleted on upgrade are not restored."""
    with op.batch_alter_table("document") as batch:
        batch.add_column(sa.Column("reviewed_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("reviewed_by", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("rejection_reason", sa.String(length=200), nullable=True))
    with op.batch_alter_table("document_type") as batch:
        batch.add_column(sa.Column("rider_uploads", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("password_protected", sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table("user") as batch:
        batch.add_column(sa.Column("role", sa.Enum("rider", "operator", name="role", native_enum=False, create_constraint=True, length=20),
                                   nullable=False, server_default="operator"))
        batch.add_column(sa.Column("rider_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(op.f("fk_user_rider_id_rider"), "rider", ["rider_id"], ["id"])
        batch.create_unique_constraint(op.f("uq_user_rider_id"), ["rider_id"])
        batch.create_check_constraint(op.f("ck_user_rider_link_matches_role"), "(role = 'rider') = (rider_id IS NOT NULL)")
