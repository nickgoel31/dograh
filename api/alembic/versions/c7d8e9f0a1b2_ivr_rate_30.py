"""A separate IVR price per minute for lines billed every 30 seconds

Revision ID: c7d8e9f0a1b2
Revises: b6c7d8e9f0a1
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c7d8e9f0a1b2"
down_revision: Union[str, None] = "b6c7d8e9f0a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_billing_settings", sa.Column("ivr_rate_30", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("product_billing_settings", "ivr_rate_30")
