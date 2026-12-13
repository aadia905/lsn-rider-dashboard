"""operators (active, mega), encrypted document files, rider birth date, upload flags

Revision ID: 8b2e4d6f1a93
Revises: 3f1a9c2d7b40
Create Date: 2026-12-13 20:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = '8b2e4d6f1a93'
down_revision = '3f1a9c2d7b40'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('user') as batch:
        batch.add_column(sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()))
        batch.add_column(sa.Column('is_super', sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table('rider') as batch:
        batch.add_column(sa.Column('date_of_birth', sa.Text(), nullable=True))
    with op.batch_alter_table('document_type') as batch:
        batch.add_column(sa.Column('rider_uploads', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column('password_protected', sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table('document') as batch:
        batch.add_column(sa.Column('file_data', sa.LargeBinary(), nullable=True))
        batch.add_column(sa.Column('file_type', sa.String(length=40), nullable=True))
        batch.add_column(sa.Column('file_name', sa.String(length=120), nullable=True))
        batch.add_column(sa.Column('file_uploaded_at', sa.DateTime(), nullable=True))
        batch.add_column(sa.Column('file_uploaded_by', sa.Uuid(), nullable=True))
    # Existing databases: riders upload medical tests and licences; contracts download locked.
    op.execute("UPDATE document_type SET rider_uploads = true WHERE name IN ('Medical test', 'Driving licence')")
    op.execute("UPDATE document_type SET password_protected = true WHERE name = 'Employment contract'")


def downgrade():
    with op.batch_alter_table('document') as batch:
        for column in ('file_uploaded_by', 'file_uploaded_at', 'file_name', 'file_type', 'file_data'):
            batch.drop_column(column)
    with op.batch_alter_table('document_type') as batch:
        batch.drop_column('password_protected')
        batch.drop_column('rider_uploads')
    with op.batch_alter_table('rider') as batch:
        batch.drop_column('date_of_birth')
    with op.batch_alter_table('user') as batch:
        batch.drop_column('is_super')
        batch.drop_column('active')
