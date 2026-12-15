"""Rate cards are rules: each card's pay is an ordered list of formulas; slabs, incentives, fuel and fixed salary go

Revision ID: c7e4a2b9d150
Revises: b6d2e8f4a1c9
Create Date: 2026-12-15 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

KINDS = ("per_order", "tiers", "per_km", "fixed", "fuel_per_order", "fuel_stipend", "incentive", "formula")  # app.ratecards.KINDS today


# revision identifiers, used by Alembic.
revision = 'c7e4a2b9d150'
down_revision = 'b6d2e8f4a1c9'
branch_labels = None
depends_on = None


def upgrade():
    # The old cards can't be turned into rules faithfully: they are deleted and re-entered. Payout amounts stay;
    # their old breakdown (rate, base, fuel, fixed, incentives) goes with the columns.
    op.execute("UPDATE payout_line SET rate_card_id = NULL")
    op.execute("DELETE FROM rate_incentive")
    op.execute("DELETE FROM rate_slab")
    op.execute("DELETE FROM rate_card")

    with op.batch_alter_table('rate_slab', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_rate_slab_card_id'))
    op.drop_table('rate_slab')
    with op.batch_alter_table('rate_incentive', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_rate_incentive_card_id'))
    op.drop_table('rate_incentive')

    with op.batch_alter_table('rate_card', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('ck_rate_card_fuel_value_set'), type_='check')
        batch_op.drop_constraint(op.f('ck_rate_card_fuel_type'), type_='check')  # the enum's own CHECK; batch mode keeps it otherwise
        batch_op.drop_column('fuel_type')
        batch_op.drop_column('fuel_value')
        batch_op.drop_column('fuel_review_floor')
        batch_op.drop_column('fuel_review_ceiling')
        batch_op.drop_column('fixed_salary')

    with op.batch_alter_table('payout_line', schema=None) as batch_op:
        batch_op.drop_column('rate')
        batch_op.drop_column('base')
        batch_op.drop_column('fuel')
        batch_op.drop_column('fixed')
        batch_op.drop_column('incentives')
        batch_op.add_column(sa.Column('rule_detail', sa.JSON(), server_default='[]', nullable=False))

    with op.batch_alter_table('daily_orders', schema=None) as batch_op:
        batch_op.add_column(sa.Column('figures', sa.JSON(), nullable=True))

    op.create_table('rate_rule',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('card_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('kind', sa.Enum(*KINDS, name='rule_kind', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('label', sa.String(length=80), nullable=False),
    sa.Column('params', sa.JSON(), nullable=False),
    sa.Column('formula', sa.String(length=500), nullable=False),
    sa.Column('after_mg', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['card_id'], ['rate_card.id'], name=op.f('fk_rate_rule_card_id_rate_card')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rate_rule'))
    )
    with op.batch_alter_table('rate_rule', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_rate_rule_card_id'), ['card_id'], unique=False)


def downgrade():
    # The schema comes back, not the data: cards made of rules are dropped and the old cards must be re-entered.
    op.execute("UPDATE payout_line SET rate_card_id = NULL")
    with op.batch_alter_table('rate_rule', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_rate_rule_card_id'))
    op.drop_table('rate_rule')
    op.execute("DELETE FROM rate_card")

    with op.batch_alter_table('daily_orders', schema=None) as batch_op:
        batch_op.drop_column('figures')

    with op.batch_alter_table('payout_line', schema=None) as batch_op:
        batch_op.drop_column('rule_detail')
        for name in ('rate', 'base', 'fuel', 'fixed', 'incentives'):
            batch_op.add_column(sa.Column(name, sa.Numeric(precision=10, scale=2), server_default='0', nullable=False))

    with op.batch_alter_table('rate_card', schema=None) as batch_op:
        batch_op.add_column(sa.Column('fixed_salary', sa.Numeric(precision=10, scale=2), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('fuel_type', sa.Enum('flat', 'percent', name='fuel_type', native_enum=False, create_constraint=True, length=20), nullable=True))
        batch_op.add_column(sa.Column('fuel_value', sa.Numeric(precision=10, scale=2), nullable=True))
        batch_op.add_column(sa.Column('fuel_review_floor', sa.Numeric(precision=10, scale=2), nullable=True))
        batch_op.add_column(sa.Column('fuel_review_ceiling', sa.Numeric(precision=10, scale=2), nullable=True))
        batch_op.create_check_constraint(op.f('ck_rate_card_fuel_value_set'), 'fuel_type IS NULL OR fuel_value >= 0')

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

    op.create_table('rate_incentive',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('card_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('min_orders', sa.Integer(), nullable=True),
    sa.Column('min_days', sa.Integer(), nullable=True),
    sa.Column('amount', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.CheckConstraint('amount > 0', name=op.f('ck_rate_incentive_amount_positive')),
    sa.ForeignKeyConstraint(['card_id'], ['rate_card.id'], name=op.f('fk_rate_incentive_card_id_rate_card')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rate_incentive'))
    )
    with op.batch_alter_table('rate_incentive', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_rate_incentive_card_id'), ['card_id'], unique=False)
