"""Emails for people using the Swarvo API (text to speech): a welcome when they pick it, and a nudge once they have used a lot.

Each email is sent once per workspace. The "already sent" mark is a hidden row in product_notifications (not shown in the bell, never pushed to phones).
Nothing here may break the request that triggered it: a missing mail setup or a failed send just means no email.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from html import escape

from sqlalchemy import func, select

from api.db.models import UserModel
from api.db.product_models import ProductNotificationModel, ProductTtsUsageModel, ProductUserProfileModel, ProductWorkspaceModel
from api.product import config, emailer

log = logging.getLogger(__name__)

CHARS_PER_MINUTE = 400  # about this much text is a minute of speech


def nudge_after_chars() -> int:
    try:
        return int(os.getenv("PRODUCT_TTS_NUDGE_CHARS", "50000") or 50000)
    except ValueError:
        return 50000


def _link(path: str) -> str:
    base = emailer.app_url()
    return f"{base}{path}" if base else path


async def _already(session, ws_id: int, key: str) -> bool:
    return bool(await session.scalar(select(ProductNotificationModel.id).where(ProductNotificationModel.workspace_id == ws_id, ProductNotificationModel.dedupe_key == key)))


async def _mark(session, ws_id: int, key: str, title: str) -> None:
    now = datetime.now(UTC)
    session.add(ProductNotificationModel(workspace_id=ws_id, kind="email", title=title[:160], body="", dedupe_key=key, push_only=True, pushed_at=now, read_at=now))
    await session.commit()


async def _person(session, ws: ProductWorkspaceModel) -> tuple[str, str] | None:
    """(name, email) of the workspace owner."""
    user = await session.get(UserModel, ws.owner_user_id)
    if user is None or not getattr(user, "email", None):
        return None
    profile = await session.get(ProductUserProfileModel, user.id)
    name = (profile.display_name if profile and profile.display_name else "") or user.email.split("@")[0]
    return name.split()[0] if name else "there", user.email


async def _send_once(session, ws: ProductWorkspaceModel, key: str, subject: str, text: str, html: str) -> bool:
    mailer = emailer.get_mailer()
    if not mailer.enabled or await _already(session, ws.id, key):
        return False
    who = await _person(session, ws)
    if who is None:
        return False
    if not await mailer.send(who[1], subject, text, html):
        return False
    await _mark(session, ws.id, key, subject)
    return True


async def welcome(session, ws: ProductWorkspaceModel) -> bool:
    """The welcome email for someone who chose the Swarvo API. Once per workspace."""
    from api.product import swarvo_api

    who = await _person(session, ws)
    if who is None:
        return False
    name, _ = who
    rate, _promo = await swarvo_api.rate_now(session, ws.id)
    keys, docs, play, bill = _link("/swarvo-api/keys"), _link("/swarvo-api/docs"), _link("/swarvo-api/text-to-speech"), _link("/billing")
    price = f"₹{rate:g} per minute of audio" if rate else "free for now"
    subject = f"Welcome to the {config.PRODUCT_NAME} API, {name}"
    text = (f"Hi {name},\n\nWelcome to the {config.PRODUCT_NAME} API. Our text to speech turns text into natural speech in 12 Indian languages, with live streaming for voice agents.\n\n"
            f"Start in three steps:\n1. Try a voice in the playground: {play}\n2. Create an API key: {keys}\n3. Call the API (it also works with the OpenAI SDKs): {docs}\n\n"
            f"You pay only for the audio you make: {price}. Your free credit is already in your wallet, so you can start right away. Top up any time: {bill}\n\n"
            f"Roughly {CHARS_PER_MINUTE} characters of text make a minute of speech.\n\nIf you get stuck, just reply to this email.\n")
    body = (f"<p>Hi {escape(name)},</p><p>Welcome to the {escape(config.PRODUCT_NAME)} API. Our text to speech turns text into natural speech in <b>12 Indian languages</b>, with live streaming for voice agents.</p>"
            f"<p><b>Start in three steps</b></p><ol><li><a href=\"{play}\">Try a voice</a> in the playground</li><li><a href=\"{keys}\">Create an API key</a></li>"
            f"<li><a href=\"{docs}\">Call the API</a>. It also works with the OpenAI SDKs.</li></ol>"
            f"<p>You pay only for the audio you make: <b>{escape(price)}</b>. Your free credit is already in your wallet. Roughly {CHARS_PER_MINUTE} characters of text make a minute of speech.</p>"
            "<p>If you get stuck, just reply to this email.</p>")
    return await _send_once(session, ws, "email:tts_welcome", subject, text, emailer.wrap("Welcome aboard", body, ("Try a voice", play)))


async def after_speech(session, ws_id: int) -> bool:
    """Called after speech is made. Once the total passes the limit, send the usage email (once). Never raises."""
    try:
        total = await session.scalar(select(func.coalesce(func.sum(ProductTtsUsageModel.chars), 0)).where(ProductTtsUsageModel.workspace_id == ws_id)) or 0
        if total < nudge_after_chars():
            return False
        ws = await session.get(ProductWorkspaceModel, ws_id)
        who = await _person(session, ws) if ws else None
        if ws is None or who is None:
            return False
        name, _ = who
        minutes = round(total / CHARS_PER_MINUTE)
        pay = _link("/billing")
        subject = f"{name}, you have used {total:,} characters on the {config.PRODUCT_NAME} API"
        text = (f"Hi {name},\n\nYou have used {total:,} characters so far, about {minutes} minutes of speech. Nice work.\n\n"
                f"To keep your voices running without a break, top up your wallet here: {pay}\n\nIf you have questions about pricing or need more voices or languages, just reply to this email.\n")
        body = (f"<p>Hi {escape(name)},</p><p>You have used <b>{total:,} characters</b> so far, about <b>{minutes} minutes</b> of speech. Nice work.</p>"
                "<p>To keep your voices running without a break, top up your wallet.</p><p>If you have questions about pricing or need more voices or languages, just reply to this email.</p>")
        return await _send_once(session, ws, "email:tts_usage", subject, text, emailer.wrap("Your usage so far", body, ("Top up wallet", pay)))
    except Exception:  # noqa: BLE001
        log.exception("tts usage email failed")
        return False
