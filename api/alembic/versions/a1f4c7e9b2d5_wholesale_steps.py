"""price steps for what a reseller pays

Revision ID: a1f4c7e9b2d5
Revises: d8b1c3e5f7a9
"""

import sqlalchemy as sa
from alembic import op

revision = "a1f4c7e9b2d5"
down_revision = "d8b1c3e5f7a9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("organizations", sa.Column("wholesale_slabs", sa.JSON(), nullable=True))
    op.add_column("organizations", sa.Column("wholesale_ivr_slabs", sa.JSON(), nullable=True))
    op.add_column("organizations", sa.Column("wholesale_ivr_rate", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("organizations", "wholesale_ivr_rate")
    op.drop_column("organizations", "wholesale_ivr_slabs")
    op.drop_column("organizations", "wholesale_slabs")
