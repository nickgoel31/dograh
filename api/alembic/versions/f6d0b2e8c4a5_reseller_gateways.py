"""reseller payment accounts and the payments taken through them

Revision ID: f6d0b2e8c4a5
Revises: e5c9a1b7d3f4
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f6d0b2e8c4a5"
down_revision: Union[str, None] = "e5c9a1b7d3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_reseller_gateways",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("workspace_id", sa.Integer(), sa.ForeignKey("product_workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("secrets", sa.Text(), nullable=False),
        sa.Column("sandbox", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("workspace_id", "provider", name="uq_reseller_gateway"),
    )
    op.add_column("product_payments", sa.Column("via_workspace_id", sa.Integer(), nullable=True))
    op.add_column("product_payments", sa.Column("provider_ref", sa.String(80), nullable=True))


def downgrade() -> None:
    op.drop_column("product_payments", "provider_ref")
    op.drop_column("product_payments", "via_workspace_id")
    op.drop_table("product_reseller_gateways")
