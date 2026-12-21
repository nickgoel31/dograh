"""manual UPI/QR payments: payee details and customer payment claims

Revision ID: a4e7c9d1f3b5
Revises: f3d6b8c0e2a4
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a4e7c9d1f3b5"
down_revision: Union[str, None] = "f3d6b8c0e2a4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_manual_pay",
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("product_workspaces.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("upi_id", sa.String(80)), sa.Column("payee_name", sa.String(80)), sa.Column("qr_image", sa.Text), sa.Column("note", sa.String(300)),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()), sa.Column("updated_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "product_pay_claims",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("public_id", sa.String(32), nullable=False, unique=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("product_workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("to_workspace_id", sa.Integer, sa.ForeignKey("product_workspaces.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amount", sa.Float, nullable=False), sa.Column("reference", sa.String(60)), sa.Column("screenshot", sa.Text),
        sa.Column("status", sa.String(10), nullable=False, server_default="pending"), sa.Column("decided_amount", sa.Float), sa.Column("decision_note", sa.String(200)),
        sa.Column("created_by", sa.Integer), sa.Column("created_at", sa.DateTime(timezone=True)), sa.Column("decided_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_product_pay_claims_workspace_id", "product_pay_claims", ["workspace_id"])
    op.create_index("ix_product_pay_claims_to_workspace_id", "product_pay_claims", ["to_workspace_id"])


def downgrade() -> None:
    op.drop_table("product_pay_claims")
    op.drop_table("product_manual_pay")
