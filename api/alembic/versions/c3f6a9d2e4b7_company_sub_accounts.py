"""sub-accounts of a reseller's customers belong to that reseller

Revision ID: c3f6a9d2e4b7
Revises: b2e5d8f1a3c6
"""

from alembic import op

revision = "c3f6a9d2e4b7"
down_revision = "b2e5d8f1a3c6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        UPDATE product_workspaces AS child SET reseller_workspace_id = parent.reseller_workspace_id
        FROM product_workspaces AS parent
        WHERE child.parent_workspace_id = parent.id AND child.reseller_workspace_id IS NULL AND parent.reseller_workspace_id IS NOT NULL
    """)
    op.execute("""
        UPDATE organizations SET parent_org_id = company.live_org_id, hide_model_details = true
        FROM product_workspaces AS child, product_workspaces AS company
        WHERE organizations.id = child.live_org_id AND child.parent_workspace_id IS NOT NULL AND company.id = child.reseller_workspace_id
    """)


def downgrade() -> None:
    pass  # the link is correct data; nothing to undo
