"""Reseller accounts over HTTP: a public brand lookup for each reseller's site, applying to become a reseller, setting up the brand,
support details and prices, seeing customers and earnings, and the platform owner's switch (admin)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from api.db.product_models import ProductResellerModel, ProductWorkspaceModel
from api.product import audit
from api.product import resellers as rs
from api.product.admin_router import require_admin
from api.product.deps import Ctx, get_session, require
from api.product.errors import product_error
from api.product.roles import Perm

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
    rate: float = Field(ge=0, le=10000)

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


class RateIn(BaseModel):
    rate: float = Field(ge=0, le=10000)


class SwitchIn(BaseModel):
    status: str
    wholesale_rate: float | None = Field(default=None, ge=0, le=10000)
    max_customers: int | None = Field(default=None, ge=1, le=100000)
    clear_max: bool = False
    domain_ok: bool | None = None
    powered_by: bool | None = None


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


def _ivr_floor() -> float:
    from api.product import ivr as ivr_mod

    return ivr_mod.rate_per_minute(60)


async def _view(ctx: Ctx, r: ProductResellerModel) -> dict:
    return {"status": r.status, "slug": r.slug, "address": rs.address_of(r), "custom_domain": r.custom_domain, "domain_ok": bool(r.domain_ok), "cname_target": rs.cname_target(),
            "brand_name": r.brand_name, "logo_url": r.logo_url, "primary_color": r.primary_color, "accent_color": r.accent_color, "support_email": r.support_email,
            "support_phone": r.support_phone, "tagline": r.tagline, "default_rate": r.default_rate, "powered_by": bool(r.powered_by),
            "voice_slabs": r.voice_slabs or [], "ivr_slabs": r.ivr_slabs or [], "ivr_wholesale_rate": _ivr_floor(),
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


# ---------------- the platform owner ----------------

@router.get("/admin/resellers")
async def admin_list(base=Depends(require_admin)):
    session, _ = base
    out = []
    for r in (await session.scalars(select(ProductResellerModel).order_by(ProductResellerModel.created_at.desc()))).all():
        ws = await session.get(ProductWorkspaceModel, r.workspace_id)
        out.append({"id": ws.public_id, "name": ws.name, "slug": r.slug, "brand_name": r.brand_name, "status": r.status, "address": rs.address_of(r), "custom_domain": r.custom_domain,
                    "domain_ok": bool(r.domain_ok), "powered_by": bool(r.powered_by), "wholesale_rate": await rs.wholesale_rate(session, r), "customers": await rs.customer_count(session, r)})
    return out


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
