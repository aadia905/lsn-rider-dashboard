"""the build pack: per-type document fields, verified_by, rider mode and client, rate cards, daily orders,
partner deductions in place of salary and recovery, payout breakdown and the operator's override

Revision ID: 576c6bde001e
Revises: a3c9e1f4b7d2
Create Date: 2026-12-14 11:44:35.552673

"""
from alembic import op
import sqlalchemy as sa

TYPE_CHECK = op.f('ck_asset_asset_type')
EXPIRY_CHECK = op.f('ck_document_expiry_after_issue')


# revision identifiers, used by Alembic.
revision = '576c6bde001e'
down_revision = 'a3c9e1f4b7d2'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('client',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_client')),
    sa.UniqueConstraint('market', 'name', name=op.f('uq_client_market'))
    )
    with op.batch_alter_table('client', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_client_market'), ['market'], unique=False)

    op.create_table('rate_card',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('client_id', sa.Uuid(), nullable=False),
    sa.Column('mode', sa.Enum('biker', 'cyclist', name='card_mode', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('effective_from', sa.Date(), nullable=False),
    sa.Column('effective_to', sa.Date(), nullable=True),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('minimum_guarantee', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('mg_min_days', sa.Integer(), nullable=False),
    sa.Column('mg_min_orders', sa.Integer(), nullable=True),
    sa.Column('fuel_type', sa.Enum('flat', 'percent', name='fuel_type', native_enum=False, create_constraint=True, length=20), nullable=True),
    sa.Column('fuel_value', sa.Numeric(precision=10, scale=2), nullable=True),
    sa.Column('fuel_review_floor', sa.Numeric(precision=10, scale=2), nullable=True),
    sa.Column('fuel_review_ceiling', sa.Numeric(precision=10, scale=2), nullable=True),
    sa.CheckConstraint('effective_to IS NULL OR effective_to >= effective_from', name=op.f('ck_rate_card_to_after_from')),
    sa.CheckConstraint('fuel_type IS NULL OR fuel_value >= 0', name=op.f('ck_rate_card_fuel_value_set')),
    sa.CheckConstraint('mg_min_days >= 0', name=op.f('ck_rate_card_days_not_negative')),
    sa.CheckConstraint('minimum_guarantee >= 0', name=op.f('ck_rate_card_mg_not_negative')),
    sa.ForeignKeyConstraint(['client_id'], ['client.id'], name=op.f('fk_rate_card_client_id_client')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rate_card'))
    )
    with op.batch_alter_table('rate_card', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_rate_card_client_id'), ['client_id'], unique=False)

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

    op.create_table('rate_slab',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('card_id', sa.Uuid(), nullable=False),
    sa.Column('min_orders', sa.Integer(), nullable=False),
    sa.Column('max_orders', sa.Integer(), nullable=True),
    sa.Column('rate', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.CheckConstraint('rate >= 0', name=op.f('ck_rate_slab_rate_not_negative')),
    sa.ForeignKeyConstraint(['card_id'], ['rate_card.id'], name=op.f('fk_rate_slab_card_id_rate_card')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rate_slab'))
    )
    with op.batch_alter_table('rate_slab', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_rate_slab_card_id'), ['card_id'], unique=False)

    op.create_table('rider_deduction',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('amount', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.CheckConstraint('amount > 0', name=op.f('ck_rider_deduction_amount_positive')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_rider_deduction_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rider_deduction'))
    )
    with op.batch_alter_table('rider_deduction', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_rider_deduction_rider_id'), ['rider_id'], unique=False)

    with op.batch_alter_table('document', schema=None) as batch_op:
        batch_op.add_column(sa.Column('details', sa.Text(), nullable=True))  # encrypted JSON
        batch_op.alter_column('reviewed_at', new_column_name='verified_at', existing_type=sa.DateTime())
        batch_op.alter_column('reviewed_by', new_column_name='verified_by', existing_type=sa.Uuid())
        batch_op.alter_column('issue_date', existing_type=sa.DATE(), nullable=True)
        batch_op.drop_constraint(EXPIRY_CHECK, type_='check')
        batch_op.create_check_constraint(EXPIRY_CHECK, 'issue_date IS NULL OR expiry_date > issue_date')

    with op.batch_alter_table('document_type', schema=None) as batch_op:
        batch_op.add_column(sa.Column('for_mode', sa.String(length=20), nullable=True))
    # The build pack's tracked set: a licence is required only of motorcyclists; the older UAE types stay as history, untracked.
    op.execute("UPDATE document_type SET for_mode = 'biker' WHERE name = 'Driving licence'")
    op.execute("UPDATE document_type SET required = false WHERE name IN ('Visa', 'Medical test', 'Employment contract')")
    op.execute("UPDATE asset SET type = 'bike' WHERE type = 'car'")  # no cars any more
    with op.batch_alter_table('asset') as batch_op:
        batch_op.drop_constraint(TYPE_CHECK, type_='check')
        batch_op.create_check_constraint(TYPE_CHECK, "type IN ('bike', 'cycle')")

    with op.batch_alter_table('payout', schema=None) as batch_op:
        batch_op.add_column(sa.Column('rate_card_id', sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column('orders', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('attendance_days', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('rate', sa.Numeric(precision=10, scale=2), nullable=True))
        batch_op.add_column(sa.Column('base', sa.Numeric(precision=10, scale=2), nullable=True))
        batch_op.add_column(sa.Column('fuel', sa.Numeric(precision=10, scale=2), nullable=True))
        batch_op.add_column(sa.Column('mg_applied', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('calculated', sa.Numeric(precision=10, scale=2), nullable=True))
        batch_op.add_column(sa.Column('override_reason', sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column('overridden_by', sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(batch_op.f('fk_payout_rate_card_id_rate_card'), 'rate_card', ['rate_card_id'], ['id'])

    with op.batch_alter_table('rider', schema=None) as batch_op:
        batch_op.add_column(sa.Column('mode', sa.Enum('biker', 'cyclist', name='mode', native_enum=False, create_constraint=True, length=20), server_default='biker', nullable=False))
        batch_op.add_column(sa.Column('client_id', sa.Uuid(), nullable=True))
        batch_op.create_index(batch_op.f('ix_rider_client_id'), ['client_id'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_rider_client_id_client'), 'client', ['client_id'], ['id'])
        # Pay is no longer a salary: what LSN owes comes from rate cards, and deductions are typed in per rider.
        batch_op.drop_constraint(op.f('ck_rider_salary_not_negative'), type_='check')
        batch_op.drop_constraint(op.f('ck_rider_recovery_positive'), type_='check')
        batch_op.drop_constraint(op.f('ck_rider_salary_period'), type_='check')
        batch_op.drop_column('recovery_amount')
        batch_op.drop_column('salary')
        batch_op.drop_column('salary_period')
        batch_op.drop_column('recovery_start')



def downgrade():
    with op.batch_alter_table('rider', schema=None) as batch_op:
        batch_op.add_column(sa.Column('recovery_start', sa.DATE(), nullable=True))
        batch_op.add_column(sa.Column('salary_period', sa.VARCHAR(length=20), server_default=sa.text("'monthly'"), nullable=False))
        batch_op.add_column(sa.Column('salary', sa.NUMERIC(precision=10, scale=2), nullable=True))
        batch_op.add_column(sa.Column('recovery_amount', sa.NUMERIC(precision=10, scale=2), nullable=True))
        batch_op.create_check_constraint(op.f('ck_rider_salary_not_negative'), 'salary >= 0')
        batch_op.create_check_constraint(op.f('ck_rider_recovery_positive'), 'recovery_amount > 0')
        batch_op.create_check_constraint(op.f('ck_rider_salary_period'), "salary_period IN ('monthly', 'yearly')")
        batch_op.drop_constraint(batch_op.f('fk_rider_client_id_client'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_rider_client_id'))
        batch_op.drop_column('client_id')
        batch_op.drop_constraint(op.f('ck_rider_mode'), type_='check')
        batch_op.drop_column('mode')

    with op.batch_alter_table('payout', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_payout_rate_card_id_rate_card'), type_='foreignkey')
        batch_op.drop_column('overridden_by')
        batch_op.drop_column('override_reason')
        batch_op.drop_column('calculated')
        batch_op.drop_column('mg_applied')
        batch_op.drop_column('fuel')
        batch_op.drop_column('base')
        batch_op.drop_column('rate')
        batch_op.drop_column('attendance_days')
        batch_op.drop_column('orders')
        batch_op.drop_column('rate_card_id')

    with op.batch_alter_table('document_type', schema=None) as batch_op:
        batch_op.drop_column('for_mode')
    with op.batch_alter_table('asset') as batch_op:
        batch_op.drop_constraint(TYPE_CHECK, type_='check')
        batch_op.create_check_constraint(TYPE_CHECK, "type IN ('bike', 'cycle', 'car')")
    op.execute("UPDATE document_type SET required = true WHERE name IN ('Visa', 'Medical test', 'Employment contract')")

    with op.batch_alter_table('document', schema=None) as batch_op:
        batch_op.alter_column('verified_at', new_column_name='reviewed_at', existing_type=sa.DateTime())
        batch_op.alter_column('verified_by', new_column_name='reviewed_by', existing_type=sa.Uuid())
        batch_op.drop_constraint(EXPIRY_CHECK, type_='check')
        batch_op.create_check_constraint(EXPIRY_CHECK, 'expiry_date > issue_date')
        batch_op.drop_column('details')
    op.execute("UPDATE document SET issue_date = expiry_date - 365 WHERE issue_date IS NULL")  # shortcut: a guess, only to fit the old schema
    with op.batch_alter_table('document', schema=None) as batch_op:
        batch_op.alter_column('issue_date', existing_type=sa.DATE(), nullable=False)

    with op.batch_alter_table('rider_deduction', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_rider_deduction_rider_id'))

    op.drop_table('rider_deduction')
    with op.batch_alter_table('rate_slab', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_rate_slab_card_id'))

    op.drop_table('rate_slab')
    with op.batch_alter_table('daily_orders', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_daily_orders_rider_id'))

    op.drop_table('daily_orders')
    with op.batch_alter_table('rate_card', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_rate_card_client_id'))

    op.drop_table('rate_card')
    with op.batch_alter_table('client', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_client_market'))

    op.drop_table('client')
