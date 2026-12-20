"""The public API (`/api/v1/public/*`) for customers' own software. Authenticated with a secret key, never a login.

``sk_test_`` keys read the Test side, ``sk_live_`` keys the Live side. Every request is rate-limited and logged.
"""

import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.exceptions import HTTPException
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.models import WorkflowRunModel
from api.db.product_models import ProductAgentModel, ProductApiKeyModel, ProductApiLogModel, ProductWorkspaceModel
from api.product import conversations_router as cr
from api.product import developers as dev
from api.product import swarvo_api
from api.product.deps import Ctx, get_session
from api.product.errors import product_error
from api.product.ids import decode_call_id
from api.product.llm_gateway import LLMGateway, get_llm
from api.utils import rate_limit

RATE_PER_MINUTE = 120


class LoggedRoute(APIRoute):
    """Writes one request-log row per authenticated request, whatever the outcome."""

    def get_route_handler(self):
        inner = super().get_route_handler()

        async def handler(request: Request):
            t0, status = time.monotonic(), 500
            try:
                resp = await inner(request)
                status = resp.status_code
                return resp
            except HTTPException as e:
                status = e.status_code
                raise
            finally:
                key, session = getattr(request.state, "api_key", None), getattr(request.state, "api_session", None)
                if key is not None and session is not None:
                    try:
                        session.add(ProductApiLogModel(workspace_id=key.workspace_id, key_id=key.id, method=request.method, path=request.url.path[:200], status=status,
                                                       ms=int((time.monotonic() - t0) * 1000), created_at=datetime.now(UTC)))
                        await session.commit()
                    except Exception:  # noqa: BLE001 - logging must never break a request
                        await session.rollback()

        return handler


router = APIRouter(prefix="/public", tags=["public"], route_class=LoggedRoute)


async def key_ctx(request: Request, authorization: str | None = Header(default=None), session: AsyncSession = Depends(get_session)) -> Ctx:
    raw = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else None
    key = await dev.authenticate(session, raw)
    if key is None:
        raise product_error(401, "bad_api_key", "That API key isn't valid. Create one under Developers.")
    request.state.api_key, request.state.api_session = key, session
    await rate_limit.enforce(f"papi:{key.id}", RATE_PER_MINUTE, 60, "Too many requests. Slow down and try again in a minute.")
    key.last_used_at = datetime.now(UTC)
    ws = await session.get(ProductWorkspaceModel, key.workspace_id)
    return Ctx(session, None, ws, "viewer", key.environment)  # a key only ever reads


class AgentOut(BaseModel):
    id: str
    name: str
    status: str


class WhoOut(BaseModel):
    workspace: str
    environment: str


@router.get("/me", response_model=WhoOut)
async def whoami(ctx: Ctx = Depends(key_ctx)):
    return WhoOut(workspace=ctx.workspace.public_id, environment=ctx.environment)


@router.get("/agents", response_model=list[AgentOut])
async def agents(ctx: Ctx = Depends(key_ctx)):
    rows = (await ctx.session.scalars(select(ProductAgentModel).where(ProductAgentModel.workspace_id == ctx.workspace.id).order_by(ProductAgentModel.id))).all()
    return [AgentOut(id=a.public_id, name=a.name, status=a.status) for a in rows if (a.test_workflow_id if ctx.environment == "test" else a.live_workflow_id)]


@router.get("/calls", response_model=cr.CallPage)
async def calls(page: int = 1, limit: int = 25, agent: str | None = None, ctx: Ctx = Depends(key_ctx)):
    page, limit = max(1, page), max(1, min(limit, 100))
    ags = await cr._agents(ctx)
    await cr._load_rate(ctx)
    stmt = cr._scope(ctx)
    if agent:
        wid = next((w for w, a in ags.items() if a.public_id == agent), None)
        if wid is None:
            return cr.CallPage(calls=[], total=0, page=page, limit=limit)
        stmt = stmt.where(WorkflowRunModel.workflow_id == wid)
    total = await ctx.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = (await ctx.session.scalars(stmt.order_by(WorkflowRunModel.created_at.desc(), WorkflowRunModel.id.desc()).offset((page - 1) * limit).limit(limit))).all()
    return cr.CallPage(calls=await cr.present(ctx, [cr._out(ctx, r, ags) for r in rows]), total=total, page=page, limit=limit)


@router.get("/calls/{call_id}", response_model=cr.CallDetail)
async def call(call_id: str, ctx: Ctx = Depends(key_ctx), sign: cr.AudioSigner = Depends(cr.get_audio_signer), llm: LLMGateway = Depends(get_llm)):
    if decode_call_id(call_id) is None:
        raise product_error(404, "call_not_found", "We couldn't find that call.")
    return await cr.get_call(call_id, ctx, sign, llm)


# ---- Swarvo TTS 3: its own keys (sk_tts_), which can spend from the wallet and can't read agents or calls ----

class TtsBody(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    voice: str = Field(min_length=1, max_length=40)
    lang: str = "hi"
    mode: str = "chat"
    speed: float = Field(default=1.0, ge=0.7, le=1.5)


async def tts_key_ctx(request: Request, authorization: str | None = Header(default=None), session: AsyncSession = Depends(get_session)) -> Ctx:
    raw = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else None
    key = None
    if raw and raw.startswith("sk_tts_"):
        key = await session.scalar(select(ProductApiKeyModel).where(ProductApiKeyModel.key_hash == dev.hash_key(raw), ProductApiKeyModel.environment == "tts", ProductApiKeyModel.revoked_at.is_(None)))
    if key is None:
        raise product_error(401, "bad_api_key", "That API key isn't valid. Create one under Swarvo API, API keys.")
    request.state.api_key, request.state.api_session = key, session
    await rate_limit.enforce(f"papi:{key.id}", RATE_PER_MINUTE, 60, "Too many requests. Slow down and try again in a minute.")
    key.last_used_at = datetime.now(UTC)
    ws = await session.get(ProductWorkspaceModel, key.workspace_id)
    from api.product.subaccounts import products_of

    if "api" not in products_of(ws):
        raise product_error(403, "product_not_enabled", "The Swarvo API isn't switched on for this account.")
    await swarvo_api.access(session, ws)
    return Ctx(session, None, ws, "viewer", "live")


@router.post("/tts")
async def tts(body: TtsBody, request: Request, ctx: Ctx = Depends(tts_key_ctx)):
    audio, seconds, cost = await swarvo_api.speak(ctx.session, ctx.workspace, **body.model_dump(), source="api", key_id=request.state.api_key.id)
    return Response(audio, media_type="audio/wav", headers={"X-Audio-Seconds": f"{seconds:g}", "X-Cost": f"{cost:g}"})


@router.post("/tts/stream")
async def tts_stream(body: TtsBody, request: Request, ctx: Ctx = Depends(tts_key_ctx)):
    """Speech that starts playing at once: raw 16-bit mono PCM at 24000 Hz, sent as it is made."""
    from fastapi.responses import StreamingResponse

    pieces = await swarvo_api.speak_stream(ctx.session, ctx.workspace, **body.model_dump(), source="api", key_id=request.state.api_key.id)
    return StreamingResponse(pieces, media_type="audio/L16; rate=24000; channels=1",
                             headers={"X-Sample-Rate": "24000", "X-Channels": "1", "X-Sample-Format": "s16le", "Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class OpenAISpeech(BaseModel):
    """The OpenAI text-to-speech request, so the OpenAI SDKs work with base_url set to .../public. `language` and `mode` are our extras."""
    model: str = "swarvo-tts-3"
    input: str = Field(min_length=1, max_length=1000)
    voice: str = Field(min_length=1, max_length=40)
    response_format: str = "wav"
    speed: float = 1.0
    language: str = "hi"
    mode: str = "chat"


@router.post("/audio/speech")
async def openai_speech(body: OpenAISpeech, request: Request, ctx: Ctx = Depends(tts_key_ctx)):
    """OpenAI-compatible speech. `wav` returns the finished file; `pcm` streams raw 16-bit mono 24 kHz audio while it is made."""
    names = {n.lower(): n for n in swarvo_api.voice_names()}
    voice = names.get(body.voice.strip().lower(), body.voice)
    fields = dict(text=body.input, voice=voice, lang=body.language, mode=body.mode, speed=min(1.5, max(0.7, body.speed)), source="api", key_id=request.state.api_key.id)
    fmt = body.response_format.lower()
    if fmt == "wav":
        audio, seconds, cost = await swarvo_api.speak(ctx.session, ctx.workspace, **fields)
        return Response(audio, media_type="audio/wav", headers={"X-Audio-Seconds": f"{seconds:g}", "X-Cost": f"{cost:g}"})
    if fmt == "pcm":
        from fastapi.responses import StreamingResponse

        pieces = await swarvo_api.speak_stream(ctx.session, ctx.workspace, **fields)
        return StreamingResponse(pieces, media_type="audio/pcm", headers={"X-Sample-Rate": "24000", "Cache-Control": "no-store", "X-Accel-Buffering": "no"})
    raise product_error(400, "unsupported_format", "Use response_format \"wav\" (a finished file) or \"pcm\" (live audio). mp3, opus, aac and flac are not offered.")


@router.get("/tts/voices")
async def tts_voices(ctx: Ctx = Depends(tts_key_ctx)):
    return {"voices": sorted(swarvo_api.voice_names()), "languages": [{"code": c, "name": n} for c, n in swarvo_api.LANGS.items()]}
