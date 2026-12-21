"""a contact email and phone on each workspace (sub-accounts and a company's customers)

Revision ID: f3d6b8c0e2a4
Revises: e2c5a7b9d1f3
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f3d6b8c0e2a4"
down_revision: Union[str, None] = "e2c5a7b9d1f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_workspaces", sa.Column("contact_email", sa.String(254), nullable=True))
    op.add_column("product_workspaces", sa.Column("contact_phone", sa.String(24), nullable=True))


def downgrade() -> None:
    op.drop_column("product_workspaces", "contact_phone")
    op.drop_column("product_workspaces", "contact_email")
