"""pay is a typed-in salary (monthly or yearly) minus a recovery amount split over 12 months

Replaces orders x rate card: drops daily_orders, rate_card, onboarding_cost and payout.orders.

Revision ID: f2a8d5c1e7b6
Revises: e7b1c3f5a284
Create Date: 2026-12-14 10:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'f2a8d5c1e7b6'
down_revision = 'e7b1c3f5a284'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('rider', schema=None) as batch_op:
        batch_op.add_column(sa.Column('salary', sa.Numeric(precision=10, scale=2), nullable=True))
        batch_op.add_column(sa.Column('salary_period', sa.Enum('monthly', 'yearly', name='salary_period', native_enum=False, create_constraint=True, length=20), nullable=False, server_default='monthly'))
        batch_op.add_column(sa.Column('recovery_amount', sa.Numeric(precision=10, scale=2), nullable=True))
        batch_op.add_column(sa.Column('recovery_start', sa.Date(), nullable=True))
        batch_op.create_check_constraint(op.f('ck_rider_salary_not_negative'), 'salary >= 0')
        batch_op.create_check_constraint(op.f('ck_rider_recovery_positive'), 'recovery_amount > 0')
    with op.batch_alter_table('payout', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('ck_payout_orders_not_negative'), type_='check')
        batch_op.drop_column('orders')
    with op.batch_alter_table('daily_orders', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_daily_orders_rider_id'))
    op.drop_table('daily_orders')
    with op.batch_alter_table('onboarding_cost', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_onboarding_cost_rider_id'))
    op.drop_table('onboarding_cost')
    op.drop_table('rate_card')
    op.execute("DELETE FROM setting WHERE key LIKE 'instalment%'")  # rules that no longer exist


def downgrade():
    # Recreates the old tables empty; the old instalment settings fall back to their code defaults.
    op.create_table('rate_card',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('per_order_rate', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('effective_from', sa.Date(), nullable=False),
    sa.Column('is_placeholder', sa.Boolean(), nullable=False),
    sa.CheckConstraint('per_order_rate > 0', name=op.f('ck_rate_card_rate_positive')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rate_card')),
    sa.UniqueConstraint('market', 'effective_from', name=op.f('uq_rate_card_market'))
    )
    op.create_table('onboarding_cost',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=False),
    sa.Column('item', sa.String(length=80), nullable=False),
    sa.Column('amount', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('funded_date', sa.Date(), nullable=False),
    sa.CheckConstraint('amount > 0', name=op.f('ck_onboarding_cost_amount_positive')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_onboarding_cost_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_onboarding_cost'))
    )
    with op.batch_alter_table('onboarding_cost', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_onboarding_cost_rider_id'), ['rider_id'], unique=False)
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
    with op.batch_alter_table('payout', schema=None) as batch_op:
        batch_op.add_column(sa.Column('orders', sa.Integer(), nullable=False, server_default='0'))
        batch_op.create_check_constraint(op.f('ck_payout_orders_not_negative'), 'orders >= 0')
    with op.batch_alter_table('rider', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('ck_rider_recovery_positive'), type_='check')
        batch_op.drop_constraint(op.f('ck_rider_salary_not_negative'), type_='check')
        batch_op.drop_constraint(op.f('ck_rider_salary_period'), type_='check')
        batch_op.drop_column('recovery_start')
        batch_op.drop_column('recovery_amount')
        batch_op.drop_column('salary_period')
        batch_op.drop_column('salary')
