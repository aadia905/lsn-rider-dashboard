"""API key scopes, rider uploads waiting beside a verified document, fine numbers unique per market

Revision ID: d9f3a7b25e61
Revises: c7e4a2b9d150
Create Date: 2026-12-15 12:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'd9f3a7b25e61'
down_revision = 'c7e4a2b9d150'
branch_labels = None
depends_on = None

STATE_CHECK = op.f('ck_document_state')
ALL_KINDS = 'orders,attendance,fines,roster,locations'  # keys made before scopes keep working for everything


def upgrade():
    with op.batch_alter_table('api_key', schema=None) as batch_op:
        batch_op.add_column(sa.Column('kinds', sa.String(length=120), server_default=ALL_KINDS, nullable=False))
    with op.batch_alter_table('document', schema=None) as batch_op:
        batch_op.drop_constraint(STATE_CHECK, type_='check')
        batch_op.create_check_constraint(STATE_CHECK, "state IN ('current', 'superseded', 'revoked', 'pending')")
    with op.batch_alter_table('traffic_fine', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('uq_traffic_fine_fine_number'), type_='unique')
        batch_op.create_unique_constraint(op.f('uq_traffic_fine_market'), ['market', 'fine_number'])


def downgrade():
    with op.batch_alter_table('traffic_fine', schema=None) as batch_op:
        batch_op.drop_constraint(op.f('uq_traffic_fine_market'), type_='unique')
        batch_op.create_unique_constraint(op.f('uq_traffic_fine_fine_number'), ['fine_number'])
    op.execute("UPDATE document SET state = 'superseded' WHERE state = 'pending'")
    with op.batch_alter_table('document', schema=None) as batch_op:
        batch_op.drop_constraint(STATE_CHECK, type_='check')
        batch_op.create_check_constraint(STATE_CHECK, "state IN ('current', 'superseded', 'revoked')")
    with op.batch_alter_table('api_key', schema=None) as batch_op:
        batch_op.drop_column('kinds')
