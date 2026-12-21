"""People who belong to someone else's account must not hear from Swarvo.

A *quiet* person is one whose every workspace is a sub-account or a company's customer (a white-label sign-up). They get no email from us about login,
passwords, verification, receipts or alerts, and no WhatsApp code from us. The main account or company looks after them. Someone who also has their own
self-serve account (like the company's owner) is not quiet.
"""

from __future__ import annotations

from sqlalchemy import select

from api.db.models import UserModel
from api.db.product_models import ProductMembershipModel, ProductWorkspaceModel


async def is_quiet_user(session, user_id: int) -> bool:
    rows = (await session.execute(select(ProductWorkspaceModel.parent_workspace_id, ProductWorkspaceModel.reseller_workspace_id)
                                  .join(ProductMembershipModel, ProductMembershipModel.workspace_id == ProductWorkspaceModel.id)
                                  .where(ProductMembershipModel.user_id == user_id))).all()
    return bool(rows) and all(p is not None or r is not None for p, r in rows)


async def is_quiet_email(email: str) -> bool:
    """Used by the mailer for every email it is about to send. Any problem looking it up means "send as usual"."""
    try:
        from api.product.deps import session_factory

        async with session_factory()() as s:
            uid = await s.scalar(select(UserModel.id).where(UserModel.email == (email or "").strip().lower()).limit(1))
            return uid is not None and await is_quiet_user(s, uid)
    except Exception:  # noqa: BLE001
        return False


def workspace_is_quiet(ws: ProductWorkspaceModel) -> bool:
    return ws.parent_workspace_id is not None or ws.reseller_workspace_id is not None
