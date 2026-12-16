"""staged files: operators upload many scans at once, then match each to a rider's document

Revision ID: b6d2f8a1c4e9
Revises: b6d2e8f4a1c9
Create Date: 2026-12-14 18:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'b6d2f8a1c4e9'
down_revision = 'b6d2e8f4a1c9'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'staged_file',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('uploaded_by', sa.Uuid(), nullable=False),
        sa.Column('uploaded_at', sa.DateTime(), nullable=False),
        sa.Column('rider_id', sa.Uuid(), nullable=True),
        sa.Column('file_data', sa.LargeBinary(), nullable=False),
        sa.Column('file_type', sa.String(length=40), nullable=False),
        sa.Column('file_name', sa.String(length=120), nullable=False),
        sa.Column('file_size', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['uploaded_by'], ['user.id'], name=op.f('fk_staged_file_uploaded_by_user'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['rider_id'], ['rider.id'], name=op.f('fk_staged_file_rider_id_rider'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_staged_file')),
    )
    op.create_index(op.f('ix_staged_file_uploaded_by'), 'staged_file', ['uploaded_by'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_staged_file_uploaded_by'), table_name='staged_file')
    op.drop_table('staged_file')
