"""Sub-accounts: workspaces run under a parent account (an agency, a company with branches, a reseller's clients).

A sub-account is a normal workspace with its own agents, numbers, voices, knowledge, team and settings. What is different:
  * It can share the parent's wallet: it has no balance of its own, its calls are paid from the parent's wallet, at the parent's price and
    billing cycle (see wallet_service._record_shared). It can instead keep its own wallet.
  * The parent can cap what a sub-account may use each month (minutes and money), pause it, and see its usage in one rollup (also as a CSV).
  * The owners and admins of the parent can open every sub-account without being added to each (service.list_workspaces).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

from sqlalchemy import select

from api.db.models import OrganizationModel
from api.db.product_models import ProductResellerModel, ProductWorkspaceModel
from api.product import audit
from api.product.errors import product_error
from api.product import billing as bl
from api.product.notifications import notify
from api.product.service import create_workspace
from api.services.billing import wallet_service

MODES = ("shared", "own")


async def dialing_orgs(session, ws: ProductWorkspaceModel) -> list[int]:
    """Whose phone numbers this workspace may place Live calls from: its own, then the main account's when this is a sub-account allowed to use them."""
    orgs = [ws.live_org_id]
    if ws.parent_workspace_id and ws.use_parent_numbers:
        parent = await session.get(ProductWorkspaceModel, ws.parent_workspace_id)
        if parent is not None:
            orgs.append(parent.live_org_id)
    return orgs


def sees_wallet(ws: ProductWorkspaceModel) -> bool:
    """A main account always sees its wallet. A sub-account sees one only if the platform owner switched it on."""
    return ws.parent_workspace_id is None or bool(ws.show_wallet)


def sees_pricing(ws: ProductWorkspaceModel) -> bool:
    """Prices per call and per minute: always for a main account, for a sub-account only when switched on."""
    return ws.parent_workspace_id is None or bool(ws.show_pricing)


PRODUCTS = ("voice", "chat", "ivr", "api")  # voice agents, chat agents, Swarvo IVR, the Swarvo API
PRODUCT_NAMES = {"voice": "Voice Agents", "chat": "Chat Agents", "ivr": "Swarvo IVR", "api": "Swarvo API"}


def products_of(ws: ProductWorkspaceModel) -> list[str]:
    """The products this workspace may use. A main account has all of them; a sub-account the ones it was given (none given: all)."""
    chosen = [p for p in (ws.products or []) if p in PRODUCTS] if (ws.parent_workspace_id is not None or ws.reseller_workspace_id is not None) else []
    return chosen or list(PRODUCTS)


def has_product(ws: ProductWorkspaceModel, product: str) -> bool:
    return product in products_of(ws)


def clean_products(values: list[str] | None) -> list[str] | None:
    """A list to store: known products only, in a fixed order. All of them (or none) is stored as None, which means every product."""
    if values is None:
        return None
    picked = [p for p in PRODUCTS if p in set(values)]
    if not picked:
        raise product_error(400, "no_products", "Give the sub-account at least one product.")
    return None if len(picked) == len(PRODUCTS) else picked


def max_sub_accounts() -> int:
    return int(os.getenv("PRODUCT_MAX_SUBACCOUNTS", "50"))


async def children(session, parent: ProductWorkspaceModel) -> list[ProductWorkspaceModel]:
    return list((await session.scalars(select(ProductWorkspaceModel).where(ProductWorkspaceModel.parent_workspace_id == parent.id).order_by(ProductWorkspaceModel.id))).all())


async def child_of(session, parent: ProductWorkspaceModel, public_id: str) -> ProductWorkspaceModel | None:
    return await session.scalar(select(ProductWorkspaceModel).where(ProductWorkspaceModel.public_id == public_id, ProductWorkspaceModel.parent_workspace_id == parent.id))


def apply(org: OrganizationModel, parent: ProductWorkspaceModel, ws: ProductWorkspaceModel, *, mode: str | None = None, cap_value=..., cap_minutes=..., max_concurrent=...) -> None:
    """Set a sub-account's billing mode and limits on its Live organization (`...` means leave as it is; None clears)."""
    if mode is not None:
        ws.billing_mode = mode
        org.wallet_org_id = parent.live_org_id if mode == "shared" else None
        if mode == "shared":
            org.wallet_enabled = False  # nothing of its own to bill
    if cap_value is not ...:
        org.wallet_cap_value = cap_value
    if cap_minutes is not ...:
        org.wallet_cap_minutes = cap_minutes
    if max_concurrent is not ...:
        org.concurrency_limit = max_concurrent


async def create(session, parent: ProductWorkspaceModel, user, name: str, *, mode: str = "shared", cap_value=None, cap_minutes=None, max_concurrent=None, products: list[str] | None = None) -> ProductWorkspaceModel:
    ws = await create_workspace(session, user, name, parent_id=parent.id)
    ws.products = clean_products(products)
    ws.show_pricing, ws.show_wallet, ws.use_parent_numbers = False, False, True  # the safe starting point; the platform owner can change it
    org = await session.get(OrganizationModel, ws.live_org_id)
    top = await parent_limit(session, parent)
    apply(org, parent, ws, mode=mode, cap_value=cap_value, cap_minutes=cap_minutes, max_concurrent=max_concurrent if max_concurrent is not None else top)
    if parent.reseller_workspace_id is not None:  # a company's customer: the sub-account belongs to the same company, at its prices
        from api.product import resellers

        company = await session.get(ProductResellerModel, parent.reseller_workspace_id)
        if company is not None:
            await resellers.attach_customer(session, ws, company)
    await audit.record(session, parent.id, user.id, "sub_account.created", ws.public_id, {"name": ws.name, "billing": mode})
    await audit.record(session, ws.id, user.id, "sub_account.created", parent.public_id, {"parent": parent.name})
    await session.flush()
    return ws


async def parent_limit(session, parent: ProductWorkspaceModel) -> int | None:
    """How many calls the main account may run at once, as set by the platform owner (None = the platform default)."""
    org = await session.get(OrganizationModel, parent.live_org_id)
    return org.concurrency_limit if org is not None else None


async def check_concurrency(session, parent: ProductWorkspaceModel, value: int | None) -> None:
    """A sub-account may not be given more simultaneous calls than its main account has."""
    top = await parent_limit(session, parent)
    if top is not None and value is not None and value > top:
        raise product_error(400, "over_parent_limit", f"The main account can run {top} calls at once, so a sub-account can't have more than that.")


async def clamp_children(session, parent: ProductWorkspaceModel, limit: int | None) -> int:
    """When the main account's limit is set or lowered, no sub-account keeps a bigger one (an unset one becomes the main account's limit). Returns how many changed."""
    if limit is None:
        return 0
    n = 0
    for w in await children(session, parent):
        org = await session.get(OrganizationModel, w.live_org_id)
        if org is not None and (org.concurrency_limit is None or org.concurrency_limit > limit):
            org.concurrency_limit = limit
            n += 1
    return n


async def set_paused(session, ws: ProductWorkspaceModel, paused: bool) -> None:
    ws.suspended = paused
    org = await session.get(OrganizationModel, ws.live_org_id)
    org.calls_paused = paused
    test = await session.get(OrganizationModel, ws.test_org_id)
    if test is not None:
        test.calls_paused = paused


async def month_numbers(session, ws: ProductWorkspaceModel, now: datetime | None = None) -> tuple[float, float]:
    """(minutes, value) this calendar month, the same figures the caps are checked against."""
    return await wallet_service.month_usage(session, ws.live_org_id, now or datetime.now(UTC))


async def rollup(session, parent: ProductWorkspaceModel, period: str | None = None) -> dict:
    """Each sub-account's calls, minutes and value for a month (YYYY-MM, default this month), with totals."""
    period = period or bl.current_period()
    start, end = bl.month_bounds(period)
    rows, tm, tv, tc = [], 0.0, 0.0, 0
    for w in await children(session, parent):
        entries = await bl.usage_entries(session, w.live_org_id, start, end)
        m, v = round(sum(e["minutes"] for e in entries), 2), round(sum(e["value"] for e in entries), 2)
        rows.append({"id": w.public_id, "name": w.name, "calls": len(entries), "minutes": m, "value": v, "billing": w.billing_mode, "suspended": bool(w.suspended)})
        tm, tv, tc = tm + m, tv + v, tc + len(entries)
    return {"period": period, "accounts": rows, "total_calls": tc, "total_minutes": round(tm, 2), "total_value": round(tv, 2)}


def to_csv(data: dict) -> str:
    lines = ["sub_account,calls,minutes,value,billing,suspended"]
    for r in data["accounts"]:
        name = '"' + r["name"].replace('"', '""') + '"'
        lines.append(f'{name},{r["calls"]},{r["minutes"]},{r["value"]},{r["billing"]},{"yes" if r["suspended"] else "no"}')
    lines.append(f'"Total",{data["total_calls"]},{data["total_minutes"]},{data["total_value"]},,')
    return "\n".join(lines) + "\n"


async def cap_alerts(session, now: datetime | None = None) -> int:
    """Tell a parent when a sub-account reaches 80% and 100% of a monthly cap (once per month per level)."""
    now = now or datetime.now(UTC)
    period = now.strftime("%Y-%m")
    sent = 0
    for w in (await session.scalars(select(ProductWorkspaceModel).where(ProductWorkspaceModel.parent_workspace_id.is_not(None)))).all():
        org = await session.get(OrganizationModel, w.live_org_id)
        if org is None or (org.wallet_cap_value is None and org.wallet_cap_minutes is None):
            continue
        minutes, value = await wallet_service.month_usage(session, org.id, now)
        ratios = [r for r in ((minutes / org.wallet_cap_minutes) if org.wallet_cap_minutes else None, (value / org.wallet_cap_value) if org.wallet_cap_value else None) if r is not None]
        top = max(ratios, default=0.0)
        for level in (100, 80):
            if top * 100 >= level:
                title = f"{w.name} has used its monthly limit" if level == 100 else f"{w.name} has used 80% of its monthly limit"
                body = "New calls from this sub-account will be refused until next month or until you raise the limit." if level == 100 else "Raise its limit if it needs more."
                if await notify(session, w.parent_workspace_id, "sub_cap", title, body, "/sub-accounts", f"subcap:{w.id}:{period}:{level}"):
                    sent += 1
                break
    await session.commit()
    return sent


# ---------------- a sub-account's own sign-ins ----------------
LOGIN_ROLES = ("admin", "developer", "viewer")


async def logins(session, ws: ProductWorkspaceModel) -> list[dict]:
    """The people who sign in straight to this sub-account (its members). The main account's owners reach it without being listed."""
    from api.db.models import UserModel
    from api.db.product_models import ProductMembershipModel

    rows = await session.execute(
        select(UserModel.email, ProductMembershipModel.role, ProductMembershipModel.created_at)
        .join(ProductMembershipModel, ProductMembershipModel.user_id == UserModel.id)
        .where(ProductMembershipModel.workspace_id == ws.id, UserModel.id != ws.owner_user_id)  # the main account's owner reaches it anyway
        .order_by(ProductMembershipModel.id)
    )
    return [{"email": e, "role": r, "since": c.isoformat() if c else None} for e, r, c in rows.all()]


async def add_login(session, ws: ProductWorkspaceModel, email: str, password: str, name: str | None, role: str, by_user_id: int) -> dict:
    """Give a sub-account its own sign-in: a new account with this email and password that opens this sub-account only.

    An email that already has an account is refused (its password is never changed from here): invite it from Team instead."""
    import uuid

    from api.db.models import UserModel
    from api.db.product_models import ProductMembershipModel, ProductUserProfileModel
    from api.utils.auth import hash_password

    if ws.parent_workspace_id is None:
        raise product_error(400, "not_a_sub_account", "Sign-ins here are for sub-accounts.")
    if role not in LOGIN_ROLES:
        raise product_error(400, "bad_role", "Choose admin, developer or viewer.")
    email = email.strip().lower()
    if await session.scalar(select(UserModel.id).where(UserModel.email == email).limit(1)):
        raise product_error(400, "email_in_use", "That email already has an account. Invite it from the sub-account's Team page instead.")
    user = UserModel(provider_id=f"usr_{uuid.uuid4().hex}", email=email, password_hash=hash_password(password), role="admin")
    session.add(user)
    await session.flush()
    session.add(ProductUserProfileModel(user_id=user.id, display_name=(name or "").strip() or email.split("@")[0]))
    session.add(ProductMembershipModel(workspace_id=ws.id, user_id=user.id, role=role))
    await audit.record(session, ws.id, by_user_id, "sub_account.login_added", email, {"role": role})
    await session.flush()
    return {"email": email, "role": role}


async def _login_user(session, ws: ProductWorkspaceModel, email: str):
    from api.db.models import UserModel
    from api.db.product_models import ProductMembershipModel

    row = (await session.execute(
        select(UserModel, ProductMembershipModel)
        .join(ProductMembershipModel, ProductMembershipModel.user_id == UserModel.id)
        .where(ProductMembershipModel.workspace_id == ws.id, UserModel.email == email.strip().lower())
    )).first()
    if row is None:
        raise product_error(404, "login_not_found", "That person doesn't sign in to this sub-account.")
    return row


async def _only_here(session, user_id: int, ws_id: int) -> bool:
    """True when the account belongs to this sub-account alone, so its password may be set from here."""
    from api.db.product_models import ProductMembershipModel

    others = await session.scalar(select(ProductMembershipModel.id).where(ProductMembershipModel.user_id == user_id, ProductMembershipModel.workspace_id != ws_id).limit(1))
    return others is None


async def set_login_password(session, ws: ProductWorkspaceModel, email: str, password: str, by_user_id: int) -> None:
    from api.utils.auth import hash_password

    user, _m = await _login_user(session, ws, email)
    if not await _only_here(session, user.id, ws.id):
        raise product_error(400, "shared_account", "This person also uses other accounts, so only they can change their password.")
    user.password_hash = hash_password(password)
    from api.product import temp_password

    await temp_password.clear(session, user.id)
    await audit.record(session, ws.id, by_user_id, "sub_account.login_password", user.email)


async def remove_login(session, ws: ProductWorkspaceModel, email: str, by_user_id: int) -> None:
    from api.db.product_models import ProductMembershipModel  # noqa: F401

    user, m = await _login_user(session, ws, email)
    if user.id == ws.owner_user_id:
        raise product_error(400, "owner", "The main account's owner can't be removed from here.")
    await session.delete(m)
    await audit.record(session, ws.id, by_user_id, "sub_account.login_removed", user.email)
