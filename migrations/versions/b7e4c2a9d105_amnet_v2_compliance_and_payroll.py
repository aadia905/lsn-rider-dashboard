"""Version 2: clients and rate cards, roster and attendance, compliance cases and gates, fleet handovers and fines,
the liability book, two-person payroll runs. Pay no longer comes from a typed-in salary: rider salary and recovery go.

Replaces an earlier draft of this revision that was never applied.

Revision ID: b7e4c2a9d105
Revises: a3c9e1f4b7d2
Create Date: 2026-12-17 18:45:00

"""
from alembic import op
import sqlalchemy as sa


revision = "b7e4c2a9d105"
down_revision = "a3c9e1f4b7d2"
branch_labels = None
depends_on = None


def upgrade():

    op.create_table('client',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('pay_frequency', sa.Enum('weekly', 'monthly', name='client_freq', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('orders_automatic', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.Column('working_days_week', sa.Integer(), server_default='6', nullable=False),
    sa.Column('working_days_month', sa.Integer(), server_default='26', nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_client')),
    sa.UniqueConstraint('market', 'name', name=op.f('uq_client_market'))
    )
    with op.batch_alter_table('client', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_client_market'), ['market'], unique=False)

    op.create_table('deduction_head',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('code', sa.String(length=32), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('priority', sa.Integer(), nullable=False),
    sa.Column('legal_basis', sa.Enum('listed', 'not_listed', 'not_allowed', name='head_basis', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('cap_kind', sa.Enum('wage_pct', 'wage_days', 'total_only', name='cap_kind', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('cap_value', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('consent', sa.String(length=60), nullable=False),
    sa.Column('schedule', sa.String(length=80), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_deduction_head')),
    sa.UniqueConstraint('market', 'code', name=op.f('uq_deduction_head_market'))
    )
    with op.batch_alter_table('deduction_head', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_deduction_head_market'), ['market'], unique=False)

    op.create_table('fuel_price',
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('month', sa.Date(), nullable=False),
    sa.Column('price', sa.Numeric(precision=6, scale=2), nullable=False),
    sa.PrimaryKeyConstraint('market', 'month', name=op.f('pk_fuel_price'))
    )
    op.create_table('gate_policy',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('condition', sa.String(length=40), nullable=False),
    sa.Column('roster', sa.Enum('block', 'warn', 'off', name='gate_roster', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('vehicle', sa.Enum('block', 'warn', 'off', name='gate_vehicle', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('payout', sa.Enum('paid', 'protected', 'held', name='gate_payout', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('platform_id', sa.Enum('block', 'warn', 'off', name='gate_platform', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('override_team', sa.String(length=20), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_gate_policy')),
    sa.UniqueConstraint('market', 'condition', name=op.f('uq_gate_policy_market'))
    )
    op.create_table('client_order',
    sa.Column('id', sa.BigInteger().with_variant(sa.Integer(), 'sqlite'), nullable=False),
    sa.Column('client_id', sa.Uuid(), nullable=False),
    sa.Column('order_ref', sa.String(length=60), nullable=False),
    sa.Column('order_date', sa.Date(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=False),
    sa.Column('mode', sa.Enum('biker', 'cyclist', 'walker', name='order_mode', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('store', sa.String(length=32), nullable=True),
    sa.ForeignKeyConstraint(['client_id'], ['client.id'], name=op.f('fk_client_order_client_id_client')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_client_order_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_client_order')),
    sa.UniqueConstraint('client_id', 'order_ref', name=op.f('uq_client_order_client_id'))
    )
    with op.batch_alter_table('client_order', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_client_order_client_id'), ['client_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_client_order_order_date'), ['order_date'], unique=False)
        batch_op.create_index(batch_op.f('ix_client_order_rider_id'), ['rider_id'], unique=False)

    op.create_table('daily_activity',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=False),
    sa.Column('client_id', sa.Uuid(), nullable=False),
    sa.Column('store', sa.String(length=32), nullable=True),
    sa.Column('work_date', sa.Date(), nullable=False),
    sa.Column('orders_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('rostered_minutes', sa.Integer(), server_default='0', nullable=False),
    sa.Column('login_minutes', sa.Integer(), server_default='0', nullable=False),
    sa.Column('idle_minutes', sa.Integer(), server_default='0', nullable=False),
    sa.Column('client_minutes', sa.Integer(), nullable=True),
    sa.Column('reconciliation', sa.Enum('matched', 'flagged', 'accepted', 'disputed', name='recon_state', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.CheckConstraint('orders_count >= 0', name=op.f('ck_daily_activity_orders_not_negative')),
    sa.ForeignKeyConstraint(['client_id'], ['client.id'], name=op.f('fk_daily_activity_client_id_client')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_daily_activity_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_daily_activity')),
    sa.UniqueConstraint('rider_id', 'client_id', 'work_date', name=op.f('uq_daily_activity_rider_id'))
    )
    with op.batch_alter_table('daily_activity', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_daily_activity_client_id'), ['client_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_daily_activity_rider_id'), ['rider_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_daily_activity_work_date'), ['work_date'], unique=False)

    op.create_table('gate_override',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=False),
    sa.Column('condition', sa.String(length=40), nullable=False),
    sa.Column('reason', sa.String(length=200), nullable=False),
    sa.Column('granted_by', sa.Uuid(), nullable=False),
    sa.Column('until', sa.Date(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_gate_override_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_gate_override'))
    )
    with op.batch_alter_table('gate_override', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_gate_override_rider_id'), ['rider_id'], unique=False)

    op.create_table('grievance',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=False),
    sa.Column('category', sa.Enum('pay', 'incentive', 'deduction', 'fine', 'roster', 'other', name='griev_cat', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('subject', sa.String(length=140), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('reply', sa.Text(), nullable=True),
    sa.Column('status', sa.Enum('open', 'resolved', name='griev_status', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_grievance_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_grievance'))
    )
    with op.batch_alter_table('grievance', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_grievance_rider_id'), ['rider_id'], unique=False)

    op.create_table('leave_request',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=False),
    sa.Column('start_date', sa.Date(), nullable=False),
    sa.Column('end_date', sa.Date(), nullable=False),
    sa.Column('paid', sa.Boolean(), nullable=False),
    sa.Column('status', sa.Enum('pending', 'approved', 'rejected', name='leave_status', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('notes', sa.String(length=200), nullable=True),
    sa.CheckConstraint('end_date >= start_date', name=op.f('ck_leave_request_leave_end_after_start')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_leave_request_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_leave_request'))
    )
    with op.batch_alter_table('leave_request', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_leave_request_rider_id'), ['rider_id'], unique=False)

    op.create_table('liability_item',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=False),
    sa.Column('head_code', sa.String(length=32), nullable=False),
    sa.Column('description', sa.String(length=140), nullable=False),
    sa.Column('original_amount', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('monthly_instalment', sa.Numeric(precision=10, scale=2), nullable=True),
    sa.Column('outstanding', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('start_date', sa.Date(), nullable=False),
    sa.Column('moratorium_days', sa.Integer(), nullable=False),
    sa.Column('consent_on_file', sa.Boolean(), nullable=False),
    sa.Column('status', sa.Enum('active', 'frozen', 'cleared', 'written_off', name='liab_status', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('writeoff_requested_by', sa.Uuid(), nullable=True),
    sa.Column('writeoff_approved_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint('original_amount >= 0', name=op.f('ck_liability_item_original_not_negative')),
    sa.CheckConstraint('outstanding >= 0', name=op.f('ck_liability_item_outstanding_not_negative')),
    sa.CheckConstraint('writeoff_approved_by IS NULL OR writeoff_approved_by != writeoff_requested_by', name=op.f('ck_liability_item_writeoff_four_eyes')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_liability_item_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_liability_item'))
    )
    with op.batch_alter_table('liability_item', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_liability_item_market'), ['market'], unique=False)
        batch_op.create_index(batch_op.f('ix_liability_item_rider_id'), ['rider_id'], unique=False)

    op.create_table('performance_flag',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=False),
    sa.Column('flag', sa.String(length=140), nullable=False),
    sa.Column('intervention', sa.String(length=140), nullable=True),
    sa.Column('action_plan', sa.String(length=140), nullable=True),
    sa.Column('review_date', sa.Date(), nullable=True),
    sa.Column('resolved', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_performance_flag_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_performance_flag'))
    )
    with op.batch_alter_table('performance_flag', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_performance_flag_rider_id'), ['rider_id'], unique=False)

    op.create_table('rate_card',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('client_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('mode', sa.Enum('biker', 'cyclist', 'walker', name='card_mode', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('store', sa.String(length=32), nullable=True),
    sa.Column('effective_from', sa.Date(), nullable=False),
    sa.Column('status', sa.Enum('draft', 'pending_approval', 'active', 'archived', name='card_status', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('submitted_by', sa.Uuid(), nullable=True),
    sa.Column('approved_by', sa.Uuid(), nullable=True),
    sa.Column('fixed_salary', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('rate_kind', sa.Enum('flat', 'buckets', name='rate_kind', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('per_order_rate', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('fuel_percent', sa.Numeric(precision=5, scale=2), nullable=True),
    sa.Column('fuel_baseline', sa.Numeric(precision=6, scale=2), nullable=True),
    sa.Column('mg_amount', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('mg_qualifying_days', sa.Integer(), nullable=False),
    sa.Column('attendance_incentive', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('attendance_target_days', sa.Integer(), nullable=False),
    sa.Column('milestone_orders', sa.Integer(), nullable=False),
    sa.Column('milestone_bonus', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.CheckConstraint('approved_by IS NULL OR submitted_by IS NULL OR approved_by != submitted_by', name=op.f('ck_rate_card_card_four_eyes')),
    sa.CheckConstraint('fixed_salary >= 0', name=op.f('ck_rate_card_fixed_not_negative')),
    sa.CheckConstraint('mg_amount >= 0', name=op.f('ck_rate_card_mg_not_negative')),
    sa.CheckConstraint('per_order_rate >= 0', name=op.f('ck_rate_card_rate_not_negative')),
    sa.ForeignKeyConstraint(['client_id'], ['client.id'], name=op.f('fk_rate_card_client_id_client')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rate_card'))
    )
    with op.batch_alter_table('rate_card', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_rate_card_client_id'), ['client_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_rate_card_market'), ['market'], unique=False)

    op.create_table('rider_client',
    sa.Column('rider_id', sa.Uuid(), nullable=False),
    sa.Column('client_id', sa.Uuid(), nullable=False),
    sa.Column('store', sa.String(length=32), nullable=True),
    sa.ForeignKeyConstraint(['client_id'], ['client.id'], name=op.f('fk_rider_client_client_id_client')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_rider_client_rider_id_rider')),
    sa.PrimaryKeyConstraint('rider_id', 'client_id', name=op.f('pk_rider_client'))
    )
    op.create_table('roster_shift',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=True),
    sa.Column('store', sa.String(length=32), nullable=False),
    sa.Column('mode', sa.Enum('biker', 'cyclist', 'walker', name='shift_mode', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('shift_date', sa.Date(), nullable=False),
    sa.Column('start', sa.String(length=5), nullable=False),
    sa.Column('end', sa.String(length=5), nullable=False),
    sa.Column('break_at', sa.String(length=5), nullable=True),
    sa.Column('published', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_roster_shift_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_roster_shift'))
    )
    with op.batch_alter_table('roster_shift', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_roster_shift_market'), ['market'], unique=False)
        batch_op.create_index(batch_op.f('ix_roster_shift_rider_id'), ['rider_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_roster_shift_shift_date'), ['shift_date'], unique=False)

    op.create_table('traffic_fine',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('fine_number', sa.String(length=60), nullable=False),
    sa.Column('plate', sa.String(length=40), nullable=False),
    sa.Column('fine_at', sa.DateTime(), nullable=False),
    sa.Column('amount', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=True),
    sa.Column('match_how', sa.String(length=120), nullable=False),
    sa.Column('status', sa.Enum('matched', 'unmatched', 'disputed', 'deduction_raised', 'waived', name='fine_status', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('dispute_note', sa.String(length=200), nullable=True),
    sa.CheckConstraint('amount >= 0', name=op.f('ck_traffic_fine_fine_not_negative')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_traffic_fine_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_traffic_fine')),
    sa.UniqueConstraint('market', 'fine_number', name=op.f('uq_traffic_fine_market'))
    )
    with op.batch_alter_table('traffic_fine', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_traffic_fine_market'), ['market'], unique=False)
        batch_op.create_index(batch_op.f('ix_traffic_fine_plate'), ['plate'], unique=False)
        batch_op.create_index(batch_op.f('ix_traffic_fine_rider_id'), ['rider_id'], unique=False)

    op.create_table('compliance_case',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=True),
    sa.Column('asset_id', sa.Uuid(), nullable=True),
    sa.Column('workflow', sa.Enum('visa', 'dl', 'ins', 'acc', 'leave', 'abs', 'exit', 'bike', name='case_wf', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('title', sa.String(length=140), nullable=False),
    sa.Column('detail', sa.String(length=240), nullable=True),
    sa.Column('stage', sa.Integer(), nullable=False),
    sa.Column('due_date', sa.Date(), nullable=True),
    sa.Column('owner_user', sa.Uuid(), nullable=True),
    sa.Column('status', sa.Enum('open', 'closed', name='case_status', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('source_key', sa.String(length=120), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('closed_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['asset_id'], ['asset.id'], name=op.f('fk_compliance_case_asset_id_asset')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_compliance_case_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_compliance_case')),
    sa.UniqueConstraint('source_key', name=op.f('uq_compliance_case_source_key'))
    )
    with op.batch_alter_table('compliance_case', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_compliance_case_asset_id'), ['asset_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_compliance_case_market'), ['market'], unique=False)
        batch_op.create_index(batch_op.f('ix_compliance_case_rider_id'), ['rider_id'], unique=False)

    op.create_table('damage_record',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('asset_id', sa.Uuid(), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=True),
    sa.Column('description', sa.String(length=120), nullable=False),
    sa.Column('event_date', sa.Date(), nullable=False),
    sa.Column('repair_cost', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('rider_charge', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('state', sa.Enum('pending', 'approved', 'insurance_claim', 'waived', name='damage_state', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('approved_at', sa.Date(), nullable=True),
    sa.CheckConstraint('repair_cost >= 0', name=op.f('ck_damage_record_repair_not_negative')),
    sa.CheckConstraint('rider_charge >= 0', name=op.f('ck_damage_record_charge_not_negative')),
    sa.ForeignKeyConstraint(['asset_id'], ['asset.id'], name=op.f('fk_damage_record_asset_id_asset')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_damage_record_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_damage_record'))
    )
    with op.batch_alter_table('damage_record', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_damage_record_asset_id'), ['asset_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_damage_record_rider_id'), ['rider_id'], unique=False)

    op.create_table('insurance_claim',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('market', sa.String(length=8), nullable=False),
    sa.Column('policy_label', sa.String(length=120), nullable=False),
    sa.Column('asset_id', sa.Uuid(), nullable=True),
    sa.Column('rider_id', sa.Uuid(), nullable=True),
    sa.Column('incident_date', sa.Date(), nullable=False),
    sa.Column('claimed_amount', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('recovered_amount', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('state', sa.Enum('to_file', 'filed', 'closed', name='claim_state', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.ForeignKeyConstraint(['asset_id'], ['asset.id'], name=op.f('fk_insurance_claim_asset_id_asset')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_insurance_claim_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_insurance_claim'))
    )
    with op.batch_alter_table('insurance_claim', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_insurance_claim_market'), ['market'], unique=False)

    op.create_table('payout_line',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('payout_id', sa.Uuid(), nullable=False),
    sa.Column('client_name', sa.String(length=80), nullable=False),
    sa.Column('kind', sa.Enum('fixed', 'orders', 'fuel', 'mg', 'incentive', name='line_kind', native_enum=False, create_constraint=True, length=20), nullable=False),
    sa.Column('label', sa.String(length=160), nullable=False),
    sa.Column('amount', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.ForeignKeyConstraint(['payout_id'], ['payout.id'], name=op.f('fk_payout_line_payout_id_payout')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_payout_line'))
    )
    with op.batch_alter_table('payout_line', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_payout_line_payout_id'), ['payout_id'], unique=False)

    op.create_table('rate_bucket',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('card_id', sa.Uuid(), nullable=False),
    sa.Column('min_opd', sa.Integer(), nullable=False),
    sa.Column('rate', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.ForeignKeyConstraint(['card_id'], ['rate_card.id'], name=op.f('fk_rate_bucket_card_id_rate_card')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_rate_bucket'))
    )
    with op.batch_alter_table('rate_bucket', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_rate_bucket_card_id'), ['card_id'], unique=False)

    op.create_table('vehicle_assignment',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('asset_id', sa.Uuid(), nullable=False),
    sa.Column('rider_id', sa.Uuid(), nullable=False),
    sa.Column('assigned_at', sa.DateTime(), nullable=False),
    sa.Column('returned_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['asset_id'], ['asset.id'], name=op.f('fk_vehicle_assignment_asset_id_asset')),
    sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_vehicle_assignment_rider_id_rider')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_vehicle_assignment'))
    )
    with op.batch_alter_table('vehicle_assignment', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_vehicle_assignment_asset_id'), ['asset_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_vehicle_assignment_rider_id'), ['rider_id'], unique=False)

    with op.batch_alter_table('asset', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('ck_asset_owner'), type_='check')  # more values than before
        batch_op.create_check_constraint(op.f('ck_asset_owner'), "owner IN ('lsn', 'operator', 'leased', 'partner', 'rider', 'unknown')")
        batch_op.drop_constraint(op.f('ck_asset_asset_type'), type_='check')  # more values than before
        batch_op.create_check_constraint(op.f('ck_asset_asset_type'), "type IN ('bike', 'ebike', 'cycle', 'car')")
        batch_op.add_column(sa.Column('odometer_km', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('service_due_km', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('insurance_expiry', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('registration_expiry', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('status', sa.Enum('ok', 'in_repair', 'retired', name='asset_status', native_enum=False, create_constraint=True, length=20), server_default='ok', nullable=False))

    with op.batch_alter_table('document_type', schema=None) as batch_op:
        batch_op.add_column(sa.Column('alert_days', sa.Integer(), server_default='30', nullable=False))

    with op.batch_alter_table('maintenance_event', schema=None) as batch_op:
        batch_op.add_column(sa.Column('odometer_km', sa.Integer(), nullable=True))

    with op.batch_alter_table('payout', schema=None) as batch_op:
        batch_op.add_column(sa.Column('held', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('flag', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('bank_status', sa.Enum('ready', 'exported', 'paid', 'rejected', 'held', name='bank_status', native_enum=False, create_constraint=True, length=20), server_default='ready', nullable=False))

    with op.batch_alter_table('payout_deduction', schema=None) as batch_op:
        batch_op.add_column(sa.Column('head_code', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('liability_id', sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column('asked', sa.Numeric(precision=10, scale=2), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('carried', sa.Numeric(precision=10, scale=2), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('held', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('remaining_after', sa.Numeric(precision=10, scale=2), nullable=True))
        batch_op.alter_column('name',
               existing_type=sa.VARCHAR(length=80),
               type_=sa.String(length=160),
               existing_nullable=False)

    with op.batch_alter_table('payout_period', schema=None) as batch_op:
        batch_op.add_column(sa.Column('frequency', sa.Enum('weekly', 'monthly', name='period_freq', native_enum=False, create_constraint=True, length=20), server_default='monthly', nullable=False))
        batch_op.add_column(sa.Column('state', sa.Enum('draft', 'calculated', 'approved', 'paid', name='run_state', native_enum=False, create_constraint=True, length=20), server_default='draft', nullable=False))
        batch_op.add_column(sa.Column('stale', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('prepared_by', sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column('prepared_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('approved_by', sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column('approved_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('send_back_note', sa.String(length=240), nullable=True))
        batch_op.drop_constraint(batch_op.f('uq_payout_period_market'), type_='unique')
        batch_op.create_unique_constraint('uq_payout_period_market_freq_start', ['market', 'frequency', 'start_date'])

    with op.batch_alter_table('rider', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('ck_rider_status'), type_='check')  # more values than before
        batch_op.create_check_constraint(op.f('ck_rider_status'), "status IN ('onboarding', 'active', 'on_hold', 'inactive', 'absconded', 'exited')")
        batch_op.add_column(sa.Column('staff_id', sa.String(length=24), nullable=True))
        batch_op.add_column(sa.Column('platform_id', sa.String(length=40), nullable=True))
        batch_op.add_column(sa.Column('phone_index', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('mode', sa.Enum('biker', 'cyclist', 'walker', name='rider_mode', native_enum=False, create_constraint=True, length=20), server_default='biker', nullable=False))
        batch_op.add_column(sa.Column('visa_sponsor', sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column('accommodation', sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column('emergency_contact_name', sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column('emergency_contact_phone', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('bank_name', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('iban', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('iban_verified', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('sim_assigned', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('bag_assigned', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('uniform_assigned', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('last_contact_date', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('exit_date', sa.Date(), nullable=True))
        batch_op.create_index(batch_op.f('ix_rider_phone_index'), ['phone_index'], unique=False)
        batch_op.create_unique_constraint(batch_op.f('uq_rider_platform_id'), ['platform_id'])
        batch_op.create_unique_constraint(batch_op.f('uq_rider_staff_id'), ['staff_id'])
        batch_op.drop_constraint(op.f('ck_rider_recovery_positive'), type_='check')
        batch_op.drop_constraint(op.f('ck_rider_salary_not_negative'), type_='check')
        batch_op.drop_constraint(op.f('ck_rider_salary_period'), type_='check')
        batch_op.drop_column('recovery_amount')
        batch_op.drop_column('salary_period')
        batch_op.drop_column('salary')
        batch_op.drop_column('recovery_start')

    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.add_column(sa.Column('team', sa.Enum('admin', 'ops', 'ops_lead', 'hr', 'finance', 'fleet', name='team', native_enum=False, create_constraint=True, length=20), server_default='admin', nullable=False))


    op.execute("UPDATE payout_period SET state = 'paid' WHERE closed_at IS NOT NULL")
    op.execute("UPDATE payout SET bank_status = 'paid' WHERE period_id IN (SELECT id FROM payout_period WHERE state = 'paid')")
    op.execute("UPDATE payout_deduction SET asked = amount")


def downgrade():

    op.execute("UPDATE asset SET type = 'bike' WHERE type = 'ebike'")
    op.execute("UPDATE asset SET owner = 'unknown' WHERE owner IN ('operator', 'leased')")
    op.execute("UPDATE rider SET status = 'inactive' WHERE status IN ('on_hold', 'absconded', 'exited')")
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('ck_user_team'), type_='check')
        batch_op.drop_column('team')

    with op.batch_alter_table('rider', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('ck_rider_status'), type_='check')
        batch_op.create_check_constraint(op.f('ck_rider_status'), "status IN ('onboarding', 'active', 'inactive')")
        batch_op.add_column(sa.Column('recovery_start', sa.DATE(), nullable=True))
        batch_op.add_column(sa.Column('salary', sa.NUMERIC(precision=10, scale=2), nullable=True))
        batch_op.add_column(sa.Column('salary_period', sa.Enum('monthly', 'yearly', name='salary_period', native_enum=False, create_constraint=True, length=20), nullable=False, server_default='monthly'))
        batch_op.add_column(sa.Column('recovery_amount', sa.NUMERIC(precision=10, scale=2), nullable=True))
        batch_op.create_check_constraint(op.f('ck_rider_salary_not_negative'), 'salary >= 0')
        batch_op.create_check_constraint(op.f('ck_rider_recovery_positive'), 'recovery_amount > 0')
        batch_op.drop_constraint(batch_op.f('uq_rider_staff_id'), type_='unique')
        batch_op.drop_constraint(batch_op.f('uq_rider_platform_id'), type_='unique')
        batch_op.drop_index(batch_op.f('ix_rider_phone_index'))
        batch_op.drop_column('exit_date')
        batch_op.drop_column('last_contact_date')
        batch_op.drop_column('uniform_assigned')
        batch_op.drop_column('bag_assigned')
        batch_op.drop_column('sim_assigned')
        batch_op.drop_column('iban_verified')
        batch_op.drop_column('iban')
        batch_op.drop_column('bank_name')
        batch_op.drop_column('emergency_contact_phone')
        batch_op.drop_column('emergency_contact_name')
        batch_op.drop_column('accommodation')
        batch_op.drop_column('visa_sponsor')
        batch_op.drop_constraint(op.f('ck_rider_rider_mode'), type_='check')
        batch_op.drop_column('mode')
        batch_op.drop_column('phone_index')
        batch_op.drop_column('platform_id')
        batch_op.drop_column('staff_id')

    with op.batch_alter_table('payout_period', schema=None) as batch_op:
        batch_op.drop_constraint('uq_payout_period_market_freq_start', type_='unique')
        batch_op.create_unique_constraint(batch_op.f('uq_payout_period_market'), ['market', 'start_date'])
        batch_op.drop_column('send_back_note')
        batch_op.drop_column('approved_at')
        batch_op.drop_column('approved_by')
        batch_op.drop_column('prepared_at')
        batch_op.drop_column('prepared_by')
        batch_op.drop_column('stale')
        batch_op.drop_constraint(op.f('ck_payout_period_run_state'), type_='check')
        batch_op.drop_column('state')
        batch_op.drop_constraint(op.f('ck_payout_period_period_freq'), type_='check')
        batch_op.drop_column('frequency')

    with op.batch_alter_table('payout_deduction', schema=None) as batch_op:
        batch_op.alter_column('name',
               existing_type=sa.String(length=160),
               type_=sa.VARCHAR(length=80),
               existing_nullable=False)
        batch_op.drop_column('remaining_after')
        batch_op.drop_column('held')
        batch_op.drop_column('carried')
        batch_op.drop_column('asked')
        batch_op.drop_column('liability_id')
        batch_op.drop_column('head_code')

    with op.batch_alter_table('payout', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('ck_payout_bank_status'), type_='check')
        batch_op.drop_column('bank_status')
        batch_op.drop_column('flag')
        batch_op.drop_column('held')

    with op.batch_alter_table('maintenance_event', schema=None) as batch_op:
        batch_op.drop_column('odometer_km')

    with op.batch_alter_table('document_type', schema=None) as batch_op:
        batch_op.drop_column('alert_days')

    with op.batch_alter_table('asset', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('ck_asset_owner'), type_='check')
        batch_op.create_check_constraint(op.f('ck_asset_owner'), "owner IN ('lsn', 'partner', 'rider', 'unknown')")
        batch_op.drop_constraint(op.f('ck_asset_asset_type'), type_='check')
        batch_op.create_check_constraint(op.f('ck_asset_asset_type'), "type IN ('bike', 'cycle', 'car')")
        batch_op.drop_constraint(op.f('ck_asset_asset_status'), type_='check')
        batch_op.drop_column('status')
        batch_op.drop_column('registration_expiry')
        batch_op.drop_column('insurance_expiry')
        batch_op.drop_column('service_due_km')
        batch_op.drop_column('odometer_km')

    with op.batch_alter_table('vehicle_assignment', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_vehicle_assignment_rider_id'))
        batch_op.drop_index(batch_op.f('ix_vehicle_assignment_asset_id'))

    op.drop_table('vehicle_assignment')
    with op.batch_alter_table('rate_bucket', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_rate_bucket_card_id'))

    op.drop_table('rate_bucket')
    with op.batch_alter_table('payout_line', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_payout_line_payout_id'))

    op.drop_table('payout_line')
    with op.batch_alter_table('insurance_claim', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_insurance_claim_market'))

    op.drop_table('insurance_claim')
    with op.batch_alter_table('damage_record', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_damage_record_rider_id'))
        batch_op.drop_index(batch_op.f('ix_damage_record_asset_id'))

    op.drop_table('damage_record')
    with op.batch_alter_table('compliance_case', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_compliance_case_rider_id'))
        batch_op.drop_index(batch_op.f('ix_compliance_case_market'))
        batch_op.drop_index(batch_op.f('ix_compliance_case_asset_id'))

    op.drop_table('compliance_case')
    with op.batch_alter_table('traffic_fine', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_traffic_fine_rider_id'))
        batch_op.drop_index(batch_op.f('ix_traffic_fine_plate'))
        batch_op.drop_index(batch_op.f('ix_traffic_fine_market'))

    op.drop_table('traffic_fine')
    with op.batch_alter_table('roster_shift', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_roster_shift_shift_date'))
        batch_op.drop_index(batch_op.f('ix_roster_shift_rider_id'))
        batch_op.drop_index(batch_op.f('ix_roster_shift_market'))

    op.drop_table('roster_shift')
    op.drop_table('rider_client')
    with op.batch_alter_table('rate_card', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_rate_card_market'))
        batch_op.drop_index(batch_op.f('ix_rate_card_client_id'))

    op.drop_table('rate_card')
    with op.batch_alter_table('performance_flag', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_performance_flag_rider_id'))

    op.drop_table('performance_flag')
    with op.batch_alter_table('liability_item', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_liability_item_rider_id'))
        batch_op.drop_index(batch_op.f('ix_liability_item_market'))

    op.drop_table('liability_item')
    with op.batch_alter_table('leave_request', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_leave_request_rider_id'))

    op.drop_table('leave_request')
    with op.batch_alter_table('grievance', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_grievance_rider_id'))

    op.drop_table('grievance')
    with op.batch_alter_table('gate_override', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_gate_override_rider_id'))

    op.drop_table('gate_override')
    with op.batch_alter_table('daily_activity', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_daily_activity_work_date'))
        batch_op.drop_index(batch_op.f('ix_daily_activity_rider_id'))
        batch_op.drop_index(batch_op.f('ix_daily_activity_client_id'))

    op.drop_table('daily_activity')
    with op.batch_alter_table('client_order', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_client_order_rider_id'))
        batch_op.drop_index(batch_op.f('ix_client_order_order_date'))
        batch_op.drop_index(batch_op.f('ix_client_order_client_id'))

    op.drop_table('client_order')
    op.drop_table('gate_policy')
    op.drop_table('fuel_price')
    with op.batch_alter_table('deduction_head', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_deduction_head_market'))

    op.drop_table('deduction_head')
    with op.batch_alter_table('client', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_client_market'))

    op.drop_table('client')
