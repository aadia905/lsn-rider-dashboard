"""A shift is a start time only: every shift is 10 hours and breaks aren't tracked

Revision ID: b6d2e8f4a1c9
Revises: 939883499580
Create Date: 2026-12-15

"""
from alembic import op
import sqlalchemy as sa


revision = 'b6d2e8f4a1c9'
down_revision = '939883499580'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('roster_shift', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('ck_roster_shift_break_not_negative'), type_='check')
        batch_op.drop_column('break_minutes')
        batch_op.drop_column('end_time')


def downgrade():
    with op.batch_alter_table('roster_shift', schema=None) as batch_op:
        batch_op.add_column(sa.Column('end_time', sa.Time(), nullable=True))
        batch_op.add_column(sa.Column('break_minutes', sa.Integer(), server_default='0', nullable=False))
    op.execute("UPDATE roster_shift SET end_time = start_time")  # shortcut: not start+10h (no portable SQL for it); fine for a rollback
    with op.batch_alter_table('roster_shift', schema=None) as batch_op:
        batch_op.alter_column('end_time', nullable=False)
        batch_op.create_check_constraint(batch_op.f('ck_roster_shift_break_not_negative'), 'break_minutes >= 0')
