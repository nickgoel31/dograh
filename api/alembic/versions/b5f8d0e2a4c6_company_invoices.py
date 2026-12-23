"""a company's own invoice details, and who issued each invoice

Revision ID: b5f8d0e2a4c6
Revises: a4e7c9d1f3b5
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b5f8d0e2a4c6"
down_revision: Union[str, None] = "a4e7c9d1f3b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_resellers", sa.Column("invoice_details", sa.JSON, nullable=True))
    op.add_column("product_invoices", sa.Column("seller", sa.JSON, nullable=True))


def downgrade() -> None:
    op.drop_column("product_invoices", "seller")
    op.drop_column("product_resellers", "invoice_details")
