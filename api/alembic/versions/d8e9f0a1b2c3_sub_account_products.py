"""Which products a sub-account may use (voice agents, chat agents, IVR, the Swarvo API)

Revision ID: d8e9f0a1b2c3
Revises: c7d8e9f0a1b2
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d8e9f0a1b2c3"
down_revision: Union[str, None] = "c7d8e9f0a1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_workspaces", sa.Column("products", sa.JSON(), nullable=True))  # empty: every product


def downgrade() -> None:
    op.drop_column("product_workspaces", "products")
