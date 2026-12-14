"""ivr calls remember when the phone provider says they ended

Revision ID: a7e1c3d5b9f2
Revises: f6d0b2e8c4a5
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a7e1c3d5b9f2"
down_revision: Union[str, None] = "f6d0b2e8c4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_ivr_calls", sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("product_ivr_calls", "ended_at")
