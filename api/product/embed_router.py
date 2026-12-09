"""Custom website button: a token that lets your own page start a live call with one agent (headless widget, your page draws the buttons and the face)."""

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from api.constants import BACKEND_API_ENDPOINT, UI_APP_URL
from api.db import db_client
from api.db.product_models import ProductAgentModel
from api.product import audit
from api.product.deps import Ctx, require
from api.product.errors import product_error
from api.product.roles import Perm

router = APIRouter(prefix="/product/embed", tags=["embed"])


class EmbedIn(BaseModel):
    domains: list[str] = Field(default_factory=list, max_length=20)


class EmbedOut(BaseModel):
    enabled: bool
    token: str | None = None
    domains: list[str] = []
    script_url: str | None = None
    snippet: str | None = None
    uses: int = 0
    note: str | None = None


def _host(v: str) -> str:
    """The website name from whatever was pasted: https://www.shop.com/page -> www.shop.com (a port and a *. start are kept)."""
    v = re.sub(r"^[a-z]+://", "", v.strip().lower()).split("/")[0].split("?")[0]
    if not re.fullmatch(r"(\*\.)?[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:\d{2,5})?", v):
        raise product_error(400, "bad_domain", f"“{v}” doesn't look like a website name. Use something like www.yoursite.com.")
    return v


async def _workflow(ctx: Ctx, agent_id: str) -> tuple[ProductAgentModel, int]:
    a = await ctx.session.scalar(select(ProductAgentModel).where(ProductAgentModel.public_id == agent_id, ProductAgentModel.workspace_id == ctx.workspace.id))
    if a is None:
        raise product_error(404, "not_found", "We couldn't find that agent.")
    wid = a.live_workflow_id if ctx.environment == "live" else a.test_workflow_id
    if not wid:
        raise product_error(409, "not_live", "Put this agent live first, then add it to your website.")
    return a, wid


def _out(t, environment: str) -> EmbedOut:
    url = f"{str(UI_APP_URL).rstrip('/')}/embed/dograh-widget.js?token={t.token}&environment={environment}&apiEndpoint={BACKEND_API_ENDPOINT}"
    return EmbedOut(enabled=bool(t.is_active), token=t.token, domains=list(t.allowed_domains or []), script_url=url, uses=t.usage_count or 0,
                    snippet=f'<script src="{url}" async></script>',
                    note=None if t.allowed_domains else "No website is listed, so any website can start calls. Add yours to lock it down.")


@router.get("/{agent_id}", response_model=EmbedOut)
async def get_embed(agent_id: str, ctx: Ctx = Depends(require(Perm.API_KEYS_MANAGE))):
    _, wid = await _workflow(ctx, agent_id)
    tokens = await db_client.get_embed_tokens_by_workflow(wid, ctx.org_id, active_only=True)
    return _out(tokens[0], ctx.environment) if tokens else EmbedOut(enabled=False)


@router.put("/{agent_id}", response_model=EmbedOut)
async def set_embed(agent_id: str, body: EmbedIn, ctx: Ctx = Depends(require(Perm.API_KEYS_MANAGE))):
    """Create the website token for this agent (or change the websites allowed to use it). Calls from your page are billed to your wallet like any call."""
    a, wid = await _workflow(ctx, agent_id)
    domains = sorted({_host(d) for d in body.domains if d.strip()})
    settings = {"embedMode": "headless"}
    existing = await db_client.get_embed_tokens_by_workflow(wid, ctx.org_id, active_only=False)
    if existing:
        t = await db_client.update_embed_token(existing[0].id, ctx.org_id, allowed_domains=domains, settings=settings, usage_limit=existing[0].usage_limit, expires_at=None, is_active=True)
    else:
        t = await db_client.create_embed_token(workflow_id=wid, organization_id=ctx.org_id, created_by=ctx.user.id, allowed_domains=domains, settings=settings, usage_limit=None, expires_at=None)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "embed.updated", a.public_id, {"domains": domains})
    await ctx.session.commit()
    return _out(t, ctx.environment)


@router.delete("/{agent_id}", status_code=204)
async def turn_off_embed(agent_id: str, ctx: Ctx = Depends(require(Perm.API_KEYS_MANAGE))):
    a, wid = await _workflow(ctx, agent_id)
    for t in await db_client.get_embed_tokens_by_workflow(wid, ctx.org_id, active_only=True):
        await db_client.deactivate_embed_token(t.id, ctx.org_id)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "embed.off", a.public_id, {})
    await ctx.session.commit()
