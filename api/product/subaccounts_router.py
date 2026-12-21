"""Sub-accounts over HTTP: create them, share the parent's wallet, set monthly limits, pause them, and see their usage in one place."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from api.db.models import OrganizationModel
from api.db.product_models import ProductAgentModel, ProductMembershipModel, ProductWorkspaceModel
from api.product import audit, config
from api.product import subaccounts as sa
from api.product.deps import Ctx, get_ctx, require
from api.product.errors import product_error
from api.product.gateway import PlatformGateway, get_gateway
from api.product.roles import Perm

router = APIRouter(prefix="/product/subaccounts", tags=["subaccounts"])


class SubOut(BaseModel):
    id: str
    name: str
    billing: str  # shared | own
    suspended: bool
    month_minutes: float
    month_value: float
    cap_value: float | None
    cap_minutes: float | None
    max_concurrent: int | None
    members: int
    agents: int
    created: str | None
    products: list[str] = []
    minutes_left: float | None = None  # the monthly minutes limit minus what it has used (None: no limit set)
    contact_email: str | None = None
    contact_phone: str | None = None


class CreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    billing: str = "shared"
    cap_value: float | None = Field(default=None, gt=0, le=10_000_000)
    cap_minutes: float | None = Field(default=None, gt=0, le=10_000_000)
    max_concurrent: int | None = Field(default=None, ge=1, le=1000)
    products: list[str] | None = None  # voice, chat, ivr, api; empty means all
    contact_email: str | None = Field(default=None, max_length=254)
    contact_phone: str | None = Field(default=None, max_length=24)


class ChangeIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    billing: str | None = None
    cap_value: float | None = Field(default=None, gt=0, le=10_000_000)
    cap_minutes: float | None = Field(default=None, gt=0, le=10_000_000)
    max_concurrent: int | None = Field(default=None, ge=1, le=1000)
    clear_cap_value: bool = False
    clear_cap_minutes: bool = False
    clear_max_concurrent: bool = False
    products: list[str] | None = None
    contact_email: str | None = Field(default=None, max_length=254)
    contact_phone: str | None = Field(default=None, max_length=24)


def _parent_only(ctx: Ctx) -> None:
    if ctx.workspace.parent_workspace_id is not None:
        raise product_error(400, "not_a_parent", "Sub-accounts can only be managed from the main account.")


async def _out(ctx: Ctx, w: ProductWorkspaceModel) -> SubOut:
    org = await ctx.session.get(OrganizationModel, w.live_org_id)
    minutes, value = await sa.month_numbers(ctx.session, w)
    members = await ctx.session.scalar(select(func.count(ProductMembershipModel.id)).where(ProductMembershipModel.workspace_id == w.id)) or 0
    agents = await ctx.session.scalar(select(func.count(ProductAgentModel.id)).where(ProductAgentModel.workspace_id == w.id)) or 0
    return SubOut(id=w.public_id, name=w.name, billing=w.billing_mode or "own", suspended=bool(w.suspended), month_minutes=minutes, month_value=value,
                  cap_value=org.wallet_cap_value, cap_minutes=org.wallet_cap_minutes, max_concurrent=org.concurrency_limit, members=int(members), agents=int(agents),
                  created=w.created_at.isoformat() if w.created_at else None, products=sa.products_of(w),
                  minutes_left=max(0.0, round(org.wallet_cap_minutes - minutes, 2)) if org.wallet_cap_minutes else None, contact_email=w.contact_email, contact_phone=w.contact_phone)


async def _child(ctx: Ctx, public_id: str) -> ProductWorkspaceModel:
    w = await sa.child_of(ctx.session, ctx.workspace, public_id)
    if w is None:
        raise product_error(404, "sub_account_not_found", "We couldn't find that sub-account.")
    return w


@router.get("/me/usage")
async def my_usage(ctx: Ctx = Depends(get_ctx)):
    """This account's calls and minutes for the month, and, for a sub-account, how many minutes the main account's limit leaves. Any member may look."""
    from datetime import UTC, datetime

    from api.product import billing as bl

    now = datetime.now(UTC)
    org = await ctx.session.get(OrganizationModel, ctx.workspace.live_org_id)
    start, end = bl.month_bounds(bl.current_period())
    entries = await bl.usage_entries(ctx.session, ctx.workspace.live_org_id, start, end)
    days: dict[str, dict] = {}
    for e in entries:
        d = days.setdefault(e["at"].date().isoformat(), {"date": e["at"].date().isoformat(), "calls": 0, "minutes": 0.0})
        d["calls"] += 1
        d["minutes"] = round(d["minutes"] + e["minutes"], 2)
    used = round(sum(e["minutes"] for e in entries), 2)
    cap = org.wallet_cap_minutes if ctx.workspace.parent_workspace_id else None  # a limit only exists for sub-accounts: the main account sets it
    return {"sub_account": ctx.workspace.parent_workspace_id is not None, "period": bl.current_period(), "used_minutes": used, "calls": len(entries),
            "cap_minutes": cap, "left_minutes": max(0.0, round(cap - used, 2)) if cap else None,
            "resets": (datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=UTC)).date().isoformat(),
            "days": sorted(days.values(), key=lambda x: x["date"], reverse=True)}


@router.get("/agents")
async def sub_agents(ctx: Ctx = Depends(require(Perm.WORKSPACE_CREATE_CHILD))):
    """Every sub-account's agents, for the main account's Agents page. Opening one edits it in that sub-account."""
    from api.product import agents as svc
    from api.product.agents_router import _out

    out = []
    for w in await sa.children(ctx.session, ctx.workspace):
        for a in await svc.list_agents(ctx.session, w):
            out.append({**_out(a).model_dump(), "sub_id": w.public_id, "sub_name": w.name})
    return out


@router.get("", response_model=list[SubOut])
async def list_subs(ctx: Ctx = Depends(require(Perm.TEAM_MANAGE))):
    return [await _out(ctx, w) for w in await sa.children(ctx.session, ctx.workspace)]


@router.post("", response_model=SubOut, status_code=201)
async def create(body: CreateIn, ctx: Ctx = Depends(require(Perm.WORKSPACE_CREATE_CHILD))):
    _parent_only(ctx)
    if body.billing not in sa.MODES:
        raise product_error(400, "bad_billing", "Choose the shared wallet or the sub-account's own wallet.")
    if len(await sa.children(ctx.session, ctx.workspace)) >= sa.max_sub_accounts():
        raise product_error(400, "too_many", f"You can have up to {sa.max_sub_accounts()} sub-accounts.")
    await sa.check_concurrency(ctx.session, ctx.workspace, body.max_concurrent)
    ws = await sa.create(ctx.session, ctx.workspace, ctx.user, body.name.strip(), mode=body.billing, cap_value=body.cap_value, cap_minutes=body.cap_minutes, max_concurrent=body.max_concurrent, products=body.products)
    ws.contact_email = (body.contact_email or "").strip() or None
    ws.contact_phone = (body.contact_phone or "").strip() or None
    await ctx.session.commit()
    return await _out(ctx, ws)


@router.get("/usage")
async def usage(period: str | None = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), ctx: Ctx = Depends(require(Perm.TEAM_MANAGE))):
    return {**await sa.rollup(ctx.session, ctx.workspace, period), "currency": config.CURRENCY}


@router.get("/usage.csv")
async def usage_csv(period: str | None = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), ctx: Ctx = Depends(require(Perm.TEAM_MANAGE))):
    data = await sa.rollup(ctx.session, ctx.workspace, period)
    return Response(content=sa.to_csv(data), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="sub-accounts-{data["period"]}.csv"'})


@router.patch("/{sub_id}", response_model=SubOut)
async def change(sub_id: str, body: ChangeIn, ctx: Ctx = Depends(require(Perm.WORKSPACE_CREATE_CHILD))):
    w = await _child(ctx, sub_id)
    org = await ctx.session.get(OrganizationModel, w.live_org_id)
    if body.billing is not None and body.billing not in sa.MODES:
        raise product_error(400, "bad_billing", "Choose the shared wallet or the sub-account's own wallet.")
    await sa.check_concurrency(ctx.session, ctx.workspace, body.max_concurrent)
    if body.name is not None:
        w.name = body.name.strip()
    if body.products is not None:
        w.products = sa.clean_products(body.products)
    if body.contact_email is not None:
        w.contact_email = body.contact_email.strip() or None
    if body.contact_phone is not None:
        w.contact_phone = body.contact_phone.strip() or None
    sa.apply(
        org, ctx.workspace, w, mode=body.billing if body.billing != w.billing_mode else None,
        cap_value=None if body.clear_cap_value else (body.cap_value if body.cap_value is not None else ...),
        cap_minutes=None if body.clear_cap_minutes else (body.cap_minutes if body.cap_minutes is not None else ...),
        max_concurrent=None if body.clear_max_concurrent else (body.max_concurrent if body.max_concurrent is not None else ...),
    )
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "sub_account.changed", w.public_id, body.model_dump(exclude_none=True, exclude_defaults=True))
    await ctx.session.commit()
    return await _out(ctx, w)


class MinutesIn(BaseModel):
    minutes: float = Field(ge=-10_000_000, le=10_000_000)  # + gives it more minutes this month, - takes some back
    note: str | None = Field(default=None, max_length=200)


@router.post("/{sub_id}/minutes", response_model=SubOut)
async def adjust_minutes(sub_id: str, body: MinutesIn, ctx: Ctx = Depends(require(Perm.WORKSPACE_CREATE_CHILD))):
    """Give a sub-account more minutes this month, or take some back. It moves the sub-account's monthly minutes limit up or down.
    You can't take back more than it has left, and with no limit set yet, the limit starts from what it has used so far plus what you give."""
    w = await _child(ctx, sub_id)
    if body.minutes == 0:
        raise product_error(400, "no_change", "Enter how many minutes to add (or a minus number to take back).")
    org = await ctx.session.get(OrganizationModel, w.live_org_id)
    used, _ = await sa.month_numbers(ctx.session, w)
    base = org.wallet_cap_minutes if org.wallet_cap_minutes else used
    left = max(0.0, base - used)
    if body.minutes < 0 and -body.minutes > left + 1e-9:
        raise product_error(400, "too_many_minutes", f"It only has {left:g} minutes left, so you can take back at most that many.")
    new_limit = round(base + body.minutes, 2)
    if new_limit <= 0:
        raise product_error(400, "limit_zero", "That would leave no minutes limit at all. Pause the sub-account instead, or set the limit in its settings.")
    org.wallet_cap_minutes = new_limit
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "sub_account.minutes", w.public_id, {"change": body.minutes, "limit": new_limit, "note": body.note})
    await ctx.session.commit()
    return await _out(ctx, w)


@router.post("/{sub_id}/pause", response_model=SubOut)
async def pause(sub_id: str, ctx: Ctx = Depends(require(Perm.WORKSPACE_CREATE_CHILD))):
    w = await _child(ctx, sub_id)
    await sa.set_paused(ctx.session, w, True)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "sub_account.paused", w.public_id)
    await ctx.session.commit()
    return await _out(ctx, w)


@router.post("/{sub_id}/resume", response_model=SubOut)
async def resume(sub_id: str, ctx: Ctx = Depends(require(Perm.WORKSPACE_CREATE_CHILD))):
    w = await _child(ctx, sub_id)
    await sa.set_paused(ctx.session, w, False)
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "sub_account.resumed", w.public_id)
    await ctx.session.commit()
    return await _out(ctx, w)


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=128)
    name: str | None = Field(default=None, max_length=80)
    role: str = "admin"


class PasswordIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)


@router.get("/{sub_id}/logins")
async def list_logins(sub_id: str, ctx: Ctx = Depends(require(Perm.WORKSPACE_CREATE_CHILD))):
    """Who signs in straight to this sub-account with their own email and password."""
    return await sa.logins(ctx.session, await _child(ctx, sub_id))


@router.post("/{sub_id}/logins", status_code=201)
async def add_login(sub_id: str, body: LoginIn, ctx: Ctx = Depends(require(Perm.WORKSPACE_CREATE_CHILD))):
    """A sign-in of the sub-account's own: this email and password open the sub-account only, never the main account."""
    w = await _child(ctx, sub_id)
    out = await sa.add_login(ctx.session, w, body.email, body.password, body.name, body.role, ctx.user.id)
    await ctx.session.commit()
    return out


@router.put("/{sub_id}/logins/password")
async def set_login_password(sub_id: str, body: PasswordIn, ctx: Ctx = Depends(require(Perm.WORKSPACE_CREATE_CHILD))):
    w = await _child(ctx, sub_id)
    await sa.set_login_password(ctx.session, w, body.email, body.password, ctx.user.id)
    await ctx.session.commit()
    return {"ok": True}


@router.delete("/{sub_id}/logins")
async def remove_login(sub_id: str, email: str = Query(..., max_length=254), ctx: Ctx = Depends(require(Perm.WORKSPACE_CREATE_CHILD))):
    w = await _child(ctx, sub_id)
    await sa.remove_login(ctx.session, w, email, ctx.user.id)
    await ctx.session.commit()
    return {"ok": True}


# ---- agents across sub-accounts: the main account sees them all, and can give a sub-account a copy of its own agent ----
class GiveIn(BaseModel):
    agent_id: str = Field(min_length=1, max_length=40)
    name: str | None = Field(default=None, max_length=120)


@router.post("/{sub_id}/agents", status_code=201)
async def give_agent(sub_id: str, body: GiveIn, ctx: Ctx = Depends(require(Perm.WORKSPACE_CREATE_CHILD)), gw: PlatformGateway = Depends(get_gateway)):
    """Copy one of the main account's agents into a sub-account, as a draft it owns: settings, personality, voice and call flow.
    Keys, tools and knowledge documents stay with the main account (the sub-account connects its own)."""
    from dataclasses import replace

    from api.product import agent_io
    from api.product import agents as svc
    from api.product.agents_router import _out
    sub = await _child(ctx, sub_id)
    src = await svc.get_agent(ctx.session, ctx.workspace, body.agent_id)
    doc = agent_io.export_document(src, await svc.get_flow(gw, ctx.workspace, src))
    agent, notes = await agent_io.import_agent(replace(ctx, workspace=sub), gw, doc, (body.name or src.name).strip()[:120])
    await audit.record(ctx.session, sub.id, ctx.user.id, "agent.given", agent.public_id)
    await ctx.session.commit()
    return {"agent": _out(agent).model_dump(), "sub_id": sub.public_id, "sub_name": sub.name, "notes": notes}
