"""IVR campaigns can be made to start by themselves at a set time

Revision ID: d4b8f6c2e0a3
Revises: c3a7e5b1d9f2
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d4b8f6c2e0a3"
down_revision: Union[str, None] = "c3a7e5b1d9f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_ivr_campaigns", sa.Column("start_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("product_ivr_campaigns", "start_at")
