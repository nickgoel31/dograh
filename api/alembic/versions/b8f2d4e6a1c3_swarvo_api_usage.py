"""swarvo api: speech usage, and a person's main product

Revision ID: b8f2d4e6a1c3
Revises: a7e1c3d5b9f2
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b8f2d4e6a1c3"
down_revision: Union[str, None] = "a7e1c3d5b9f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_tts_usage",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("workspace_id", sa.Integer(), sa.ForeignKey("product_workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key_id", sa.Integer(), sa.ForeignKey("product_api_keys.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source", sa.String(8), nullable=False),
        sa.Column("voice", sa.String(60), nullable=False),
        sa.Column("chars", sa.Integer(), nullable=False),
        sa.Column("seconds", sa.Float(), nullable=False),
        sa.Column("cost", sa.Float(), nullable=False),
        sa.Column("promo", sa.String(80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_product_tts_usage_ws", "product_tts_usage", ["workspace_id", "created_at"])
    op.add_column("product_user_profiles", sa.Column("home_product", sa.String(12), nullable=True))


def downgrade() -> None:
    op.drop_column("product_user_profiles", "home_product")
    op.drop_index("ix_product_tts_usage_ws", table_name="product_tts_usage")
    op.drop_table("product_tts_usage")
