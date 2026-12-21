"""Read-only customer lookup for the owner's WhatsApp support bot.

Guarded by its own token (not the admin one): set PLATFORM_SUPPORT_TOKEN on the server (``openssl rand -hex 32``) and send
``Authorization: Bearer <token>``. With no token set these addresses do not exist (404). Everything here is READ-ONLY:
no wallet changes, no logins, no refunds. The bot sends the customer a top-up link; a human does anything that moves money.

    GET /api/v1/support-bot/customer?phone=<number>   one customer, found by the WhatsApp number they verified with us (full details)
    GET /api/v1/support-bot/account?email=<address>   does an account exist for this email? Only basic facts: anyone can type any email on WhatsApp, so no billing details
"""

from __future__ import annotations

import hmac
import os
import re
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.models import UserModel
from api.db.product_models import (
    ProductAgentModel, ProductBillingSettingsModel, ProductInvoiceModel, ProductMembershipModel, ProductPaymentModel,
    ProductUserProfileModel, ProductWorkspaceModel,
)
from api.product import billing as bl
from api.product import config, emailer, swarvo_api
from api.product.deps import get_session
from api.product.errors import product_error
from api.product.payments import WalletGateway, get_wallet

router = APIRouter(prefix="/support-bot", tags=["support-bot"])


async def support_token(authorization: str | None = Header(default=None)) -> None:
    expected = os.getenv("PLATFORM_SUPPORT_TOKEN", "").strip()
    if not expected:
        raise product_error(404, "not_found", "Not found.")
    given = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else ""
    if not given or not hmac.compare_digest(given.encode(), expected.encode()):
        raise product_error(401, "bad_token", "That token isn't valid.")


def _mask_email(e: str | None) -> str:
    if not e or "@" not in e:
        return ""
    name, host = e.split("@", 1)
    return f"{name[:2]}{'•' * max(len(name) - 2, 1)}@{host}"


async def _find(session: AsyncSession, phone: str) -> tuple[ProductWorkspaceModel, UserModel | None] | None:
    """The account whose verified WhatsApp number matches (last 10 digits, so +91 or not does not matter)."""
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 10:
        return None
    tail = "%" + digits[-10:]
    uid = await session.scalar(select(ProductUserProfileModel.user_id).where(ProductUserProfileModel.verified_phone.like(tail)).limit(1))
    if uid is not None:
        ws = await session.scalar(select(ProductWorkspaceModel).where(ProductWorkspaceModel.owner_user_id == uid, ProductWorkspaceModel.parent_workspace_id.is_(None)).order_by(ProductWorkspaceModel.id).limit(1))
        if ws is not None:
            return ws, await session.get(UserModel, uid)
    wid = await session.scalar(select(ProductBillingSettingsModel.workspace_id).where(ProductBillingSettingsModel.verified_phone.like(tail)).limit(1))
    if wid is not None:
        ws = await session.get(ProductWorkspaceModel, wid)
        if ws is not None:
            return ws, await session.get(UserModel, ws.owner_user_id)
    return None


@router.get("/customer", dependencies=[Depends(support_token)])
async def customer(phone: str = Query(min_length=6, max_length=24), session: AsyncSession = Depends(get_session), wallet: WalletGateway = Depends(get_wallet)):
    from api.product.admin_router import _calls, _number_rows

    found = await _find(session, phone)
    if found is None:
        return {"found": False, "note": "No account has verified this WhatsApp number. Ask the customer for the email they signed up with and hand over to a person."}
    ws, user = found
    try:
        w = await wallet.summary(ws.live_org_id)
    except Exception:  # noqa: BLE001
        w = {}
    start, end = bl.month_bounds(bl.current_period())
    entries = await bl.usage_entries(session, ws.live_org_id, start, end)
    payments = (await session.scalars(select(ProductPaymentModel).where(ProductPaymentModel.workspace_id == ws.id).order_by(ProductPaymentModel.id.desc()).limit(8))).all()
    invoices = (await session.scalars(select(ProductInvoiceModel).where(ProductInvoiceModel.workspace_id == ws.id).order_by(ProductInvoiceModel.period.desc()).limit(6))).all()
    agents = (await session.scalars(select(ProductAgentModel).where(ProductAgentModel.workspace_id == ws.id).order_by(ProductAgentModel.id.desc()))).all()
    tts = await swarvo_api.usage_report(session, ws.id, 30)
    now = datetime.now(UTC)
    profile = await session.get(ProductUserProfileModel, user.id) if user else None
    return {
        "found": True,
        "customer": {"name": (profile.display_name if profile else None) or "", "email": _mask_email(user.email if user else None), "company": ws.name,
                     "since": ws.created_at.isoformat() if ws.created_at else None, "suspended": bool(ws.suspended)},
        "wallet": {"currency": config.CURRENCY, "balance": float(w.get("balance", 0) or 0), "minutes_left": float(w.get("minutes_available", 0) or 0), "low": bool(w.get("low_balance"))},
        "this_month": {"minutes": round(sum(e["minutes"] for e in entries), 2), "spend": round(sum(e["value"] for e in entries), 2), "calls_30d": (await _calls(session, [ws.live_org_id], now - timedelta(days=30))).get(ws.live_org_id, 0)},
        "payments": [{"amount": p.amount, "currency": p.currency, "status": "expired" if p.status == "created" and p.created_at and now - (p.created_at if p.created_at.tzinfo else p.created_at.replace(tzinfo=UTC)) > timedelta(minutes=30) else p.status,
                      "at": p.created_at.isoformat() if p.created_at else None} for p in payments],
        "invoices": [{"number": i.number, "period": i.period, "minutes": i.minutes, "total": i.total, "currency": i.currency} for i in invoices],
        "numbers": [{"number": n["number"], "active": n["active"], "answers": n["agent_name"] or n["ivr_name"] or "nothing", "issues": n["issues"]} for n in await _number_rows(session, ws)],
        "agents": [{"name": a.name, "status": a.status} for a in agents[:20]],
        "text_to_speech": {"minutes_30d": tts["totals"]["minutes"], "spend_30d": tts["totals"]["cost"], "requests_30d": tts["totals"]["requests"], "characters_30d": tts["totals"]["characters"]},
        "links": {"top_up": f"{emailer.app_url()}/billing", "invoices": f"{emailer.app_url()}/billing"},
        "bot_rules": "Read-only. Send the top-up link for payments. Hand over to a person for refunds, wallet changes, passwords and anything the data does not explain.",
    }


@router.get("/account", dependencies=[Depends(support_token)])
async def account(email: str = Query(min_length=5, max_length=254), session: AsyncSession = Depends(get_session), wallet: WalletGateway = Depends(get_wallet)):
    """Basic facts for a typed email. Deliberately small: nobody has proved they own this email, so no payments, invoices, numbers or usage."""
    user = await session.scalar(select(UserModel).where(UserModel.email == email.strip().lower()).limit(1))
    ws = None
    if user is not None:
        ws = await session.scalar(select(ProductWorkspaceModel).where(ProductWorkspaceModel.owner_user_id == user.id, ProductWorkspaceModel.parent_workspace_id.is_(None)).order_by(ProductWorkspaceModel.id).limit(1))
    if user is None or ws is None:
        return {"exists": False, "note": "No account with that email. It may be spelled differently or be another address. Hand over to a person."}
    try:
        w = await wallet.summary(ws.live_org_id)
    except Exception:  # noqa: BLE001
        w = {}
    profile = await session.get(ProductUserProfileModel, user.id)
    return {
        "exists": True, "email": _mask_email(user.email), "since": ws.created_at.isoformat() if ws.created_at else None, "suspended": bool(ws.suspended),
        "whatsapp_verified": bool(profile and profile.verified_phone), "wallet_low": bool(w.get("low_balance")),
        "links": {"top_up": f"{emailer.app_url()}/billing", "sign_in": emailer.app_url() or ""},
        "bot_rules": "Not proven to be this customer. Share nothing beyond this. For billing details ask them to verify their WhatsApp number in the app, or hand over to a person.",
    }
