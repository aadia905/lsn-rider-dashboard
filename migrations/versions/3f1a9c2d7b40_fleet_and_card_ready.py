"""fleet: car type, optional service interval; card_ready_at on document

Revision ID: 3f1a9c2d7b40
Revises: c25e8cc88b4f
Create Date: 2026-12-13 18:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = '3f1a9c2d7b40'
down_revision = 'c25e8cc88b4f'
branch_labels = None
depends_on = None

# Explicit CHECKs rather than an Enum type change: Postgres won't recreate the constraint from a type swap.
TYPE_CHECK = op.f('ck_asset_asset_type')


def upgrade():
    # Batch mode rebuilds the table on SQLite; on Postgres it alters in place.
    with op.batch_alter_table('asset') as batch:
        batch.drop_constraint(TYPE_CHECK, type_='check')
        batch.create_check_constraint(TYPE_CHECK, "type IN ('bike', 'cycle', 'car')")
        batch.alter_column('service_interval_days', existing_type=sa.Integer(), nullable=True)
    with op.batch_alter_table('document') as batch:
        batch.add_column(sa.Column('card_ready_at', sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table('document') as batch:
        batch.drop_column('card_ready_at')
    op.execute("DELETE FROM asset WHERE type = 'car' OR service_interval_days IS NULL")  # can't fit the old schema
    with op.batch_alter_table('asset') as batch:
        batch.drop_constraint(TYPE_CHECK, type_='check')
        batch.create_check_constraint(TYPE_CHECK, "type IN ('bike', 'cycle')")
        batch.alter_column('service_interval_days', existing_type=sa.Integer(), nullable=False)
