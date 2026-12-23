"""Reseller accounts: a company runs its own AI voice business on the platform, under its own name, colours and web address.

Not a sub-account. A reseller's customers sign up on the reseller's own site (<slug>.<base domain>, or its own domain once the platform owner has
switched it on), keep their own wallets and pay the reseller's price per minute. The reseller pays the platform a wholesale price per minute from
its own wallet (the wallet engine already does this for any organization with a parent), and keeps the difference.
"""

from __future__ import annotations

import logging
import os
import re

from sqlalchemy import func, select

from api.db.models import OrganizationModel, WalletLedgerModel
from api.db.product_models import ProductBillingSettingsModel, ProductMembershipModel, ProductResellerModel, ProductWorkspaceModel
from api.product import billing as bl
from api.product import config
from api.product.errors import product_error
from api.product.notifications import notify
from api.services.billing.wallet_service import step_price, wholesale_price

log = logging.getLogger(__name__)

RESERVED = {"app", "old", "api", "www", "admin", "mail", "docs", "status", "help", "support", "billing", "static", "cdn", "dev", "test", "staging", "swarvo", "vocalis"}
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,28}[a-z0-9]$")
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_DOMAIN = re.compile(r"^(?=.{4,120}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
STATUSES = ("pending", "active", "suspended")


def cname_target() -> str:
    """Where a reseller points their own domain."""
    return os.getenv("PRODUCT_RESELLER_CNAME", "app.swarvoai.com").strip().lower()


def base_domain() -> str:
    return os.getenv("PRODUCT_RESELLER_BASE_DOMAIN", "swarvoai.com").strip().lower()


def clean_slug(value: str | None) -> str:
    slug = (value or "").strip().lower()
    if not _SLUG.fullmatch(slug) or slug in RESERVED:
        raise product_error(400, "bad_slug", "Pick a web address of 3 to 30 letters, numbers or dashes (for example acme-voice). Some names are kept for us.")
    return slug


def clean_color(value: str | None) -> str | None:
    value = (value or "").strip()
    if value and not _COLOR.fullmatch(value):
        raise product_error(400, "bad_color", "Colours look like #1a73e8.")
    return value or None


def clean_domain(value: str | None) -> str | None:
    value = (value or "").strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
    if not value:
        return None
    if not _DOMAIN.fullmatch(value) or value == base_domain() or value.endswith("." + base_domain()):
        raise product_error(400, "bad_domain", "Enter a domain like ai.yourcompany.com.")
    return value


def clean_email(value: str | None) -> str | None:
    value = (value or "").strip()
    if value and not _EMAIL.fullmatch(value):
        raise product_error(400, "bad_email", "That email address doesn't look right.")
    return value or None


def clean_logo(value: str | None) -> str | None:
    value = (value or "").strip()
    if value and not value.lower().startswith("https://"):
        raise product_error(400, "bad_logo", "The logo link must start with https://")
    return value or None


def host_of(host: str | None) -> str:
    return (host or "").split(",")[0].strip().lower().split(":")[0]


async def find_by_host(session, host: str | None) -> ProductResellerModel | None:
    """The active reseller whose site this web address is. Resellers run on their own domain only (switched on by the platform owner),
    never on a subdomain of ours."""
    host = host_of(host)
    if not host:
        return None
    r = await session.scalar(select(ProductResellerModel).where(ProductResellerModel.custom_domain == host, ProductResellerModel.domain_ok.is_(True)))
    return r if r is not None and r.status == "active" else None


def address_of(r: ProductResellerModel) -> str:
    return r.custom_domain or ""


def public_brand(r: ProductResellerModel | None) -> dict:
    """What every visitor of a reseller's site sees (also before signing in)."""
    if r is None:
        return {"reseller": False, "name": config.PRODUCT_NAME, "powered_by": False}
    return {"reseller": True, "name": r.brand_name, "logo": r.logo_url, "primary": r.primary_color, "accent": r.accent_color, "support_email": r.support_email,
            "support_phone": r.support_phone, "tagline": r.tagline, "powered_by": bool(r.powered_by), "powered_by_name": config.PRODUCT_NAME}


async def reseller_of(session, ws: ProductWorkspaceModel | None) -> ProductResellerModel | None:
    """The reseller this workspace belongs to as a customer, or is itself."""
    if ws is None:
        return None
    own = await session.get(ProductResellerModel, ws.id)
    if own is not None:
        return own
    return await session.get(ProductResellerModel, ws.reseller_workspace_id) if ws.reseller_workspace_id else None


async def support_for(session, ws: ProductWorkspaceModel | None) -> dict | None:
    """For a company's customer: where its requests for help must go (the company's own support email, else the company owner's email) and its number.
    None for everyone else (they write to the platform)."""
    if ws is None or ws.reseller_workspace_id is None:
        return None
    r = await session.get(ProductResellerModel, ws.reseller_workspace_id)
    if r is None:
        return None
    email = r.support_email
    if not email:
        from api.db.models import UserModel

        owner_ws = await session.get(ProductWorkspaceModel, r.workspace_id)
        owner = await session.get(UserModel, owner_ws.owner_user_id) if owner_ws else None
        email = owner.email if owner else None
    return {"brand": r.brand_name, "email": email, "phone": r.support_phone}


async def may_sign_in(session, user, site: ProductResellerModel | None) -> bool:
    """Accounts stay on their own site. A reseller's customer signs in only on that reseller's site, a platform account only on the platform's own site,
    and a reseller's own team on the platform site or their own reseller's site. So the same password on another site never opens an account."""
    rows = (await session.execute(select(ProductWorkspaceModel.id, ProductWorkspaceModel.reseller_workspace_id).join(
        ProductMembershipModel, ProductMembershipModel.workspace_id == ProductWorkspaceModel.id).where(ProductMembershipModel.user_id == user.id))).all()
    if site is None:
        return not rows or not all(r[1] for r in rows)  # not locked to a reseller
    if any(r[0] == site.workspace_id for r in rows):
        return True  # part of the reseller's own team
    return bool(rows) and all(r[1] == site.workspace_id for r in rows)


async def wholesale_rate(session, r: ProductResellerModel) -> float:
    """What this reseller pays the platform per minute (set by the platform owner)."""
    ws = await session.get(ProductWorkspaceModel, r.workspace_id)
    org = await session.get(OrganizationModel, ws.live_org_id) if ws is not None else None
    return float(wholesale_price(org) or 0.0) if org is not None else 0.0


async def ivr_wholesale_rate(session, r: ProductResellerModel) -> float:
    """What this reseller pays per IVR minute: its own steps if the platform owner set any, else the standard IVR price."""
    from api.product import ivr as ivr_mod

    ws = await session.get(ProductWorkspaceModel, r.workspace_id)
    org = await session.get(OrganizationModel, ws.live_org_id) if ws is not None else None
    own = wholesale_price(org, "ivr") if org is not None else None
    return float(own) if own is not None else ivr_mod.rate_per_minute(60)


async def set_wholesale_steps(session, ws: ProductWorkspaceModel, changes: dict) -> None:
    """The platform owner's price steps for a reseller. Only the kinds present in `changes` are touched; an empty list clears them."""
    org = await session.get(OrganizationModel, ws.live_org_id)
    if changes.get("wholesale_pulse"):
        org.wholesale_pulse = changes["wholesale_pulse"]
        if org.wholesale_slabs and "wholesale_slabs" not in changes:
            org.wholesale_rate = step_price(org.wholesale_slabs[0], org.wholesale_pulse)  # start again on the new cycle
    if changes.get("wholesale_ivr_pulse"):
        org.wholesale_ivr_pulse = changes["wholesale_ivr_pulse"]
        org.wholesale_ivr_rate = None
    if "wholesale_slabs" in changes:
        org.wholesale_slabs = clean_slabs(changes["wholesale_slabs"], 0, "wholesale AI voice")
        if org.wholesale_slabs:
            org.wholesale_rate = step_price(org.wholesale_slabs[0], org.wholesale_pulse)  # start again from the first step
    if "wholesale_ivr_slabs" in changes:
        org.wholesale_ivr_slabs = clean_slabs(changes["wholesale_ivr_slabs"], 0, "wholesale IVR")
        org.wholesale_ivr_rate = None
    await session.flush()


def clean_slabs(raw, floor: float, what: str) -> list[dict] | None:
    """Price steps by wallet balance: [{"from": 0, "rate": 6}, {"from": 5000, "rate": 5.5}]. The first starts at 0, each starts higher than the one before and costs the same or less,
    and none is below what the company pays us. Empty clears them."""
    if not raw:
        return None
    if len(raw) > 8:
        raise product_error(400, "bad_slabs", "Use up to 8 price steps.")
    out: list[dict] = []
    for row in raw:
        try:
            start, rate = round(float(row["from"]), 2), round(float(row["rate"]), 4)
            half = None if row.get("rate_30") is None else round(float(row["rate_30"]), 4)
        except (KeyError, TypeError, ValueError):
            raise product_error(400, "bad_slabs", f"Each {what} price step needs a wallet balance and a price.")
        if start < 0 or start > 100_000_000 or rate < 0 or rate > 10000:
            raise product_error(400, "bad_slabs", f"Check the numbers in your {what} price steps.")
        if half is not None and (half < 0 or half > 5000):
            raise product_error(400, "bad_slabs", f"Check the 30-second prices in your {what} price steps.")
        out.append({"from": start, "rate": rate, **({} if half is None else {"rate_30": half})})
    if out[0]["from"] != 0:
        raise product_error(400, "bad_slabs", f"The first {what} price step starts at a wallet balance of ₹0.")
    for a, b in zip(out, out[1:]):
        if b["from"] <= a["from"]:
            raise product_error(400, "bad_slabs", f"{what.capitalize()} price steps must go up in wallet balance.")
        if b["rate"] > a["rate"] or step_price(b, 30) > step_price(a, 30):
            raise product_error(400, "bad_slabs", f"A bigger wallet should never pay more per minute ({what}).")
    low = min(min(step_price(x, 60), step_price(x, 30)) for x in out)
    if low < floor:
        raise product_error(400, "rate_too_low", f"Your {what} price can't be below your wholesale price of ₹{floor:g} per minute.")
    return out


def slab_rate(slabs: list[dict], balance: float, pulse: int = 60) -> float:
    """The price per minute for a wallet holding this much: the last step whose balance it has reached."""
    rate = step_price(slabs[0], pulse)
    for s in slabs:
        if balance + 1e-9 >= float(s["from"]):
            rate = step_price(s, pulse)
    return rate


async def reset_customer_prices(session, r: ProductResellerModel, previous_rate: float | None = None) -> None:
    """New prices apply to every customer who was on the company's standard price (not one given a price by hand)."""
    from api.product import rates

    for ws in await customers(session, r):
        s = await session.get(ProductBillingSettingsModel, ws.id)
        if s is None:
            continue
        s.locked_rate = s.ivr_locked_rate = None
        if r.voice_slabs and s.voice_rate is not None and s.voice_rate in (r.default_rate, previous_rate):
            s.voice_rate = None
        await rates.sync_org_rate(session, ws)


async def check_rate(session, r: ProductResellerModel, rate: float | None) -> None:
    floor = await wholesale_rate(session, r)
    if rate is not None and rate < floor:
        raise product_error(400, "rate_too_low", f"Your price can't be below your wholesale price of ₹{floor:g} per minute.")


async def create(session, ws: ProductWorkspaceModel, *, slug: str, brand_name: str, **fields) -> ProductResellerModel:
    """Apply to become a reseller. It starts as pending until the platform owner switches it on (after your business checks)."""
    if await session.get(ProductResellerModel, ws.id) is not None:
        raise product_error(400, "already_reseller", "This account is already a reseller account.")
    if ws.parent_workspace_id is not None or ws.reseller_workspace_id is not None:
        raise product_error(400, "not_main_account", "Only a main account that isn't a customer of another reseller can become a reseller.")
    slug = clean_slug(slug)
    if not clean_domain(fields.get("custom_domain")):
        raise product_error(400, "domain_required", "Enter the domain your customers will use, like ai.yourcompany.com.")
    if await session.scalar(select(ProductResellerModel.workspace_id).where(ProductResellerModel.slug == slug)):
        raise product_error(400, "slug_taken", "That web address is already taken.")
    r = ProductResellerModel(workspace_id=ws.id, slug=slug, brand_name=brand_name.strip()[:60], status="pending", powered_by=True)
    session.add(r)
    await session.flush()
    await update(session, r, **fields)
    return r


async def update(session, r: ProductResellerModel, *, brand_name=..., logo_url=..., primary_color=..., accent_color=..., support_email=..., support_phone=..., tagline=...,
                 default_rate=..., custom_domain=..., voice_slabs=..., ivr_slabs=..., voice_pulse=..., ivr_pulse=...) -> ProductResellerModel:
    previous_rate = r.default_rate
    if brand_name is not ...:
        if not (brand_name or "").strip():
            raise product_error(400, "bad_name", "Your company needs a name.")
        r.brand_name = brand_name.strip()[:60]
    if logo_url is not ...:
        r.logo_url = clean_logo(logo_url)
    if primary_color is not ...:
        r.primary_color = clean_color(primary_color)
    if accent_color is not ...:
        r.accent_color = clean_color(accent_color)
    if support_email is not ...:
        r.support_email = clean_email(support_email)
    if support_phone is not ...:
        r.support_phone = (support_phone or "").strip()[:30] or None
    if tagline is not ...:
        r.tagline = (tagline or "").strip()[:140] or None
    if default_rate is not ...:
        await check_rate(session, r, default_rate)
        r.default_rate = default_rate
    if voice_slabs is not ...:
        r.voice_slabs = clean_slabs(voice_slabs, await wholesale_rate(session, r), "AI voice calls")
        if r.voice_slabs:
            r.default_rate = r.voice_slabs[0]["rate"]
        await reset_customer_prices(session, r, previous_rate)
    if ivr_slabs is not ...:
        r.ivr_slabs = clean_slabs(ivr_slabs, await ivr_wholesale_rate(session, r), "IVR")
        await reset_customer_prices(session, r, previous_rate)
    cycles = {k: v for k, v in (("voice_pulse", voice_pulse), ("ivr_pulse", ivr_pulse)) if v is not ... and v in (30, 60) and v != getattr(r, k)}
    if cycles:
        for k, v in cycles.items():
            setattr(r, k, v)
        await reset_customer_prices(session, r, previous_rate)
    if custom_domain is not ...:
        domain = clean_domain(custom_domain)
        if not domain and r.custom_domain:
            raise product_error(400, "domain_required", "Your site needs a domain of your own. You can change it, but not remove it.")
        if domain != r.custom_domain:
            if domain and await session.scalar(select(ProductResellerModel.workspace_id).where(ProductResellerModel.custom_domain == domain, ProductResellerModel.workspace_id != r.workspace_id)):
                raise product_error(400, "domain_taken", "That domain is already used by another account.")
            r.custom_domain, r.domain_ok = domain, False  # a new domain is switched on by the platform owner once it points here
    await session.flush()
    return r


async def attach_customer(session, ws: ProductWorkspaceModel, r: ProductResellerModel) -> None:
    """A new sign-up on the reseller's site: the customer's calls are billed to the reseller at the wholesale price, and to the customer at the reseller's price."""
    ws.reseller_workspace_id = r.workspace_id
    parent = await session.get(ProductWorkspaceModel, r.workspace_id)
    org = await session.get(OrganizationModel, ws.live_org_id)
    if org is not None and parent is not None:
        org.parent_org_id = parent.live_org_id
        org.hide_model_details = True
    if r.default_rate is not None and not r.voice_slabs:  # with price steps the customer's price comes from the steps
        s = await bl.get_settings(session, ws)
        s.voice_rate = r.default_rate
        if org is not None:
            org.billing_rate = r.default_rate
    await session.flush()


async def customers(session, r: ProductResellerModel) -> list[ProductWorkspaceModel]:
    return list((await session.scalars(select(ProductWorkspaceModel).where(ProductWorkspaceModel.reseller_workspace_id == r.workspace_id).order_by(ProductWorkspaceModel.id))).all())


async def customer_count(session, r: ProductResellerModel) -> int:
    return int(await session.scalar(select(func.count(ProductWorkspaceModel.id)).where(ProductWorkspaceModel.reseller_workspace_id == r.workspace_id, ProductWorkspaceModel.parent_workspace_id.is_(None))) or 0)  # a customer's sub-accounts aren't extra customers


async def customer_of(session, r: ProductResellerModel, public_id: str) -> ProductWorkspaceModel | None:
    return await session.scalar(select(ProductWorkspaceModel).where(ProductWorkspaceModel.public_id == public_id, ProductWorkspaceModel.reseller_workspace_id == r.workspace_id))


async def set_customer_rate(session, r: ProductResellerModel, ws: ProductWorkspaceModel, rate: float | None) -> None:
    await check_rate(session, r, rate)
    s = await bl.get_settings(session, ws)
    s.voice_rate = rate
    org = await session.get(OrganizationModel, ws.live_org_id)
    if org is not None and rate is not None:
        org.billing_rate = rate
    await session.flush()


async def warn_if_short(session, ws: ProductWorkspaceModel) -> bool:
    """After a company's customer gets money: tell the company when its own wallet can't cover what all its customers now hold.
    Their calls stop once the company's wallet is empty. Never raises (a top-up must not fail over a warning). Commits."""
    if ws.reseller_workspace_id is None:
        return False
    try:
        r = await session.get(ProductResellerModel, ws.reseller_workspace_id)
        company = await session.get(ProductWorkspaceModel, ws.reseller_workspace_id)
        boss = await session.get(OrganizationModel, company.live_org_id, populate_existing=True)
        price = await wholesale_rate(session, r)
        held = need = 0.0
        for w in await customers(session, r):
            org = await session.get(OrganizationModel, w.live_org_id, populate_existing=True)
            balance, rate = max(float(org.balance or 0.0), 0.0), float(org.billing_rate or r.default_rate or 0.0)
            if rate > 0:
                held += balance
                need += balance / rate * price
        have = float(boss.balance or 0.0)
        if need <= have + 0.005 or boss.allow_overdraft:
            return False
        new = await notify(session, company.id, "company_low_balance", "Recharge your wallet: your customers have more credit than it covers",
                           f"Your customers hold ₹{held:,.0f} of calling credit. Those minutes will cost you about ₹{need:,.0f}, but your wallet has ₹{max(have, 0):,.0f}. "
                           f"Add at least ₹{need - max(have, 0):,.0f}, or their calls will stop when your wallet is empty.", "/billing", f"short:{round(need)}:{round(have)}")
        await session.commit()
        return new
    except Exception:  # noqa: BLE001
        log.warning("could not check the reseller's balance for workspace %s", ws.id, exc_info=True)
        return False


async def earnings(session, r: ProductResellerModel, period: str | None = None) -> dict:
    """Each customer's calls, minutes, what they were charged and what the reseller keeps after the wholesale price, for a month (YYYY-MM)."""
    period = period or bl.current_period()
    start, end = bl.month_bounds(period)
    wholesale = await wholesale_rate(session, r)
    rows, tot = [], {"calls": 0, "minutes": 0.0, "revenue": 0.0, "cost": 0.0}
    own = await session.get(ProductWorkspaceModel, r.workspace_id)
    paid: dict[int, list[float]] = {}
    for row in (await session.scalars(select(WalletLedgerModel).where(
            WalletLedgerModel.organization_id == own.live_org_id, WalletLedgerModel.entry_type == "wholesale",
            WalletLedgerModel.created_at >= start, WalletLedgerModel.created_at < end))).all():
        if not (row.details or {}).get("refunded"):
            paid.setdefault(row.source_org_id, []).append(-float(row.money_delta or 0.0))
    for w in await customers(session, r):
        entries = await bl.usage_entries(session, w.live_org_id, start, end)
        minutes = round(sum(e["minutes"] for e in entries), 2)
        revenue = round(sum(e["value"] for e in entries), 2)
        cost = round(sum(paid.get(w.live_org_id, [])), 2)  # what was really charged: the price can change with the company's steps
        s = await session.get(ProductBillingSettingsModel, w.id)
        org = await session.get(OrganizationModel, w.live_org_id)
        rows.append({"id": w.public_id, "name": w.name, "calls": len(entries), "minutes": minutes, "revenue": revenue, "cost": cost, "margin": round(revenue - cost, 2),
                     "rate": float(s.voice_rate) if s is not None and s.voice_rate is not None else (float(org.billing_rate) if org is not None and org.billing_rate else None),
                     "balance": round(float(org.balance or 0.0), 2) if org is not None else 0.0, "joined": w.created_at.isoformat() if w.created_at else None,
                     "contact_email": w.contact_email, "contact_phone": w.contact_phone,
                     "products": [p for p in (w.products or []) if p in ("voice", "ivr")] or ["voice", "ivr"], "paused": bool(w.suspended)})
        tot["calls"] += len(entries); tot["minutes"] += minutes; tot["revenue"] += revenue; tot["cost"] += cost
    return {"period": period, "wholesale_rate": wholesale, "customers": rows,
            "totals": {"calls": tot["calls"], "minutes": round(tot["minutes"], 2), "revenue": round(tot["revenue"], 2), "cost": round(tot["cost"], 2), "margin": round(tot["revenue"] - tot["cost"], 2)}}


async def approve(session, r: ProductResellerModel, *, status: str, wholesale: float | None = None, max_customers: int | None = None, clear_max: bool = False) -> None:
    """The platform owner switches a reseller on (or off) and sets what it pays per minute. The reseller's organization is what the wallet engine bills against."""
    if status not in STATUSES:
        raise product_error(400, "bad_status", "Status must be pending, active or suspended.")
    ws = await session.get(ProductWorkspaceModel, r.workspace_id)
    org = await session.get(OrganizationModel, ws.live_org_id)
    if status == "active" and (wholesale is None and not org.wholesale_rate):
        raise product_error(400, "needs_wholesale", "Set the wholesale price per minute before switching a reseller on.")
    floor = wholesale if wholesale is not None else float(org.wholesale_rate or 0.0)
    if status == "active" and (r.default_rate is None or r.default_rate < floor):
        raise product_error(400, "needs_price", f"The reseller must first set the price new customers pay, at or above the wholesale price of ₹{floor:g} per minute.")
    if wholesale is not None:
        org.wholesale_rate = wholesale
    if max_customers is not None:
        org.max_child_orgs = max_customers
    elif clear_max:
        org.max_child_orgs = None
    org.is_reseller = status == "active"
    r.status = status
    await session.flush()
