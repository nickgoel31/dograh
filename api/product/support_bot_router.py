"""The support chat assistant's API. See support_bot.py for what a token allows."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field

from api.product import emailer
from api.product import support_bot as sb
from api.product.deps import Ctx, get_ctx, get_session
from api.product.errors import product_error
from api.product.payments import WalletGateway, get_wallet
from api.utils import rate_limit

# Signed-in people ask for a token here; the chat flow uses it below.
router = APIRouter(prefix="/product/support", tags=["support"])
bot = APIRouter(prefix="/support-bot", tags=["support-bot"], include_in_schema=False)


@router.post("/token")
async def token(ctx: Ctx = Depends(get_ctx)):
    """A short-lived token for the chat assistant, with the details it greets the person with."""
    return {"token": sb.make_token(ctx.user.id, ctx.workspace.id), "expires_in": sb.TOKEN_SECONDS, "name": await sb.first_name(ctx),
            "email": ctx.user.email, "workspace": ctx.workspace.name}


async def bot_ctx(authorization: str | None = Header(default=None), session=Depends(get_session)) -> Ctx:
    raw = authorization[7:] if authorization and authorization.lower().startswith("bearer ") else ""
    ctx = await sb.ctx_for(session, raw)
    if ctx is None:
        raise product_error(401, "bad_token", "This chat session has expired. Please refresh the page.")
    await rate_limit.enforce(f"supbot:{ctx.workspace.id}", 240, 600, "That is a lot of questions. Please wait a few minutes.")
    return ctx


@bot.post("/context")
async def context(ctx: Ctx = Depends(bot_ctx), wallet: WalletGateway = Depends(get_wallet)):
    return await sb.context(ctx, wallet)


@bot.post("/billing")
async def billing(ctx: Ctx = Depends(bot_ctx), wallet: WalletGateway = Depends(get_wallet)):
    w = await sb.wallet_view(ctx, wallet)
    payments, trouble = await sb.payments_view(ctx)
    text = (f"Wallet balance: {sb.money(w['balance'])} (about {w['minutes']:.0f} minutes left). Low balance: {'yes' if w['low'] else 'no'}."
            + (" This account spends from its parent's wallet." if w["shared"] else "") + f"\nRecent top-ups:\n{payments}")
    return {"text": text, "balance": f"{w['balance']:.2f}", "minutes": f"{w['minutes']:.0f}", "low_balance": "yes" if w["low"] else "no", "payment_trouble": str(trouble)}


@bot.post("/numbers")
async def numbers(ctx: Ctx = Depends(bot_ctx)):
    text, count = await sb.numbers_view(ctx)
    status, note = await sb.kyc_view(ctx)
    return {"text": f"{text}\nIdentity check (KYC): {status}" + (f". Note from the reviewer: {note}" if note else "."), "count": str(count), "kyc_status": status, "kyc_note": note}


@bot.post("/calls")
async def calls(ctx: Ctx = Depends(bot_ctx)):
    text, failed, last = await sb.calls_view(ctx)
    return {"text": text, "failed_count": str(failed), "last_outcome": last}


@bot.post("/tickets")
async def tickets(ctx: Ctx = Depends(bot_ctx)):
    text, open_n = await sb.tickets_view(ctx)
    return {"text": text, "open_count": str(open_n)}


class KbBody(BaseModel):
    question: str = Field(default="", max_length=500)


@bot.post("/kb")
async def kb(body: KbBody, ctx: Ctx = Depends(bot_ctx)):
    """The help articles closest to a question, so the assistant answers from them."""
    return {"kb": sb.knowledge(body.question) or "No matching help article."}


class TicketBody(BaseModel):
    topic: str = Field(default="General", max_length=40)
    summary: str = Field(default="", max_length=800)
    transcript: str = Field(default="", max_length=4000)


@bot.post("/ticket")
async def ticket(body: TicketBody, ctx: Ctx = Depends(bot_ctx), wallet: WalletGateway = Depends(get_wallet), mailer: emailer.Mailer = Depends(emailer.get_mailer)):
    """File a support request with the person's account details and the chat attached, for the team to answer."""
    await rate_limit.enforce(f"supticket:{ctx.workspace.id}", 8, 3600, "You have sent several requests. Please wait before sending another.")
    snapshot = (await sb.context(ctx, wallet))["summary"]
    return await sb.create_ticket(ctx, mailer, topic=body.topic, summary=body.summary, transcript=body.transcript, snapshot=snapshot)


@router.post("/request")
async def request_help(body: TicketBody, ctx: Ctx = Depends(get_ctx), wallet: WalletGateway = Depends(get_wallet), mailer: emailer.Mailer = Depends(emailer.get_mailer)):
    """The in-app chat's "Talk to a person": files a support request with the chat attached, exactly like the old chat flow did."""
    await rate_limit.enforce(f"supticket:{ctx.workspace.id}", 8, 3600, "You have sent several requests. Please wait before sending another.")
    snapshot = (await sb.context(ctx, wallet))["summary"]
    return await sb.create_ticket(ctx, mailer, topic=body.topic, summary=body.summary, transcript=body.transcript, snapshot=snapshot)
