"""One invoice per payment

Revision ID: d8b1c3e5f7a9
Revises: c6a9e1f3b5d7
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d8b1c3e5f7a9"
down_revision: Union[str, None] = "c6a9e1f3b5d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_invoices", sa.Column("order_id", sa.String(64), nullable=True))
    op.drop_constraint("uq_product_invoice_period", "product_invoices", type_="unique")
    op.create_index("uq_product_invoice_month", "product_invoices", ["workspace_id", "period"], unique=True, postgresql_where=sa.text("order_id IS NULL"))
    op.create_index("uq_product_invoice_order", "product_invoices", ["order_id"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_product_invoice_order", "product_invoices")
    op.drop_index("uq_product_invoice_month", "product_invoices")
    op.create_unique_constraint("uq_product_invoice_period", "product_invoices", ["workspace_id", "period"])
    op.drop_column("product_invoices", "order_id")
