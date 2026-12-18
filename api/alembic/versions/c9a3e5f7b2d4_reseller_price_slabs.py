"""reseller price slabs for AI voice and IVR

Revision ID: c9a3e5f7b2d4
Revises: b8f2d4e6a1c3
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c9a3e5f7b2d4"
down_revision: Union[str, None] = "b8f2d4e6a1c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_resellers", sa.Column("voice_slabs", sa.JSON(), nullable=True))
    op.add_column("product_resellers", sa.Column("ivr_slabs", sa.JSON(), nullable=True))
    op.add_column("product_billing_settings", sa.Column("ivr_locked_rate", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("product_billing_settings", "ivr_locked_rate")
    op.drop_column("product_resellers", "ivr_slabs")
    op.drop_column("product_resellers", "voice_slabs")
