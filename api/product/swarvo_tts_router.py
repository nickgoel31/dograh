"""The Swarvo API product inside the app: text to speech, its API keys, usage and prices."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from api.db.product_models import ProductApiKeyModel, ProductUserProfileModel
from api.product import audit, swarvo_access, swarvo_api
from api.product import developers as dev
from api.product import voices as catalogue
from api.product.deps import Ctx, get_ctx, product_enabled, require
from api.product.errors import product_error
from api.product.ids import new_public_id
from api.product.roles import Perm
from api.utils import rate_limit

router = APIRouter(prefix="/product/swarvo-api", tags=["swarvo-api"], dependencies=[Depends(product_enabled("api"))])
MAX_TEXT = 1000


class SpeakBody(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    voice: str = Field(min_length=1, max_length=40)
    lang: str = "hi"
    mode: str = "chat"  # chat: natural pauses and fillers; read: plain reading
    speed: float = Field(default=1.0, ge=0.7, le=1.5)


@router.get("/tts/voices")
async def tts_voices(ctx: Ctx = Depends(get_ctx)):
    ok = await swarvo_access.allowed(ctx.session, ctx.workspace, ctx.user.email)
    voices = [{"id": v.id, "name": v.tts["voice"], "gender": v.gender, "description": v.tts.get("description") or v.style, "recommended": v.recommended} for v in catalogue.catalogue() if v.engine == "swarvo"]
    voices.sort(key=lambda v: not v["recommended"])  # recommended first; the rest keep their order
    rate, promo = await swarvo_api.rate_now(ctx.session, ctx.workspace.id)
    return {"available": ok, "voices": voices, "languages": [{"code": c, "name": n} for c, n in swarvo_api.LANGS.items()], "max_chars": MAX_TEXT, "rate": rate, "promo": promo}


@router.post("/tts")
async def speak(body: SpeakBody, ctx: Ctx = Depends(require(Perm.API_KEYS_MANAGE))):
    from api.product.admin_router import admin_emails

    await swarvo_api.access(ctx.session, ctx.workspace, ctx.user.email)
    await rate_limit.enforce(f"ptts:{ctx.user.id}", 30, 600, "You're going quickly. Give it a minute and try again.")
    owner = (ctx.user.email or "").strip().lower() in admin_emails()
    audio, seconds, cost = await swarvo_api.speak(ctx.session, ctx.workspace, **body.model_dump(), source="app", free=owner)
    return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store", "X-Audio-Seconds": f"{seconds:g}", "X-Cost": f"{cost:g}"})


@router.post("/tts/stream")
async def speak_stream(body: SpeakBody, ctx: Ctx = Depends(require(Perm.API_KEYS_MANAGE))):
    from fastapi.responses import StreamingResponse

    from api.product.admin_router import admin_emails

    await swarvo_api.access(ctx.session, ctx.workspace, ctx.user.email)
    await rate_limit.enforce(f"ptts:{ctx.user.id}", 30, 600, "You're going quickly. Give it a minute and try again.")
    owner = (ctx.user.email or "").strip().lower() in admin_emails()
    pieces = await swarvo_api.speak_stream(ctx.session, ctx.workspace, **body.model_dump(), source="app", free=owner)
    return StreamingResponse(pieces, media_type="audio/L16; rate=24000; channels=1", headers={"Cache-Control": "no-store", "X-Sample-Rate": "24000", "X-Accel-Buffering": "no"})


@router.get("/pricing")
async def pricing(ctx: Ctx = Depends(get_ctx)):
    prices = await swarvo_api.get_prices(ctx.session)
    rate, promo = await swarvo_api.rate_now(ctx.session, ctx.workspace.id)
    on = swarvo_api.today()
    return {
        "currency": "INR",
        "steps": [s.model_dump() for s in prices.steps],
        "promos": [p.model_dump(mode="json", exclude={"active"}) for p in prices.promos if p.active and (p.end is None or p.end >= on)],
        "your_rate": rate, "your_promo": promo,
        "your_minutes": round(await swarvo_api.minutes_used(ctx.session, ctx.workspace.id, swarvo_api.month_start()), 2),
    }


@router.get("/usage")
async def usage(ctx: Ctx = Depends(get_ctx)):
    return await swarvo_api.usage_report(ctx.session, ctx.workspace.id)


class KeyBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)


def _key(k: ProductApiKeyModel, raw: str | None = None) -> dict:
    return {"id": k.public_id, "name": k.name, "hint": k.hint, "created": k.created_at.isoformat() if k.created_at else "",
            "last_used": k.last_used_at.isoformat() if k.last_used_at else None, "key": raw}


@router.get("/keys")
async def list_keys(ctx: Ctx = Depends(require(Perm.API_KEYS_MANAGE))):
    rows = (await ctx.session.scalars(select(ProductApiKeyModel).where(
        ProductApiKeyModel.workspace_id == ctx.workspace.id, ProductApiKeyModel.environment == "tts", ProductApiKeyModel.revoked_at.is_(None)).order_by(ProductApiKeyModel.id.desc()))).all()
    return [_key(k) for k in rows]


@router.post("/keys", status_code=201)
async def create_key(body: KeyBody, ctx: Ctx = Depends(require(Perm.API_KEYS_MANAGE))):
    await swarvo_api.access(ctx.session, ctx.workspace, ctx.user.email)
    raw, digest, hint = dev.make_key("tts")
    k = ProductApiKeyModel(workspace_id=ctx.workspace.id, public_id=new_public_id("key"), name=body.name.strip(), environment="tts",
                           hint=hint, key_hash=digest, created_by=ctx.user.id, created_at=datetime.now(UTC))
    ctx.session.add(k)
    await ctx.session.flush()
    out = _key(k, raw)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "api_key.created", out["id"], {"environment": "tts"})
    await ctx.session.commit()
    return out


@router.delete("/keys/{key_id}", status_code=204)
async def revoke_key(key_id: str, ctx: Ctx = Depends(require(Perm.API_KEYS_MANAGE))):
    k = await ctx.session.scalar(select(ProductApiKeyModel).where(ProductApiKeyModel.public_id == key_id, ProductApiKeyModel.workspace_id == ctx.workspace.id,
                                                                  ProductApiKeyModel.environment == "tts", ProductApiKeyModel.revoked_at.is_(None)))
    if k is None:
        raise product_error(404, "key_not_found", "We couldn't find that key.")
    k.revoked_at = datetime.now(UTC)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "api_key.revoked", key_id, {"environment": "tts"})
    await ctx.session.commit()


@router.post("/welcome")
async def welcome_email(ctx: Ctx = Depends(get_ctx)):
    """Sent when someone picks the Swarvo API in onboarding: the welcome email, once."""
    from api.product import tts_mail

    try:
        sent = await tts_mail.welcome(ctx.session, ctx.workspace)
    except Exception:  # noqa: BLE001 - never block onboarding on an email
        sent = False
    return {"sent": sent}


class HomeBody(BaseModel):
    home: bool


@router.put("/home")
async def set_home(body: HomeBody, ctx: Ctx = Depends(get_ctx)):
    """Make the Swarvo API this person's main product: the app opens on it wherever they sign in."""
    p = await ctx.session.get(ProductUserProfileModel, ctx.user.id)
    if p is None:
        p = ProductUserProfileModel(user_id=ctx.user.id)
        ctx.session.add(p)
    p.home_product = "api" if body.home else None
    await ctx.session.commit()
    return {"home_product": "api" if body.home else None}
