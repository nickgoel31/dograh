"""A reseller's own payment accounts over HTTP, and the page a customer comes back to after paying."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from api.db.product_models import ProductPaymentModel, ProductResellerGatewayModel
from api.product import audit, reseller_pay as rp
from api.product.deps import Ctx, get_session, require
from api.product.errors import product_error
from api.product.payments import PaymentError, WalletGateway, get_wallet
from api.product.reseller_router import _mine
from api.product.roles import Perm
from api.utils import rate_limit

router = APIRouter(prefix="/product", tags=["reseller-payments"])


class GatewayIn(BaseModel):
    credentials: dict[str, str] = Field(default_factory=dict)
    sandbox: bool = False


async def _saved(ctx: Ctx) -> list[dict]:
    rows = (await ctx.session.scalars(select(ProductResellerGatewayModel).where(ProductResellerGatewayModel.workspace_id == ctx.workspace.id).order_by(ProductResellerGatewayModel.id))).all()
    return [rp.describe(r) for r in rows]


@router.get("/reseller/payments")
async def payment_accounts(ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    await _mine(ctx)
    return {"providers": rp.catalog(), "saved": await _saved(ctx)}


@router.put("/reseller/payments/{provider}")
async def save_account(provider: str, body: GatewayIn, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    await _mine(ctx)
    if provider not in rp.PROVIDERS:
        raise product_error(404, "unknown_provider", "That payment service isn't supported.")
    try:
        await rp.save_gateway(ctx.session, ctx.workspace.id, provider, body.credentials, body.sandbox)
    except PaymentError as e:
        raise product_error(400, "bad_payment_keys", str(e))
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "reseller.payment_account_saved", provider)  # never the keys themselves
    await ctx.session.commit()
    return {"providers": rp.catalog(), "saved": await _saved(ctx)}


async def _row(ctx: Ctx, provider: str) -> ProductResellerGatewayModel:
    row = await ctx.session.scalar(select(ProductResellerGatewayModel).where(ProductResellerGatewayModel.workspace_id == ctx.workspace.id, ProductResellerGatewayModel.provider == provider))
    if row is None:
        raise product_error(404, "not_connected", "Connect this payment service first.")
    return row


@router.post("/reseller/payments/{provider}/activate")
async def use_account(provider: str, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    """Customers pay through exactly one account at a time."""
    await _mine(ctx)
    row = await _row(ctx, provider)
    for other in (await ctx.session.scalars(select(ProductResellerGatewayModel).where(ProductResellerGatewayModel.workspace_id == ctx.workspace.id))).all():
        other.active = other.id == row.id
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "reseller.payment_account_used", provider)
    await ctx.session.commit()
    return {"providers": rp.catalog(), "saved": await _saved(ctx)}


@router.post("/reseller/payments/{provider}/pause")
async def pause_account(provider: str, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    await _mine(ctx)
    (await _row(ctx, provider)).active = False
    await ctx.session.commit()
    return {"providers": rp.catalog(), "saved": await _saved(ctx)}


@router.delete("/reseller/payments/{provider}")
async def remove_account(provider: str, ctx: Ctx = Depends(require(Perm.BILLING_MANAGE))):
    await _mine(ctx)
    await ctx.session.delete(await _row(ctx, provider))
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "reseller.payment_account_removed", provider)
    await ctx.session.commit()
    return {"providers": rp.catalog(), "saved": await _saved(ctx)}


def _ip(request: Request) -> str:
    return (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "x")).split(",")[0].strip()


@router.api_route("/pay/return/{order_id}", methods=["GET", "POST"])
async def came_back(order_id: str, request: Request, session=Depends(get_session), wallet: WalletGateway = Depends(get_wallet)):
    """Where the gateway sends the customer after paying. Nothing in the request is trusted: the gateway itself is asked whether it was paid."""
    await rate_limit.enforce(f"payret:{_ip(request)}", 60, 300, "Too many attempts. Try again in a few minutes.")
    pay = await session.scalar(select(ProductPaymentModel).where(ProductPaymentModel.order_id == order_id, ProductPaymentModel.kind == "reseller"))
    state = await rp.refresh(session, wallet, pay) if pay is not None else "failed"
    return RedirectResponse(f"/billing?topup={state}", status_code=303)
