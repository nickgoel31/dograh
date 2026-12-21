"""the one-by-one dialer on a menu's Try it panel

Revision ID: e2c5a7b9d1f3
Revises: d1b4f6a8c0e2
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e2c5a7b9d1f3"
down_revision: Union[str, None] = "d1b4f6a8c0e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_ivr_dials",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("public_id", sa.String(24), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("ivr_id", sa.Integer(), sa.ForeignKey("product_ivrs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("to_number", sa.String(32), nullable=False),
        sa.Column("from_number", sa.String(32), nullable=False, server_default=""),
        sa.Column("name", sa.String(80), nullable=True),
        sa.Column("status", sa.String(12), nullable=False, server_default="calling"),
        sa.Column("reason", sa.String(300), nullable=True),
        sa.Column("call_uuid", sa.String(64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ringing_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seconds", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_product_ivr_dials_public_id", "product_ivr_dials", ["public_id"], unique=True)
    op.create_index("ix_product_ivr_dials_workspace_id", "product_ivr_dials", ["workspace_id"])


def downgrade() -> None:
    op.drop_index("ix_product_ivr_dials_workspace_id", table_name="product_ivr_dials")
    op.drop_index("ix_product_ivr_dials_public_id", table_name="product_ivr_dials")
    op.drop_table("product_ivr_dials")
