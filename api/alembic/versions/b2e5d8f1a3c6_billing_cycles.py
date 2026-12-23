"""30 or 60 second billing for resellers and their customers

Revision ID: b2e5d8f1a3c6
Revises: a1f4c7e9b2d5
"""

import sqlalchemy as sa
from alembic import op

revision = "b2e5d8f1a3c6"
down_revision = "a1f4c7e9b2d5"
branch_labels = None
depends_on = None

COLUMNS = [("organizations", "wholesale_pulse"), ("organizations", "wholesale_ivr_pulse"), ("product_resellers", "voice_pulse"), ("product_resellers", "ivr_pulse")]


def upgrade() -> None:
    for table, column in COLUMNS:
        op.add_column(table, sa.Column(column, sa.Integer(), nullable=True))


def downgrade() -> None:
    for table, column in reversed(COLUMNS):
        op.drop_column(table, column)
