"""GST charged on top of online top-ups

Revision ID: c6a9e1f3b5d7
Revises: b5f8d0e2a4c6
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c6a9e1f3b5d7"
down_revision: Union[str, None] = "b5f8d0e2a4c6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_payments", sa.Column("tax", sa.Float, nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("product_payments", "tax")
