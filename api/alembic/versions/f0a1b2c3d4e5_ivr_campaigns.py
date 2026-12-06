"""Campaigns that play a Swarvo IVR menu to a list of people

Revision ID: f0a1b2c3d4e5
Revises: e9f0a1b2c3d4
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f0a1b2c3d4e5"
down_revision: Union[str, None] = "e9f0a1b2c3d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_ivr_campaigns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("public_id", sa.String(24), nullable=False),
        sa.Column("workspace_id", sa.Integer(), sa.ForeignKey("product_workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ivr_id", sa.Integer(), sa.ForeignKey("product_ivrs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("timezone", sa.String(40), nullable=False),
        sa.Column("slots", sa.JSON(), nullable=False),
        sa.Column("retry", sa.JSON(), nullable=False),
        sa.Column("number_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_product_ivr_campaigns_public_id", "product_ivr_campaigns", ["public_id"], unique=True)
    op.create_index("ix_product_ivr_campaigns_workspace_id", "product_ivr_campaigns", ["workspace_id"])
    op.create_index("ix_product_ivr_campaigns_ivr_id", "product_ivr_campaigns", ["ivr_id"])
    op.create_table(
        "product_ivr_campaign_contacts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("product_ivr_campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("phone", sa.String(24), nullable=False),
        sa.Column("vars", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("call_uuid", sa.String(64), nullable=True),
    )
    op.create_index("ix_product_ivr_campaign_contacts_campaign_id", "product_ivr_campaign_contacts", ["campaign_id"])
    op.create_index("ix_ivr_camp_contacts_state", "product_ivr_campaign_contacts", ["campaign_id", "status"])


def downgrade() -> None:
    op.drop_table("product_ivr_campaign_contacts")
    op.drop_table("product_ivr_campaigns")
