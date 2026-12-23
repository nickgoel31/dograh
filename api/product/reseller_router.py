"""Reseller accounts over HTTP: a public brand lookup for each reseller's site, applying to become a reseller, setting up the brand,
support details and prices, seeing customers and earnings, and the platform owner's switch (admin)."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from api.db.models import OrganizationModel, UserModel
from api.db.product_models import ProductMembershipModel, ProductResellerModel, ProductWorkspaceModel
from api.product import audit
from api.product import resellers as rs
from api.product.admin_router import require_admin
from api.product.deps import Ctx, get_session, require
from api.product.errors import product_error
from api.product import company_overview
from api.product import temp_password
from api.product.notifications import notify
from api.product.payments import WalletGateway, get_wallet
from api.product.roles import Perm
from api.utils import rate_limit

router = APIRouter(prefix="/product", tags=["resellers"])


class ApplyIn(BaseModel):
    slug: str = Field(min_length=3, max_length=30)
    brand_name: str = Field(min_length=1, max_length=60)
    logo_url: str | None = Field(default=None, max_length=500)
    primary_color: str | None = Field(default=None, max_length=9)
    accent_color: str | None = Field(default=None, max_length=9)
    support_email: str | None = Field(default=None, max_length=120)
    support_phone: str | None = Field(default=None, max_length=30)
    tagline: str | None = Field(default=None, max_length=140)
    default_rate: float | None = Field(default=None, ge=0, le=10000)
    custom_domain: str | None = Field(default=None, max_length=120)


class SlabIn(BaseModel):
    from_: float = Field(alias="from", ge=0)
    rate: float = Field(ge=0, le=10000)  # per minute when billed every 60 seconds
    rate_30: float | None = Field(default=None, ge=0, le=5000)  # per 30 seconds when billed every 30 seconds

    model_config = {"populate_by_name": True}


class ChangeIn(BaseModel):
    brand_name: str | None = Field(default=None, max_length=60)
    logo_url: str | None = Field(default=None, max_length=500)
    primary_color: str | None = Field(default=None, max_length=9)
    accent_color: str | None = Field(default=None, max_length=9)
    support_email: str | None = Field(default=None, max_length=120)
    support_phone: str | None = Field(default=None, max_length=30)
    tagline: str | None = Field(default=None, max_length=140)
    default_rate: float | None = Field(default=None, ge=0, le=10000)
    custom_domain: str | None = Field(default=None, max_length=120)
    voice_slabs: list[SlabIn] | None = None
    ivr_slabs: list[SlabIn] | None = None
    voice_pulse: Literal[30, 60] | None = None
    ivr_pulse: Literal[30, 60] | None = None


class RateIn(BaseModel):
    rate: float = Field(ge=0, le=10000)


class WalletIn(BaseModel):
    money: float | None = Field(default=None, ge=-1_000_000, le=1_000_000)  # positive adds money to the customer's wallet, negative takes it away
    minutes: float | None = Field(default=None, ge=-1_000_000, le=1_000_000)  # the same for free minutes
    note: str = Field(min_length=3, max_length=120)


class SwitchIn(BaseModel):
    status: str
    wholesale_rate: float | None = Field(default=None, ge=0, le=10000)
    max_customers: int | None = Field(default=None, ge=1, le=100000)
    clear_max: bool = False
    domain_ok: bool | None = None
    powered_by: bool | None = None


class AdminNewIn(ApplyIn):
    email: str = Field(min_length=3, max_length=200)  # the owner of the account that becomes a reseller
    wholesale_rate: float = Field(gt=0, le=10000)
    domain_ok: bool = False
    wholesale_slabs: list[SlabIn] | None = None
    wholesale_ivr_slabs: list[SlabIn] | None = None
    wholesale_pulse: Literal[30, 60] | None = None
    wholesale_ivr_pulse: Literal[30, 60] | None = None


class AdminDetailsIn(ChangeIn):
    wholesale_rate: float | None = Field(default=None, gt=0, le=10000)
    wholesale_slabs: list[SlabIn] | None = None
    wholesale_ivr_slabs: list[SlabIn] | None = None
    wholesale_pulse: Literal[30, 60] | None = None
    wholesale_ivr_pulse: Literal[30, 60] | None = None


@router.get("/brand")
async def brand(request: Request, host: str | None = Query(default=None), session=Depends(get_session)):
    """The look of the site being visited, before anyone signs in. Falls back to the platform's own brand."""
    seen = host or request.headers.get("x-forwarded-host") or request.headers.get("host")
    return rs.public_brand(await rs.find_by_host(session, seen))


async def _mine(ctx: Ctx) -> ProductResellerModel:
    r = await ctx.session.get(ProductResellerModel, ctx.workspace.id)
    if r is None:
        raise product_error(404, "not_reseller", "This account isn't a reseller account.")
    return r


WHOLESALE_KEYS = {"wholesale_slabs", "wholesale_ivr_slabs", "wholesale_pulse", "wholesale_ivr_pulse"}


async def _wholesale_steps(session, workspace_id: int) -> dict:
    ws = await session.get(ProductWorkspaceModel, workspace_id)
    org = await session.get(OrganizationModel, ws.live_org_id)
    return {"wholesale_slabs": org.wholesale_slabs or [], "wholesale_ivr_slabs": org.wholesale_ivr_slabs or [], "wholesale_pulse": org.wholesale_pulse, "wholesale_ivr_pulse": org.wholesale_ivr_pulse}


async def _view(ctx: Ctx, r: ProductResellerModel) -> dict:
    return {"status": r.status, "slug": r.slug, "address": rs.address_of(r), "custom_domain": r.custom_domain, "domain_ok": bool(r.domain_ok), "cname_target": rs.cname_target(),
            "brand_name": r.brand_name, "logo_url": r.logo_url, "primary_color": r.primary_color, "accent_color": r.accent_color, "support_email": r.support_email,
            "support_phone": r.support_phone, "tagline": r.tagline, "default_rate": r.default_rate, "powered_by": bool(r.powered_by),
            "voice_slabs": r.voice_slabs or [], "ivr_slabs": r.ivr_slabs or [], "voice_pulse": r.voice_pulse or 60, "ivr_pulse": r.ivr_pulse, "ivr_wholesale_rate": await rs.ivr_wholesale_rate(ctx.session, r), **await _wholesale_steps(ctx.session, r.workspace_id),
            "wholesale_rate": await rs.wholesale_rate(ctx.session, r), "customers": await rs.customer_count(ctx.session, r)}


@router.post("/reseller", status_code=201)
async def apply(body: ApplyIn, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    fields = body.model_dump(exclude={"slug", "brand_name"})
    r = await rs.create(ctx.session, ctx.workspace, slug=body.slug, brand_name=body.brand_name, **fields)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "reseller.applied", r.slug, None)
    await ctx.session.commit()
    return await _view(ctx, r)


@router.get("/reseller/check")
async def check_address(slug: str = Query(max_length=40), ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    """Is this web address free? Used while someone is choosing theirs."""
    try:
        clean = rs.clean_slug(slug)
    except Exception:  # noqa: BLE001 - the same message the sign-up would give
        return {"ok": False, "reason": "Use 3 to 30 letters, numbers or dashes. Some names are kept for us."}
    taken = await ctx.session.scalar(select(ProductResellerModel.workspace_id).where(ProductResellerModel.slug == clean))
    return {"ok": taken is None, "reason": None if taken is None else "That name is already taken."}


@router.get("/reseller")
async def mine(ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    return await _view(ctx, await _mine(ctx))


@router.put("/reseller")
async def change(body: ChangeIn, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    r = await _mine(ctx)
    changes = body.model_dump(exclude_unset=True, by_alias=True)
    await rs.update(ctx.session, r, **changes)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "reseller.updated", r.slug, {k: v for k, v in changes.items() if k != "logo_url"})
    await ctx.session.commit()
    return await _view(ctx, r)


@router.get("/reseller/customers")
async def customers(period: str | None = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    return await rs.earnings(ctx.session, await _mine(ctx), period)


@router.get("/reseller/overview")
async def overview(days: int = Query(default=30, ge=1, le=90), ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    """The company's money at a glance: its wallet, its prices and what it pays us, and revenue, cost and profit over time."""
    return await company_overview.overview(ctx.session, await _mine(ctx), days)


@router.put("/reseller/customers/{public_id}/rate")
async def customer_rate(public_id: str, body: RateIn, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    r = await _mine(ctx)
    ws = await rs.customer_of(ctx.session, r, public_id)
    if ws is None:
        raise product_error(404, "no_customer", "That customer isn't on your site.")
    await rs.set_customer_rate(ctx.session, r, ws, body.rate)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "reseller.customer_rate", public_id, {"rate": body.rate})
    await ctx.session.commit()
    return {"id": public_id, "rate": body.rate}


class InvoiceDetailsIn(BaseModel):
    name: str = Field(default="", max_length=120)  # legal business name
    address: str = Field(default="", max_length=300)
    gstin: str = Field(default="", max_length=15)
    state: str = Field(default="", max_length=2)  # GST state code, e.g. 07
    sac: str = Field(default="", max_length=10)


@router.get("/reseller/invoice-details")
async def invoice_details(ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    r = await _mine(ctx)
    d = r.invoice_details or {}
    return {k: d.get(k) or "" for k in InvoiceDetailsIn.model_fields}


@router.put("/reseller/invoice-details")
async def save_invoice_details(body: InvoiceDetailsIn, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    """What is printed on the invoices this company's customers get."""
    r = await _mine(ctx)
    d = {k: v.strip() for k, v in body.model_dump().items()}
    d["gstin"] = d["gstin"].upper()
    if not d["name"] or not d["address"]:
        raise product_error(400, "need_name_address", "Enter your business's legal name and address.")
    if d["gstin"] and (len(d["gstin"]) != 15 or not d["gstin"].isalnum()):
        raise product_error(400, "bad_gstin", "A GSTIN has 15 letters and numbers.")
    if d["gstin"] and not d["state"]:
        d["state"] = d["gstin"][:2]
    r.invoice_details = d
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "reseller.invoice_details", d["name"])
    await ctx.session.commit()
    return d


class ManageIn(BaseModel):
    products: list[str] | None = None  # voice, ivr
    paused: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    contact_email: str | None = Field(default=None, max_length=254)
    contact_phone: str | None = Field(default=None, max_length=24)


@router.put("/reseller/customers/{public_id}")
async def manage_customer(public_id: str, body: ManageIn, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    """A company manages one of its own customers: which products they get (voice agents, IVR), pausing their calls, their name and their contacts."""
    from api.product import subaccounts as sa

    r = await _mine(ctx)
    ws = await rs.customer_of(ctx.session, r, public_id)
    if ws is None:
        raise product_error(404, "no_customer", "That customer isn't on your site.")
    if body.products is not None:
        picked = [p for p in ("voice", "ivr") if p in set(body.products)]
        if not picked:
            raise product_error(400, "no_products", "Give the customer at least one product.")
        ws.products = None if len(picked) == 2 else picked
    if body.paused is not None:
        await sa.set_paused(ctx.session, ws, body.paused)
    if body.name is not None:
        ws.name = body.name.strip()
    if body.contact_email is not None:
        ws.contact_email = body.contact_email.strip() or None
    if body.contact_phone is not None:
        ws.contact_phone = body.contact_phone.strip() or None
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "reseller.customer_manage", public_id, body.model_dump(exclude_none=True))
    await ctx.session.commit()
    return {"id": public_id, "products": sa.products_of(ws) if ws.products else ["voice", "ivr"], "paused": bool(ws.suspended)}


@router.post("/reseller/customers/{public_id}/reset-password")
async def reset_customer_password(public_id: str, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    """A company gives a customer who forgot their password a temporary one. It is answered once, never stored, lasts a day
    and must be replaced at the next sign-in. Only for the owner of a customer's main account."""
    await rate_limit.enforce(f"ptemppw:{ctx.workspace.id}", 20, 3600, "Too many password resets. Try again later.")
    r = await _mine(ctx)
    if r.status != "active":
        raise product_error(403, "not_active", "Your company isn't switched on yet.")
    ws = await rs.customer_of(ctx.session, r, public_id)
    if ws is None:
        raise product_error(404, "no_customer", "That customer isn't on your site.")
    if ws.parent_workspace_id is not None:
        raise product_error(400, "sub_account", "This is a sub-account. Its main account sets the password on the Sub-accounts page.")
    user = await ctx.session.get(UserModel, ws.owner_user_id)
    elsewhere = (await ctx.session.scalars(select(ProductWorkspaceModel.reseller_workspace_id).join(
        ProductMembershipModel, ProductMembershipModel.workspace_id == ProductWorkspaceModel.id).where(ProductMembershipModel.user_id == ws.owner_user_id))).all()
    # Never an account that reaches further than this company: that would open someone else's data to them.
    if user is None or user.is_superuser or any(x != r.workspace_id for x in elsewhere):
        raise product_error(400, "shared_account", "This person also uses other accounts, so their password can't be reset from here.")
    password, until = await temp_password.issue(ctx.session, user)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "reseller.customer_password_reset", public_id, None)
    await notify(ctx.session, ws.id, "security", "Your password was reset", f"{r.brand_name} set a temporary password on your account.", "/settings", f"temppw:{user.id}:{until:%Y%m%d%H%M%S}")
    await ctx.session.commit()
    return {"email": user.email, "password": password, "expires_at": until.isoformat()}


@router.post("/reseller/customers/{public_id}/wallet")
async def customer_wallet(public_id: str, body: WalletIn, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE)), wallet: WalletGateway = Depends(get_wallet)):
    """A company adds or removes money or free minutes in one of its own customer's wallets (a gift, a refund, a correction)."""
    from api.services.billing import wallet_service

    r = await _mine(ctx)
    ws = await rs.customer_of(ctx.session, r, public_id)
    if ws is None:
        raise product_error(404, "no_customer", "That customer isn't on your site.")
    if not body.money and not body.minutes:
        raise product_error(400, "zero_amount", "Enter an amount of money or minutes, above or below zero.")
    org_id = ws.live_org_id
    have = await wallet.summary(org_id)
    try:
        if body.money:
            if body.money < 0 and float(have.get("balance", 0) or 0) + body.money < -1e-9:
                raise product_error(400, "not_enough_money", "That is more money than the customer's wallet holds.")
            await wallet.credit(org_id, body.money, f"{r.brand_name}: {body.note}", f"co:{ws.id}:{uuid.uuid4().hex}")
        if body.minutes:
            if body.minutes > 0:
                await wallet.grant_minutes(org_id, body.minutes, f"{r.brand_name}: {body.note}", f"co:{ws.id}:{uuid.uuid4().hex}")
            else:
                await wallet.remove_minutes(org_id, -body.minutes, f"{r.brand_name}: {body.note}")
    except wallet_service.WalletError:
        raise product_error(400, "not_enough_minutes", "That is more minutes than the customer has.")
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "reseller.customer_wallet", public_id, {"money": body.money, "minutes": body.minutes, "note": body.note})
    await ctx.session.commit()
    if (body.money or 0) > 0:
        await rs.warn_if_short(ctx.session, ws)
    now = await wallet.summary(org_id)
    return {"balance": float(now.get("balance", 0) or 0), "minutes": float(now.get("minutes_available", 0) or 0)}


# ---------------- the platform owner ----------------

@router.get("/admin/resellers")
async def admin_list(base=Depends(require_admin)):
    session, _ = base
    out = []
    for r in (await session.scalars(select(ProductResellerModel).order_by(ProductResellerModel.created_at.desc()))).all():
        ws = await session.get(ProductWorkspaceModel, r.workspace_id)
        out.append({"id": ws.public_id, "name": ws.name, "slug": r.slug, "brand_name": r.brand_name, "status": r.status, "address": rs.address_of(r), "custom_domain": r.custom_domain,
                    "domain_ok": bool(r.domain_ok), "powered_by": bool(r.powered_by), "logo_url": r.logo_url, "primary_color": r.primary_color, "accent_color": r.accent_color,
                    "support_email": r.support_email, "support_phone": r.support_phone, "tagline": r.tagline, "default_rate": r.default_rate, "wholesale_rate": await rs.wholesale_rate(session, r), "customers": await rs.customer_count(session, r), **await _wholesale_steps(session, r.workspace_id)})
    return out


async def _set_wholesale(session, ws: ProductWorkspaceModel, rate: float) -> None:
    (await session.get(OrganizationModel, ws.live_org_id)).wholesale_rate = rate
    await session.flush()


@router.post("/admin/resellers", status_code=201)
async def admin_create(body: AdminNewIn, base=Depends(require_admin)):
    """The platform owner turns an existing account into a reseller, filling in everything for them, and switches it on."""
    session, admin = base
    user = await session.scalar(select(UserModel).where(func.lower(UserModel.email) == body.email.strip().lower()).limit(1))
    if user is None:
        raise product_error(404, "no_account", "Nobody has signed up with that email. Ask them to create an account first.")
    ws = await session.scalar(select(ProductWorkspaceModel).where(ProductWorkspaceModel.owner_user_id == user.id, ProductWorkspaceModel.parent_workspace_id.is_(None),
                                                                  ProductWorkspaceModel.reseller_workspace_id.is_(None)).order_by(ProductWorkspaceModel.id).limit(1))
    if ws is None:
        raise product_error(400, "not_main_account", "That person has no main account of their own (they may be a customer of another reseller).")
    await _set_wholesale(session, ws, body.wholesale_rate)
    await rs.set_wholesale_steps(session, ws, body.model_dump(include=WHOLESALE_KEYS, exclude_none=True, by_alias=True))
    fields = body.model_dump(exclude={"email", "slug", "brand_name", "wholesale_rate", "domain_ok", *WHOLESALE_KEYS})
    r = await rs.create(session, ws, slug=body.slug, brand_name=body.brand_name, **fields)
    await rs.approve(session, r, status="active", wholesale=await rs.wholesale_rate(session, r))
    r.domain_ok = bool(body.domain_ok and r.custom_domain)
    await audit.record(session, ws.id, admin.id, "admin.reseller_created", r.slug, {"by": admin.email})
    await session.commit()
    return {"id": ws.public_id, "status": r.status}


@router.put("/admin/resellers/{public_id}/details")
async def admin_details(public_id: str, body: AdminDetailsIn, base=Depends(require_admin)):
    session, admin = base
    ws = await session.scalar(select(ProductWorkspaceModel).where(ProductWorkspaceModel.public_id == public_id))
    r = await session.get(ProductResellerModel, ws.id) if ws is not None else None
    if r is None:
        raise product_error(404, "not_reseller", "No such reseller.")
    changes = body.model_dump(exclude_unset=True, by_alias=True)
    wholesale = changes.pop("wholesale_rate", None)
    if wholesale is not None:
        await _set_wholesale(session, ws, wholesale)
    await rs.set_wholesale_steps(session, ws, {k: changes.pop(k) for k in WHOLESALE_KEYS if k in changes})
    await rs.update(session, r, **changes)
    await audit.record(session, ws.id, admin.id, "admin.reseller_edited", r.slug, {"by": admin.email})
    await session.commit()
    return {"id": public_id}


@router.put("/admin/resellers/{public_id}")
async def admin_switch(public_id: str, body: SwitchIn, base=Depends(require_admin)):
    session, admin = base
    ws = await session.scalar(select(ProductWorkspaceModel).where(ProductWorkspaceModel.public_id == public_id))
    r = await session.get(ProductResellerModel, ws.id) if ws is not None else None
    if r is None:
        raise product_error(404, "not_reseller", "No such reseller.")
    await rs.approve(session, r, status=body.status, wholesale=body.wholesale_rate, max_customers=body.max_customers, clear_max=body.clear_max)
    if body.domain_ok is not None:
        r.domain_ok = bool(body.domain_ok and r.custom_domain)
    if body.powered_by is not None:
        r.powered_by = body.powered_by
    await audit.record(session, ws.id, admin.id, "admin.reseller", r.slug, {"status": body.status, "wholesale": body.wholesale_rate, "by": admin.email})
    await session.commit()
    return {"id": public_id, "status": r.status, "wholesale_rate": await rs.wholesale_rate(session, r), "domain_ok": bool(r.domain_ok), "powered_by": bool(r.powered_by)}
