"""Swarvo IVR: recordings a person plays instead of the voice

Revision ID: f4a5b6c7d8e9
Revises: e3f4a5b6c7d8
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f4a5b6c7d8e9"
down_revision: Union[str, None] = "e3f4a5b6c7d8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_ivr_audio",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("public_id", sa.String(24), nullable=False),
        sa.Column("workspace_id", sa.Integer(), sa.ForeignKey("product_workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_product_ivr_audio_public_id", "product_ivr_audio", ["public_id"], unique=True)
    op.create_index("ix_product_ivr_audio_workspace_id", "product_ivr_audio", ["workspace_id"])


def downgrade() -> None:
    op.drop_index("ix_product_ivr_audio_workspace_id", table_name="product_ivr_audio")
    op.drop_index("ix_product_ivr_audio_public_id", table_name="product_ivr_audio")
    op.drop_table("product_ivr_audio")
