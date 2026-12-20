"""Swarvo TTS 3 as a product of its own: the price list and promotions the platform owner edits, making speech, and charging for it.

Speech is billed by the length of the audio, from the wallet's money balance (free calling minutes are not used for it).
The price per minute comes from the price steps (by minutes of speech this month), or from a running promotion if that is cheaper.
"""

from __future__ import annotations

import io
import logging
import secrets
import wave
from datetime import UTC, date, datetime, time, timedelta, timezone

import httpx
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, select

from api.db.product_models import ProductPlatformSettingModel, ProductTtsUsageModel, ProductWorkspaceModel
from api.product import models_config, payments, swarvo_access
from api.product import voices as catalogue
from api.product.errors import product_error

log = logging.getLogger(__name__)

KEY = "swarvo_api_pricing"
IST = timezone(timedelta(hours=5, minutes=30))
LANGS = models_config.SWARVO_LANGS


class Step(BaseModel):
    from_minutes: int = Field(ge=0, le=100_000_000)
    rate: float = Field(ge=0, le=100_000)


class Promo(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    rate: float = Field(ge=0, le=100_000)
    active: bool = True
    start: date | None = None  # both dates are inclusive, in Indian time
    end: date | None = None
    after_minutes: float = Field(default=0, ge=0)  # applies once a customer has used this much
    up_to_minutes: float | None = Field(default=None, gt=0)  # and stops once they have used this much

    @model_validator(mode="after")
    def _order(self):
        if self.start and self.end and self.end < self.start:
            raise ValueError("A promotion can't end before it starts.")
        if self.up_to_minutes is not None and self.up_to_minutes <= self.after_minutes:
            raise ValueError("The usage limit must be higher than the usage it starts after.")
        return self


def _default_steps() -> list[Step]:
    return [Step(from_minutes=f, rate=r) for f, r in ((0, 2.0), (1000, 1.6), (5000, 1.3), (15000, 1.0), (50000, 0.8))]


class PriceList(BaseModel):
    steps: list[Step] = Field(default_factory=_default_steps, min_length=1, max_length=20)
    promos: list[Promo] = Field(default_factory=list, max_length=50)

    @field_validator("steps")
    @classmethod
    def _sorted(cls, v):
        v = sorted(v, key=lambda s: s.from_minutes)
        if v[0].from_minutes != 0:
            raise ValueError("The first price step must start at 0 minutes.")
        if len({s.from_minutes for s in v}) != len(v):
            raise ValueError("Two price steps start at the same number of minutes.")
        return v


async def get_prices(session) -> PriceList:
    row = await session.get(ProductPlatformSettingModel, KEY)
    return PriceList.model_validate(row.value) if row is not None and row.value else PriceList()


async def put_prices(session, prices: PriceList) -> PriceList:
    value = prices.model_dump(mode="json")
    row = await session.get(ProductPlatformSettingModel, KEY)
    if row is None:
        session.add(ProductPlatformSettingModel(key=KEY, value=value))
    else:
        row.value = value
    await session.flush()
    return prices


def today() -> date:
    return datetime.now(IST).date()


def running(p: Promo, on: date) -> bool:
    return p.active and (p.start is None or p.start <= on) and (p.end is None or on <= p.end)


def month_start() -> datetime:
    return datetime.combine(today().replace(day=1), time.min, IST).astimezone(UTC)


async def minutes_used(session, workspace_id: int, since: datetime) -> float:
    secs = await session.scalar(select(func.coalesce(func.sum(ProductTtsUsageModel.seconds), 0)).where(
        ProductTtsUsageModel.workspace_id == workspace_id, ProductTtsUsageModel.created_at >= since))
    return float(secs or 0) / 60


async def rate_now(session, workspace_id: int) -> tuple[float, str | None]:
    """(price per minute for this workspace's next request, the promotion giving it or None)."""
    prices = await get_prices(session)
    month = await minutes_used(session, workspace_id, month_start())
    rate = next(s.rate for s in reversed(prices.steps) if month >= s.from_minutes)
    promo = None
    for p in prices.promos:
        if not running(p, today()) or p.rate >= rate:
            continue
        # a dated promotion counts what was used since it began; an open one counts this month
        since = datetime.combine(p.start, time.min, IST).astimezone(UTC) if p.start else month_start()
        used = month if not p.start else await minutes_used(session, workspace_id, since)
        if used < p.after_minutes or (p.up_to_minutes is not None and used >= p.up_to_minutes):
            continue
        rate, promo = p.rate, p.name
    return rate, promo


def voice_names() -> set[str]:
    return {v.tts["voice"] for v in catalogue.catalogue() if v.engine == "swarvo"}


def seconds_of(audio: bytes) -> float:
    try:
        with wave.open(io.BytesIO(audio)) as w:
            rate, frames, width = w.getframerate(), w.getnframes(), w.getsampwidth() * w.getnchannels()
        if frames <= 0 or frames * width > len(audio):  # streamed files leave the length unset
            frames = max(0, len(audio) - 44) // width
        return frames / rate
    except (wave.Error, EOFError, ZeroDivisionError):
        return max(0, len(audio) - 44) / 48_000


async def synthesize(session, text: str, voice: str, lang: str, mode: str, speed: float) -> bytes:
    prof = await models_config.engine_profile(session, "swarvo")
    t = ((prof.config or {}).get("tts") or {}) if prof else {}
    base = (t.get("base_url") or "").rstrip("/")
    if not base or not t.get("api_key"):
        raise product_error(502, "tts_unavailable", "The voice engine isn't available right now. Please try again later.")
    try:
        async with httpx.AsyncClient(timeout=120) as c:
            r = await c.post(f"{base}/v1/speak", headers={"Authorization": f"Bearer {t['api_key']}"},
                             json={"text": text, "voice": voice, "lang": lang, "mode": mode, "speed": speed})
    except httpx.HTTPError:
        raise product_error(502, "tts_unavailable", "The voice engine didn't answer. Please try again.")
    if r.status_code != 200 or not r.content:
        raise product_error(502, "tts_unavailable", "We couldn't make that audio. Please try again.")
    return r.content


async def balance_of(org_id: int) -> float:
    return float((await payments.get_wallet().summary(org_id)).get("balance", 0) or 0)


async def take_money(org_id: int, amount: float, description: str, key: str) -> None:
    from api.services.billing import wallet_service

    owner = await payments.shared_owner(org_id) or org_id  # a sub-account spends its parent's wallet
    await wallet_service.credit_money(owner, -amount, description=description, idempotency_key=key)


async def _check(session, ws: ProductWorkspaceModel, *, text: str, voice: str, lang: str, mode: str, speed: float, free: bool) -> tuple[str, int, int, float, str | None]:
    """The checks before any speech is made: text, choices, product, balance. Returns (text, workspace id, wallet org id, rate, promo)."""
    text = text.strip()
    if not text:
        raise product_error(400, "empty_text", "Type something to say.")
    if voice not in voice_names() or lang not in LANGS or mode not in ("chat", "read"):
        raise product_error(400, "bad_choice", "Pick one of the listed voices, languages and modes.")
    if ws.reseller_workspace_id is not None:
        raise product_error(403, "product_not_enabled", "The Swarvo API isn't available on this account.")
    ws_id, org_id = ws.id, ws.live_org_id
    rate, promo = await rate_now(session, ws_id)
    if not free and rate > 0:
        estimate = len(text) / 10 / speed / 60 * rate
        if await balance_of(org_id) < max(estimate, 0.01):
            raise product_error(402, "low_balance", "Your wallet balance is too low for this. Add money on the Billing page and try again.")
    return text, ws_id, org_id, rate, promo


async def _record(session, ws_id: int, org_id: int, *, seconds: float, rate: float, promo: str | None, free: bool, source: str, key_id: int | None, voice: str, chars: int) -> float:
    cost = 0.0 if free else round(seconds / 60 * rate, 4)
    if cost > 0:
        await take_money(org_id, cost, f"Swarvo TTS 3, {seconds:g}s of speech", f"tts:{ws_id}:{secrets.token_hex(12)}")
    session.add(ProductTtsUsageModel(workspace_id=ws_id, key_id=key_id, source=source, voice=voice, chars=chars, seconds=seconds, cost=cost, promo=promo, created_at=datetime.now(UTC)))
    await session.commit()
    from api.product import tts_mail

    await tts_mail.after_speech(session, ws_id)  # the "you have used a lot" email, once; never raises
    return cost


async def speak(session, ws: ProductWorkspaceModel, *, text: str, voice: str, lang: str, mode: str, speed: float,
                source: str, key_id: int | None = None, free: bool = False) -> tuple[bytes, float, float]:
    """Make the audio, charge for it and record it. Returns (wav, seconds, money taken). Commits."""
    text, ws_id, org_id, rate, promo = await _check(session, ws, text=text, voice=voice, lang=lang, mode=mode, speed=speed, free=free)
    audio = await synthesize(session, text, voice, lang, mode, speed)
    seconds = round(seconds_of(audio), 2)
    cost = await _record(session, ws_id, org_id, seconds=seconds, rate=rate, promo=promo, free=free, source=source, key_id=key_id, voice=voice, chars=len(text))
    return audio, seconds, cost


STREAM_RATE = 24000  # the engine streams 16-bit mono PCM at this rate


async def upstream_pcm(base: str, key: str, *, text: str, voice: str, lang: str, mode: str, speed: float):
    """The engine's live stream: audio pieces (16-bit mono PCM, 24 kHz) as they are made."""
    import json

    import aiohttp

    url = base.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + "/v1/stream"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as http:
        async with http.ws_connect(url, max_msg_size=0) as sock:
            await sock.send_str(json.dumps({"api_key": key, "text": text, "voice": voice, "lang": lang, "format": "pcm16", "mode": mode, "speed": speed}))
            async for m in sock:
                if m.type == aiohttp.WSMsgType.BINARY:
                    yield m.data
                elif m.type == aiohttp.WSMsgType.TEXT:
                    info = json.loads(m.data)
                    if info.get("type") == "error":
                        raise RuntimeError(str(info.get("message") or "engine error"))
                    if info.get("type") == "end":
                        return
                else:
                    return


async def speak_stream(session, ws: ProductWorkspaceModel, *, text: str, voice: str, lang: str, mode: str, speed: float,
                       source: str, key_id: int | None = None, free: bool = False):
    """Start speech that plays while it is being made. Does every check and waits for the first audio (so a failure is still a clean error),
    then returns an async iterator of PCM pieces. What was actually sent is charged and recorded when the stream ends or the listener leaves."""
    text, ws_id, org_id, rate, promo = await _check(session, ws, text=text, voice=voice, lang=lang, mode=mode, speed=speed, free=free)
    prof = await models_config.engine_profile(session, "swarvo")
    t = ((prof.config or {}).get("tts") or {}) if prof else {}
    base, key = (t.get("base_url") or "").rstrip("/"), t.get("api_key")
    if not base or not key:
        raise product_error(502, "tts_unavailable", "The voice engine isn't available right now. Please try again later.")
    pieces = upstream_pcm(base, key, text=text, voice=voice, lang=lang, mode=mode, speed=speed)
    try:
        first = await pieces.__anext__()
    except Exception:  # noqa: BLE001  (nothing sent yet: a normal error response)
        await pieces.aclose()
        raise product_error(502, "tts_unavailable", "We couldn't make that audio. Please try again.")

    async def body():
        sent = 0
        try:
            sent += len(first)
            yield first
            async for piece in pieces:
                sent += len(piece)
                yield piece
        except Exception:  # noqa: BLE001  (the stream just ends; what was sent is still charged)
            log.exception("tts stream ended early")
        finally:
            await pieces.aclose()
            seconds = round(sent / 2 / STREAM_RATE, 2)
            if sent:
                try:
                    from api.product.deps import session_factory

                    async with session_factory()() as s2:
                        await _record(s2, ws_id, org_id, seconds=seconds, rate=rate, promo=promo, free=free, source=source, key_id=key_id, voice=voice, chars=len(text))
                except Exception:  # noqa: BLE001
                    log.exception("could not record a streamed speech")

    return body()


async def usage_report(session, workspace_id: int, days: int = 30) -> dict:
    since = datetime.combine(today() - timedelta(days=days - 1), time.min, IST).astimezone(UTC)
    rows = (await session.scalars(select(ProductTtsUsageModel).where(ProductTtsUsageModel.workspace_id == workspace_id, ProductTtsUsageModel.created_at >= since)
                                  .order_by(ProductTtsUsageModel.id.desc()).limit(5000))).all()
    by_day = {(today() - timedelta(days=i)).isoformat(): {"seconds": 0.0, "cost": 0.0, "requests": 0} for i in reversed(range(days))}
    for r in rows:
        at = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=UTC)
        d = by_day.get(at.astimezone(IST).date().isoformat())
        if d is not None:
            d["seconds"] += r.seconds
            d["cost"] += r.cost
            d["requests"] += 1
    return {
        "days": [{"date": k, "minutes": round(v["seconds"] / 60, 2), "cost": round(v["cost"], 2), "requests": v["requests"]} for k, v in by_day.items()],
        "totals": {"minutes": round(sum(r.seconds for r in rows) / 60, 2), "cost": round(sum(r.cost for r in rows), 2), "requests": len(rows), "characters": sum(r.chars for r in rows)},
        "recent": [{"time": (r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=UTC)).isoformat(), "voice": r.voice, "source": r.source, "characters": r.chars,
                    "seconds": r.seconds, "cost": r.cost, "promo": r.promo} for r in rows[:50]],
    }


async def access(session, ws: ProductWorkspaceModel, email: str | None = None) -> None:
    if not await swarvo_access.allowed(session, ws, email):
        raise product_error(403, "coming_soon", "Swarvo TTS 3 is coming soon. Ask us for early access.")
