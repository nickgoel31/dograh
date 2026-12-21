"""which ad brought a sign-up (utm tags saved with the account)

Revision ID: d1b4f6a8c0e2
Revises: c9a3e5f7b2d4
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d1b4f6a8c0e2"
down_revision: Union[str, None] = "c9a3e5f7b2d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_user_profiles", sa.Column("signup_attribution", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("product_user_profiles", "signup_attribution")
