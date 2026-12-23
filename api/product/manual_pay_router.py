"""Manual UPI / QR payments between a company (or a main account) and the people it sells to.

The seller saves a UPI id and/or QR picture. A customer sees them, pays the seller directly (nothing passes through us), and sends the amount, the UPI
reference and a screenshot. The seller checks it and credits the customer's wallet (or raises a sub-account's limit), or turns it down. Costs us nothing.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from api.db.product_models import ProductManualPayModel, ProductPayClaimModel, ProductResellerModel, ProductWorkspaceModel
from api.product import audit, resellers
from api.product.deps import Ctx, get_ctx, require
from api.product.errors import product_error
from api.product.ids import new_public_id
from api.product.payments import WalletGateway, get_wallet
from api.product.roles import Perm

router = APIRouter(prefix="/product/manual-pay", tags=["manual-pay"])

MAX_IMAGE = 450_000  # characters of a data: URL (about 330 KB of picture)
UPI_RE = re.compile(r"^[\w.\-]{2,64}@[A-Za-z][A-Za-z0-9.\-]{1,30}$")


def _image(v: str | None) -> str | None:
    v = (v or "").strip()
    if not v:
        return None
    if not v.startswith("data:image/") or len(v) > MAX_IMAGE:
        raise product_error(400, "bad_image", "Use a small PNG or JPG picture (under about 300 KB).")
    return v


class PayeeIn(BaseModel):
    upi_id: str | None = Field(default=None, max_length=80)
    payee_name: str | None = Field(default=None, max_length=80)
    qr_image: str | None = Field(default=None, max_length=MAX_IMAGE + 10)
    note: str | None = Field(default=None, max_length=300)
    enabled: bool = True


class ClaimIn(BaseModel):
    amount: float = Field(gt=0, le=10_000_000)
    reference: str | None = Field(default=None, max_length=60)
    screenshot: str | None = Field(default=None, max_length=MAX_IMAGE + 10)


class DecideIn(BaseModel):
    amount: float | None = Field(default=None, gt=0, le=10_000_000)
    note: str | None = Field(default=None, max_length=200)


async def seller_of(session, ws: ProductWorkspaceModel) -> tuple[ProductWorkspaceModel | None, str | None]:
    """Who this workspace pays by hand: its company, or the main account it is a sub-account of. (None, None) for everyone else."""
    if ws.reseller_workspace_id is not None:
        seller = await session.get(ProductWorkspaceModel, ws.reseller_workspace_id)
        r = await session.get(ProductResellerModel, ws.reseller_workspace_id)
        return seller, (r.brand_name if r else None)
    if ws.parent_workspace_id is not None:
        return await session.get(ProductWorkspaceModel, ws.parent_workspace_id), None
    return None, None


def _payee_out(p: ProductManualPayModel | None) -> dict:
    return {"upi_id": p.upi_id if p else None, "payee_name": p.payee_name if p else None, "qr_image": p.qr_image if p else None,
            "note": p.note if p else None, "enabled": bool(p.enabled) if p else False}


def _claim_out(c: ProductPayClaimModel, who: str | None = None, with_image: bool = True) -> dict:
    return {"id": c.public_id, "amount": c.amount, "reference": c.reference, "status": c.status, "credited": c.decided_amount, "note": c.decision_note,
            "created": c.created_at, "decided": c.decided_at, "from": who, "screenshot": c.screenshot if with_image else None, "has_screenshot": bool(c.screenshot)}


# ---------------- the seller's own payment details ----------------

@router.get("/mine")
async def mine(ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    return _payee_out(await ctx.session.get(ProductManualPayModel, ctx.workspace.id))


@router.put("/mine")
async def save_mine(body: PayeeIn, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    upi = (body.upi_id or "").strip() or None
    if upi and not UPI_RE.match(upi):
        raise product_error(400, "bad_upi", "That doesn't look like a UPI id. It looks like name@paytm or 9876543210@ptyes.")
    qr = _image(body.qr_image)
    if not upi and not qr:
        raise product_error(400, "nothing_to_pay", "Add a UPI id, a QR picture, or both.")
    p = await ctx.session.get(ProductManualPayModel, ctx.workspace.id)
    if p is None:
        p = ProductManualPayModel(workspace_id=ctx.workspace.id)
        ctx.session.add(p)
    p.upi_id, p.payee_name, p.qr_image, p.note, p.enabled = upi, (body.payee_name or "").strip() or None, qr, (body.note or "").strip() or None, body.enabled
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "manualpay.save", upi or "qr")
    await ctx.session.commit()
    return _payee_out(p)


@router.delete("/mine")
async def remove_mine(ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    p = await ctx.session.get(ProductManualPayModel, ctx.workspace.id)
    if p is not None:
        await ctx.session.delete(p)
        await ctx.session.commit()
    return {"ok": True}


# ---------------- the customer's side ----------------

@router.get("/payee")
async def payee(ctx: Ctx = Depends(get_ctx)):
    """Where this account pays by hand (its company's or main account's details), or nothing when it has no one to pay."""
    seller, brand = await seller_of(ctx.session, ctx.workspace)
    if seller is None:
        return {"available": False}
    p = await ctx.session.get(ProductManualPayModel, seller.id)
    if p is None or not p.enabled:
        return {"available": False}
    return {"available": True, "to": brand or seller.name, **_payee_out(p)}


@router.get("/claims")
async def my_claims(ctx: Ctx = Depends(get_ctx)):
    rows = (await ctx.session.scalars(select(ProductPayClaimModel).where(ProductPayClaimModel.workspace_id == ctx.workspace.id).order_by(ProductPayClaimModel.id.desc()).limit(30))).all()
    return {"claims": [_claim_out(c, with_image=False) for c in rows]}


@router.post("/claims", status_code=201)
async def send_claim(body: ClaimIn, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    seller, _ = await seller_of(ctx.session, ctx.workspace)
    p = await ctx.session.get(ProductManualPayModel, seller.id) if seller else None
    if seller is None or p is None or not p.enabled:
        raise product_error(400, "no_payee", "There is nobody set up to receive a payment from this account.")
    shot = _image(body.screenshot)
    if not shot and not (body.reference or "").strip():
        raise product_error(400, "need_proof", "Add the payment screenshot or the UPI reference number.")
    pending = await ctx.session.scalar(select(ProductPayClaimModel.id).where(ProductPayClaimModel.workspace_id == ctx.workspace.id, ProductPayClaimModel.status == "pending").limit(5).offset(4))
    if pending:
        raise product_error(429, "too_many_pending", "You already have several payments waiting to be checked. Please wait for them first.")
    c = ProductPayClaimModel(public_id=new_public_id("pay"), workspace_id=ctx.workspace.id, to_workspace_id=seller.id, amount=round(body.amount, 2),
                             reference=(body.reference or "").strip() or None, screenshot=shot, created_by=ctx.user.id)
    ctx.session.add(c)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "manualpay.claim", c.public_id, {"amount": c.amount})
    await ctx.session.commit()
    return _claim_out(c, with_image=False)


# ---------------- the seller checks and credits ----------------

@router.get("/inbox")
async def inbox(status: str | None = None, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    q = select(ProductPayClaimModel).where(ProductPayClaimModel.to_workspace_id == ctx.workspace.id)
    if status in ("pending", "credited", "rejected"):
        q = q.where(ProductPayClaimModel.status == status)
    rows = (await ctx.session.scalars(q.order_by(ProductPayClaimModel.id.desc()).limit(60))).all()
    names = {w.id: w.name for w in (await ctx.session.scalars(select(ProductWorkspaceModel).where(ProductWorkspaceModel.id.in_([c.workspace_id for c in rows])))).all()} if rows else {}
    return {"claims": [_claim_out(c, names.get(c.workspace_id)) for c in rows]}


async def _mine_claim(ctx: Ctx, public_id: str) -> ProductPayClaimModel:
    c = await ctx.session.scalar(select(ProductPayClaimModel).where(ProductPayClaimModel.public_id == public_id, ProductPayClaimModel.to_workspace_id == ctx.workspace.id).with_for_update())
    if c is None:
        raise product_error(404, "no_claim", "We couldn't find that payment.")
    if c.status != "pending":
        raise product_error(409, "already_decided", "That payment was already dealt with.")
    return c


@router.post("/inbox/{public_id}/credit")
async def credit(public_id: str, body: DecideIn, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE)), wallet: WalletGateway = Depends(get_wallet)):
    """Money arrived: add it to the payer's wallet (a company's customer), or raise the payer's spending limit (a sub-account, which spends the main account's own wallet)."""
    from api.db.models import OrganizationModel

    c = await _mine_claim(ctx, public_id)
    payer = await ctx.session.get(ProductWorkspaceModel, c.workspace_id)
    amount = round(body.amount or c.amount, 2)
    label = f"Payment {c.reference or c.public_id}"
    if payer.reseller_workspace_id == ctx.workspace.id:
        await wallet.credit(payer.live_org_id, amount, label, f"mp:{c.public_id}:{uuid.uuid4().hex[:8]}")
    elif payer.parent_workspace_id == ctx.workspace.id:
        org = await ctx.session.get(OrganizationModel, payer.live_org_id)
        if org.wallet_cap_value:  # only a limited sub-account has a limit to raise
            org.wallet_cap_value = round(float(org.wallet_cap_value) + amount, 2)
    else:
        raise product_error(400, "not_yours", "That account isn't yours to credit.")
    c.status, c.decided_amount, c.decision_note, c.decided_at = "credited", amount, (body.note or "").strip() or None, datetime.now(UTC)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "manualpay.credit", c.public_id, {"amount": amount})
    await ctx.session.commit()
    await resellers.warn_if_short(ctx.session, payer)
    return _claim_out(c, payer.name, with_image=False)


@router.post("/inbox/{public_id}/reject")
async def reject(public_id: str, body: DecideIn, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    c = await _mine_claim(ctx, public_id)
    c.status, c.decision_note, c.decided_at = "rejected", (body.note or "").strip() or "Not received", datetime.now(UTC)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "manualpay.reject", c.public_id)
    await ctx.session.commit()
    return _claim_out(c, with_image=False)
