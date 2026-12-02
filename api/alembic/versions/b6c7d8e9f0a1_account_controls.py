"""Account controls: what a sub-account may see and use, and per-account prices per minute

Revision ID: b6c7d8e9f0a1
Revises: a5b6c7d8e9f0
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b6c7d8e9f0a1"
down_revision: Union[str, None] = "a5b6c7d8e9f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for name, default in (("show_pricing", "true"), ("show_wallet", "true"), ("use_parent_numbers", "false")):
        op.add_column("product_workspaces", sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.text(default)))
    op.add_column("product_billing_settings", sa.Column("voice_rate", sa.Float(), nullable=True))
    op.add_column("product_billing_settings", sa.Column("ivr_rate", sa.Float(), nullable=True))
    # Sub-accounts that already exist get the new defaults for sub-accounts: no prices, no wallet, the main account's numbers for outbound.
    op.execute("UPDATE product_workspaces SET show_pricing = false, show_wallet = false, use_parent_numbers = true WHERE parent_workspace_id IS NOT NULL")


def downgrade() -> None:
    op.drop_column("product_billing_settings", "ivr_rate")
    op.drop_column("product_billing_settings", "voice_rate")
    for name in ("use_parent_numbers", "show_wallet", "show_pricing"):
        op.drop_column("product_workspaces", name)
