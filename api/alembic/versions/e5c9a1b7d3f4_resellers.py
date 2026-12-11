"""reseller accounts for the product layer

Revision ID: e5c9a1b7d3f4
Revises: d4b8f6c2e0a3
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e5c9a1b7d3f4"
down_revision: Union[str, None] = "d4b8f6c2e0a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_resellers",
        sa.Column("workspace_id", sa.Integer(), sa.ForeignKey("product_workspaces.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("slug", sa.String(30), nullable=False, unique=True),
        sa.Column("custom_domain", sa.String(120), nullable=True, unique=True),
        sa.Column("domain_ok", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("brand_name", sa.String(60), nullable=False),
        sa.Column("logo_url", sa.String(500), nullable=True),
        sa.Column("primary_color", sa.String(9), nullable=True),
        sa.Column("accent_color", sa.String(9), nullable=True),
        sa.Column("support_email", sa.String(120), nullable=True),
        sa.Column("support_phone", sa.String(30), nullable=True),
        sa.Column("tagline", sa.String(140), nullable=True),
        sa.Column("default_rate", sa.Float(), nullable=True),
        sa.Column("powered_by", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("product_workspaces", sa.Column("reseller_workspace_id", sa.Integer(), sa.ForeignKey("product_workspaces.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_product_workspaces_reseller_workspace_id", "product_workspaces", ["reseller_workspace_id"])


def downgrade() -> None:
    op.drop_index("ix_product_workspaces_reseller_workspace_id", table_name="product_workspaces")
    op.drop_column("product_workspaces", "reseller_workspace_id")
    op.drop_table("product_resellers")
