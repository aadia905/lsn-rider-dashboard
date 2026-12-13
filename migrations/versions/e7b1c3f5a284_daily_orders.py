"""daily order counts imported from the orders CSV

Revision ID: e7b1c3f5a284
Revises: d4c7a1e9b352
Create Date: 2026-12-13 23:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'e7b1c3f5a284'
down_revision = 'd4c7a1e9b352'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('daily_orders',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=False),
    sa.Column('order_date', sa.Date(), nullable=False),
    sa.Column('orders', sa.Integer(), nullable=False),
    sa.CheckConstraint('orders >= 0', name=op.f('ck_daily_orders_orders_not_negative')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_daily_orders_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_daily_orders')),
    sa.UniqueConstraint('rider_id', 'order_date', name=op.f('uq_daily_orders_rider_id'))
    )
    with op.batch_alter_table('daily_orders', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_daily_orders_rider_id'), ['rider_id'], unique=False)


def downgrade():
    with op.batch_alter_table('daily_orders', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_daily_orders_rider_id'))
    op.drop_table('daily_orders')
