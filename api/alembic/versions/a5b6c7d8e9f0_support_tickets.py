"""Support requests: topic, status, source and the team's reply

Revision ID: a5b6c7d8e9f0
Revises: f4a5b6c7d8e9
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a5b6c7d8e9f0"
down_revision: Union[str, None] = "f4a5b6c7d8e9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_support_messages", sa.Column("topic", sa.String(24), nullable=True))
    op.add_column("product_support_messages", sa.Column("status", sa.String(8), nullable=False, server_default="open"))
    op.add_column("product_support_messages", sa.Column("source", sa.String(8), nullable=False, server_default="form"))
    op.add_column("product_support_messages", sa.Column("reply", sa.String(2000), nullable=True))
    op.add_column("product_support_messages", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for c in ("updated_at", "reply", "source", "status", "topic"):
        op.drop_column("product_support_messages", c)
