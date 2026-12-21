"""The support chat assistant: what it may know about the person it is talking to, and how it files a support request.

The assistant is a Typebot flow (bot.swarvoai.com). The web app asks `/product/support/token` for a short-lived signed token and hands it to the chat; the
flow sends it back on every call to `/support-bot/*`. A token names one person in one workspace, expires after a few hours and can only READ the
account's own summary and file support requests: it cannot spend money, change settings or touch another workspace.

Everything here returns short plain-text summaries, written so a language model can answer from them without inventing anything.
"""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy import func, select
from sqlalchemy.orm import load_only

from api.constants import OSS_JWT_SECRET
from api.db.models import TelephonyPhoneNumberModel, UserModel, WorkflowRunModel
from api.db.product_models import (
    ProductAgentModel, ProductIvrModel, ProductPaymentModel, ProductSupportMessageModel, ProductUserProfileModel,
)
from api.product import config
from api.product.deps import Ctx
from api.product.help_content import ARTICLES

_KEY = OSS_JWT_SECRET + ":support-bot"
TOKEN_SECONDS = 3 * 3600
STOP = {"the", "a", "an", "to", "of", "and", "or", "my", "how", "do", "i", "is", "it", "can", "what", "in", "on", "for", "you", "your", "me", "with", "why", "not", "this", "that"}

# Facts about newer features that the help articles do not cover yet. Short, plain and true to how the product works.
FACTS = [
    ("ivr", "Swarvo IVR phone menus", "IVR",
     "Build a phone menu in Menus (press 1 for sales, 2 for support). Each step can be spoken by a voice or play your own recording: record in the browser or upload an mp3 or wav file. "
     "Drag steps to build the menu, use Try it to test it free, press Go live, then attach it to a number in Phone Numbers. Get a real call rings your own phone with the menu. "
     "An IVR call costs Rs 1 per minute, or Rs 0.50 per 30 seconds if your account is billed every 30 seconds."),
    ("ivr-fix", "A menu does not answer or key presses are ignored", "IVR",
     "Check the menu is Live (not Draft or Paused) and attached to the number in Phone Numbers. Menus cannot go live while a step is unfinished: fix the red notice at the top. "
     "If callers hear the menu but keys do nothing, try Get a real call from the Try it tab, and tell us the time of the call so we can look at it."),
    ("call-limit", "Cut a call after a set time", "Calls",
     "Both phone menus and AI agents can end a call automatically after a number of seconds or minutes. Set it in the agent's call settings, or in the menu's Settings under Call length. "
     "The caller hears a polite goodbye first."),
    ("billing-cycle", "Billed per minute or per 30 seconds", "Billing",
     "Calls are billed in blocks: either per minute or per 30 seconds. The platform owner sets the billing cycle for each customer. A call is rounded up to the next block."),
    ("whatsapp", "WhatsApp follow-ups after calls", "WhatsApp",
     "Open WhatsApp follow-ups to send a message after a call ends, for example a thank-you or a booking link. Messages go out through the WhatsApp number you connect, and you can send a test to a number you have verified. "
     "The Sends log shows every message and whether it was delivered."),
    ("subaccounts", "Sub-accounts", "Account",
     "Create sub-accounts for your own customers or teams. They spend from your wallet, so they do not need to top up. You can set a monthly limit in minutes or rupees, pause and resume a sub-account, and download its usage."),
    ("kyc", "Identity check (KYC) for Indian numbers", "Phone numbers",
     "Indian numbers need an identity check before they work. Submit your PAN and an address proof under Phone Numbers. The status becomes Approved when it is done, or Rejected with a note on what to fix. "
     "You can send the documents again after a rejection."),
    ("number-silent", "A number does not ring or the agent does not answer", "Phone numbers",
     "Check four things: the number is Active, an agent or menu is attached to it, that agent is Live, and your wallet has balance. If the number is Pending, it is still being set up or waiting for the identity check."),
    ("payment", "A payment did not show up", "Billing",
     "A top-up shows on your wallet as soon as the payment is confirmed, usually within a minute. If the money left your bank but the balance did not change, send us the payment ID or the amount and the time, and we will check it."),
    ("pixel", "Swarvo Pixel device", "Pixel",
     "Pixel is the voice device that talks to your agent. Sign in with your device on the login screen. If it sounds choppy, make sure it is on a stable Wi-Fi connection and update its firmware."),
]


# ---------------- the token ----------------
def make_token(user_id: int, workspace_id: int) -> str:
    return jwt.encode({"sub": str(user_id), "ws": workspace_id, "aud": "support-bot", "exp": datetime.now(UTC) + timedelta(seconds=TOKEN_SECONDS)}, _KEY, algorithm="HS256")


def read_token(token: str) -> tuple[int, int] | None:
    """(user id, workspace id) for a valid token, otherwise None."""
    try:
        d = jwt.decode(token, _KEY, algorithms=["HS256"], audience="support-bot")
        return int(d["sub"]), int(d["ws"])
    except Exception:  # noqa: BLE001
        return None


async def ctx_for(session, token: str) -> Ctx | None:
    """The person and workspace a token names, if they still belong together. Always the Live side."""
    ids = read_token(token or "")
    if ids is None:
        return None
    from api.product.service import list_workspaces

    user = await session.get(UserModel, ids[0])
    if user is None:
        return None
    view = next((v for v in await list_workspaces(session, user.id) if v.workspace.id == ids[1]), None)
    return Ctx(session, user, view.workspace, view.role, "live") if view else None


# ---------------- small helpers ----------------
def money(x: float) -> str:
    return f"₹{x:,.2f}" if config.CURRENCY == "INR" else f"{x:,.2f} {config.CURRENCY}"


def ago(dt: datetime | None, now: datetime | None = None) -> str:
    if dt is None:
        return "unknown time"
    now = now or datetime.now(UTC)
    dt = dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    s = max(0, int((now - dt).total_seconds()))
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{s // 60} min ago"
    if s < 86400:
        return f"{s // 3600} h ago"
    return f"{s // 86400} days ago"


def ticket_ref(ticket_id: int) -> str:
    return f"SUP-{ticket_id:05d}"


async def first_name(ctx: Ctx) -> str:
    prof = await ctx.session.get(ProductUserProfileModel, ctx.user.id)
    name = (prof.display_name if prof else None) or ""
    name = name.strip() or (ctx.user.email or "there").split("@")[0]
    return re.split(r"[\s._-]+", name)[0].capitalize() if name else "there"


# ---------------- what the assistant can see ----------------
async def wallet_view(ctx: Ctx, wallet) -> dict:
    w = await wallet.summary(ctx.workspace.live_org_id)
    return {"balance": float(w.get("balance", 0) or 0), "minutes": float(w.get("minutes_available", 0) or 0), "low": bool(w.get("low_balance")), "shared": bool(w.get("shared"))}


async def payments_view(ctx: Ctx, limit: int = 5) -> tuple[str, int]:
    """Recent top-ups in words, and how many look stuck (an order nobody finished, or a cancelled one, in the last week)."""
    rows = (await ctx.session.scalars(select(ProductPaymentModel).where(ProductPaymentModel.workspace_id == ctx.workspace.id).order_by(ProductPaymentModel.id.desc()).limit(limit))).all()
    now, lines, trouble = datetime.now(UTC), [], 0
    for r in rows:
        at = r.created_at if (r.created_at is None or r.created_at.tzinfo) else r.created_at.replace(tzinfo=UTC)
        status = "pending" if r.status == "created" and at and now - at <= timedelta(minutes=30) else "expired (not completed)" if r.status == "created" else "cancelled" if r.status == "canceled" else r.status
        if status != "paid" and status != "pending" and at and now - at <= timedelta(days=7):
            trouble += 1
        lines.append(f"• {money(r.amount)} top-up, {status}, {ago(at)}, order {r.order_id}")
    return ("\n".join(lines) if lines else "No top-ups yet."), trouble


async def numbers_view(ctx: Ctx) -> tuple[str, int]:
    from api.product import numbers_router as nr

    rows = (await ctx.session.scalars(select(TelephonyPhoneNumberModel).where(TelephonyPhoneNumberModel.organization_id == ctx.org_id).order_by(TelephonyPhoneNumberModel.id))).all()
    agents = await nr._agents_by_workflow(ctx)
    lines = []
    for r in rows:
        n = nr._out(r, agents)
        what = f"answered by agent {n.agent_name}" if n.agent_name else "plays a menu" if n.ivr_id else "nothing attached yet"
        lines.append(f"• {n.number}: {n.status}, {what}")
    return ("\n".join(lines) if lines else "No phone numbers yet."), len(rows)


async def kyc_view(ctx: Ctx) -> tuple[str, str]:
    from api.product import kyc_router

    row = await kyc_router.get_row(ctx.session, ctx.workspace.id)
    if row is None:
        return "none", ""
    return row.status, (row.note or "")


async def calls_view(ctx: Ctx, limit: int = 6) -> tuple[str, int, str]:
    """The last few calls in words, how many of them failed, and how the newest one ended."""
    from api.product import conversations_router as cr

    agents = await cr._agents(ctx)
    await cr._load_rate(ctx)
    stmt = cr._scope(ctx).options(load_only(
        WorkflowRunModel.id, WorkflowRunModel.workflow_id, WorkflowRunModel.created_at, WorkflowRunModel.is_completed,
        WorkflowRunModel.cost_info, WorkflowRunModel.usage_info, WorkflowRunModel.initial_context, WorkflowRunModel.gathered_context,
    )).order_by(WorkflowRunModel.created_at.desc(), WorkflowRunModel.id.desc()).limit(limit)
    rows = (await ctx.session.scalars(stmt)).all()
    calls, lines, failed = [cr._out(ctx, r, agents) for r in rows], [], 0
    for c in calls:
        at = datetime.fromisoformat(c.time) if c.time else None
        failed += c.outcome == "failed"
        note = f" ({c.fail_reason})" if c.fail_reason else ""
        lines.append(f"• {ago(at)}: agent {c.agent_name or 'unknown'}, {c.outcome or 'in progress'}, {c.duration} s, {money(c.cost)}{note}")
    return ("\n".join(lines) if lines else "No calls yet."), failed, (calls[0].outcome or "in progress") if calls else "none"


async def tickets_view(ctx: Ctx, limit: int = 5) -> tuple[str, int]:
    rows = (await ctx.session.scalars(select(ProductSupportMessageModel).where(ProductSupportMessageModel.workspace_id == ctx.workspace.id).order_by(ProductSupportMessageModel.id.desc()).limit(limit))).all()
    lines, open_n = [], 0
    for t in rows:
        st = t.status or "open"
        open_n += st == "open"
        reply = f" Team reply: {t.reply}" if t.reply else ""
        lines.append(f"• {ticket_ref(t.id)} \"{t.subject[:70]}\", {st}, opened {ago(t.created_at)}.{reply}")
    return ("\n".join(lines) if lines else "No support requests yet."), open_n


async def context(ctx: Ctx, wallet) -> dict:
    """Everything the chat needs at the start: a one-paragraph picture of the account, and a few flags to greet the person with."""
    w = await wallet_view(ctx, wallet)
    kyc_status, kyc_note = await kyc_view(ctx)
    numbers_text, n_numbers = await numbers_view(ctx)
    _, failed, last = await calls_view(ctx)
    _, open_tickets = await tickets_view(ctx)
    _, bad_payments = await payments_view(ctx)
    agents = (await ctx.session.execute(select(ProductAgentModel.status, func.count()).where(ProductAgentModel.workspace_id == ctx.workspace.id).group_by(ProductAgentModel.status))).all()
    menus = (await ctx.session.execute(select(ProductIvrModel.status, func.count()).where(ProductIvrModel.workspace_id == ctx.workspace.id).group_by(ProductIvrModel.status))).all()
    count = lambda rows, k: dict(rows).get(k, 0)  # noqa: E731
    name = await first_name(ctx)
    alerts = []
    if w["low"]:
        alerts.append(f"your wallet balance is low ({money(w['balance'])})")
    if kyc_status == "rejected":
        alerts.append("your identity check was rejected" + (f": {kyc_note}" if kyc_note else ""))
    if bad_payments:
        alerts.append("a recent top-up did not complete")
    if failed:
        alerts.append(f"{failed} of your last calls failed")
    summary = "\n".join([
        f"Customer: {name} ({ctx.user.email}), workspace \"{ctx.workspace.name}\".",
        f"Wallet: {money(w['balance'])} balance, about {w['minutes']:.0f} minutes left" + (", low balance" if w["low"] else "") + (", shares its parent's wallet" if w["shared"] else "") + ".",
        f"Identity check (KYC): {kyc_status}" + (f" ({kyc_note})" if kyc_note else "") + ".",
        f"Phone numbers: {n_numbers}. " + numbers_text.replace("\n", " "),
        f"AI agents: {count(agents, 'live')} live, {count(agents, 'draft')} draft, {count(agents, 'paused')} paused. IVR menus: {count(menus, 'live')} live, {count(menus, 'draft')} draft.",
        f"Recent calls failed: {failed}. Newest call: {last}.",
        f"Open support requests: {open_tickets}.",
    ])
    return {"first_name": name, "summary": summary, "balance": f"{w['balance']:.2f}", "low_balance": "yes" if w["low"] else "no", "kyc_status": kyc_status,
            "open_tickets": str(open_tickets), "alerts": "; ".join(alerts), "has_alerts": "yes" if alerts else "no"}


# ---------------- answers from the help articles ----------------
def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP and len(w) > 1}


def knowledge(question: str, limit: int = 3, chars: int = 520) -> str:
    """The few help articles closest to a question, as plain text. The assistant answers from these and says so when they do not cover it."""
    qw = _words(question)
    scored = []
    for _id, title, _section, body in [*ARTICLES, *FACTS]:
        score = 3 * len(qw & _words(title)) + len(qw & _words(body))
        if score:
            scored.append((score, title, body))
    scored.sort(key=lambda x: -x[0])
    return "\n\n".join(f"{t}: {b[:chars]}" for _, t, b in scored[:limit])


# ---------------- support requests ----------------
async def create_ticket(ctx: Ctx, mailer, *, topic: str, summary: str, transcript: str, snapshot: str) -> dict:
    topic = re.sub(r"[^A-Za-z &/-]", "", topic or "General")[:24].strip() or "General"
    summary = (summary or "").strip()[:600] or "(no details given)"
    body = f"{summary}\n\n--- Account ---\n{snapshot}\n\n--- Chat ---\n{(transcript or '').strip()}"[:3990]
    row = ProductSupportMessageModel(workspace_id=ctx.workspace.id, user_id=ctx.user.id, subject=f"[{topic}] {summary}"[:160], body=body, topic=topic, status="open", source="bot")
    ctx.session.add(row)
    await ctx.session.flush()
    ref, email, ws, name = ticket_ref(row.id), ctx.user.email, ctx.workspace.name, await first_name(ctx)
    await ctx.session.commit()
    # There is no live team: a request is only as good as the email that tells someone about it. Send it to the team, and confirm to the customer.
    from api.product import resellers

    company = await resellers.support_for(ctx.session, ctx.workspace)  # a company's customer's request goes to the company, not to us
    sent_to_team = await _email(mailer, (support_recipient() if company is None else (company.get("email") or "")), f"Support request {ref}: {summary[:70]}",
                                f"Reply to this customer at {email}.\n\nFrom: {name} <{email}>, workspace \"{ws}\"\nTopic: {topic}\nReference: {ref}\n\n{body}")
    await _email(mailer, email, f"We received your request {ref}",
                 f"Hi {name},\n\nThanks for writing in. Our team has your request {ref} and will reply to this email address.\n\nWhat you told us:\n{summary}\n\n"
                 f"You can check its status any time in the chat, under “My support requests”.")
    return {"ticket_id": ref, "status": "open", "emailed": "yes" if sent_to_team else "no"}


def support_recipient() -> str:
    """Where new requests are emailed: PRODUCT_SUPPORT_EMAIL, otherwise the platform owner's address."""
    explicit = os.getenv("PRODUCT_SUPPORT_EMAIL", "").strip()
    if explicit:
        return explicit
    from api.product.admin_router import admin_emails

    owners = sorted(admin_emails())
    return owners[0] if owners else ""


async def _email(mailer, to: str, subject: str, text: str) -> bool:
    """Send one email without ever failing the request: the support request is saved either way."""
    if not to or not getattr(mailer, "enabled", False):
        return False
    try:
        return bool(await mailer.send(to, subject, text))
    except Exception:  # noqa: BLE001
        return False
