"""Sedan: a fourth way to work, next to biker, cyclist and walker.

Revision ID: a8f4c2e6d913
Revises: f6b3d8e1a425
Create Date: 2026-12-18
"""
from alembic import op

revision = "a8f4c2e6d913"
down_revision = "f6b3d8e1a425"
branch_labels = None
depends_on = None

COLUMNS = [("rider", "rider_mode"), ("roster_shift", "shift_mode"), ("client_order", "order_mode"), ("rate_card", "card_mode")]


def _modes(modes: str) -> None:
    for table, enum in COLUMNS:
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(op.f(f"ck_{table}_{enum}"), type_="check")
            batch.create_check_constraint(op.f(f"ck_{table}_{enum}"), f"mode IN ({modes})")


def upgrade():
    _modes("'biker', 'cyclist', 'walker', 'sedan'")


def downgrade():
    for table, _ in COLUMNS:
        op.execute(f"UPDATE {table} SET mode = 'biker' WHERE mode = 'sedan'")
    _modes("'biker', 'cyclist', 'walker'")
