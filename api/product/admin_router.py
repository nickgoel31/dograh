"""Owner admin dashboard: every customer, their balance and agents, and a few safe controls.

Only a platform superuser whose email is in PRODUCT_ADMIN_EMAILS (default admin@twjlabs.com) can use it. Both are required, so
nobody gets in just by signing up with that address (public sign-up refuses it too). Create the account with scripts/create_admin.py.
"""

import os
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from api.db.models import OrganizationModel, TelephonyPhoneNumberModel, UserModel, WorkflowModel, WorkflowRunModel
from api.constants import DEFAULT_ORG_CONCURRENCY_LIMIT
from api.product import audit, config, emailer, phone_verify, rates, swarvo_access
from api.product import ivr as ivr_mod
from api.product import subaccounts as sa
from api.product.roles import Role
from api.product import billing as bl
from api.product.deps import get_user_only
from api.product.errors import product_error
from api.product.payments import WalletGateway, get_wallet
from api.db.product_models import (
    ProductAgentModel, ProductBillingSettingsModel, ProductMembershipModel, ProductWorkspaceModel,
)

router = APIRouter(prefix="/product/admin", tags=["admin"])


def admin_emails() -> set[str]:
    raw = os.getenv("PRODUCT_ADMIN_EMAILS")
    raw = "admin@twjlabs.com" if raw is None else raw
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def is_admin(user: UserModel) -> bool:
    return bool(user.is_superuser) and (user.email or "").strip().lower() in admin_emails()


async def require_admin(base=Depends(get_user_only)):
    session, user = base
    if not is_admin(user):
        raise product_error(403, "not_admin", "This area is only for the platform owner.")
    return session, user


async def _calls(session, org_ids: list[int], since: datetime | None = None) -> dict[int, int]:
    """Call counts per organization."""
    if not org_ids:
        return {}
    q = select(WorkflowModel.organization_id, func.count(WorkflowRunModel.id)).join(WorkflowRunModel, WorkflowRunModel.workflow_id == WorkflowModel.id).where(WorkflowModel.organization_id.in_(org_ids))
    if since is not None:
        q = q.where(WorkflowRunModel.created_at >= since)
    return dict((await session.execute(q.group_by(WorkflowModel.organization_id))).all())


async def _owner_emails(session, ids: list[int]) -> dict[int, str | None]:
    if not ids:
        return {}
    return dict((await session.execute(select(UserModel.id, UserModel.email).where(UserModel.id.in_(ids)))).all())


@router.get("/overview")
async def overview(base=Depends(require_admin)):
    session, _ = base
    day, week = datetime.now(UTC) - timedelta(days=1), datetime.now(UTC) - timedelta(days=7)
    count = lambda q: session.scalar(q)
    live_orgs = list(await session.scalars(select(ProductWorkspaceModel.live_org_id)))
    return {
        "users": await count(select(func.count()).select_from(UserModel)),
        "workspaces": await count(select(func.count()).select_from(ProductWorkspaceModel)),
        "new_workspaces_7d": await count(select(func.count()).select_from(ProductWorkspaceModel).where(ProductWorkspaceModel.created_at >= week)),
        "agents": await count(select(func.count()).select_from(ProductAgentModel)),
        "live_agents": await count(select(func.count()).select_from(ProductAgentModel).where(ProductAgentModel.status == "live")),
        "calls_24h": sum((await _calls(session, live_orgs, day)).values()),
        "calls_7d": sum((await _calls(session, live_orgs, week)).values()),
        "bonus_given": await bl.bonus_given(session),
        "bonus_limit": bl.signup_bonus_limit(),
        "phone_verified": await count(select(func.count()).select_from(ProductBillingSettingsModel).where(ProductBillingSettingsModel.phone_verified_at.is_not(None))),
        "currency": config.CURRENCY,
    }


@router.get("/workspaces")
async def workspaces(q: str | None = Query(default=None, max_length=80), limit: int = Query(default=25, ge=1, le=100), offset: int = Query(default=0, ge=0),
                     base=Depends(require_admin), wallet: WalletGateway = Depends(get_wallet)):
    session, _ = base
    query = select(ProductWorkspaceModel)
    if q:
        like = f"%{q.strip().lower()}%"
        owners = select(UserModel.id).where(func.lower(UserModel.email).like(like))
        conds = [func.lower(ProductWorkspaceModel.name).like(like), ProductWorkspaceModel.owner_user_id.in_(owners), ProductWorkspaceModel.public_id == q.strip()]
        digits = "".join(ch for ch in q if ch.isdigit())
        if len(digits) >= 4:  # a phone number: one connected to the account, or the one the customer verified with
            conds.append(ProductWorkspaceModel.live_org_id.in_(select(TelephonyPhoneNumberModel.organization_id).where(TelephonyPhoneNumberModel.address_normalized.like(f"%{digits}%"))))
            conds.append(ProductWorkspaceModel.id.in_(select(ProductBillingSettingsModel.workspace_id).where(ProductBillingSettingsModel.verified_phone.like(f"%{digits}%"))))
        query = query.where(or_(*conds))
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = (await session.scalars(query.order_by(ProductWorkspaceModel.id.desc()).limit(limit).offset(offset))).all()
    emails = await _owner_emails(session, [w.owner_user_id for w in rows])
    calls = await _calls(session, [w.live_org_id for w in rows])
    agents = dict((await session.execute(select(ProductAgentModel.workspace_id, func.count()).where(ProductAgentModel.workspace_id.in_([w.id for w in rows])).group_by(ProductAgentModel.workspace_id))).all()) if rows else {}
    settings = {s.workspace_id: s for s in (await session.scalars(select(ProductBillingSettingsModel).where(ProductBillingSettingsModel.workspace_id.in_([w.id for w in rows])))).all()} if rows else {}
    nums: dict[int, list[str]] = {}
    for org_id, address in (await session.execute(select(TelephonyPhoneNumberModel.organization_id, TelephonyPhoneNumberModel.address).where(
            TelephonyPhoneNumberModel.organization_id.in_([w.live_org_id for w in rows])).order_by(TelephonyPhoneNumberModel.id))).all() if rows else []:
        nums.setdefault(org_id, []).append(address)
    parent_ids = {x for w in rows for x in (w.parent_workspace_id, w.reseller_workspace_id) if x}
    parents = await _parent_names(session, parent_ids)
    out = []
    for w in rows:
        try:
            bal = float((await wallet.summary(w.live_org_id)).get("balance", 0) or 0)
        except Exception:  # noqa: BLE001 - one broken wallet must not hide the whole list
            bal = None
        s = settings.get(w.id)
        out.append({"id": w.public_id, "name": w.name, "owner": emails.get(w.owner_user_id), "created": w.created_at, "balance": bal, "agents": agents.get(w.id, 0),
                    "calls": calls.get(w.live_org_id, 0), "phone_verified": bool(s and s.phone_verified_at), "bonus": bool(s and s.signup_bonus_at),
                    "adopted": w.adopted, "child": w.parent_workspace_id is not None, "numbers": nums.get(w.live_org_id, [])[:6],
                    "company_customer": w.reseller_workspace_id is not None, "origin": _origin(w, parents)})
    return {"total": total or 0, "workspaces": out, "currency": config.CURRENCY}


async def _parent_names(session, ids: set[int]) -> dict[int, str]:
    """Names to show for the accounts others belong to: a company's brand name, otherwise the account's own name."""
    if not ids:
        return {}
    from api.db.product_models import ProductResellerModel

    names = {p.id: p.name for p in (await session.scalars(select(ProductWorkspaceModel).where(ProductWorkspaceModel.id.in_(ids)))).all()}
    for wid, brand in (await session.execute(select(ProductResellerModel.workspace_id, ProductResellerModel.brand_name).where(ProductResellerModel.workspace_id.in_(ids)))).all():
        if brand:
            names[wid] = brand
    return names


def _origin(w: ProductWorkspaceModel, parents: dict[int, str]) -> dict | None:
    """Where an account came from, for the owner's list: a company's customer (signed up on that company's own site) or a sub-account of another account."""
    if w.reseller_workspace_id is not None:
        return {"kind": "company", "label": f"Company customer of {parents.get(w.reseller_workspace_id, 'a company')}", "parent": parents.get(w.reseller_workspace_id)}
    if w.parent_workspace_id is not None:
        return {"kind": "sub", "label": f"Sub-account of {parents.get(w.parent_workspace_id, 'another account')}", "parent": parents.get(w.parent_workspace_id)}
    return None


async def _workspace(session, public_id: str) -> ProductWorkspaceModel:
    ws = await session.scalar(select(ProductWorkspaceModel).where(ProductWorkspaceModel.public_id == public_id))
    if ws is None:
        raise product_error(404, "workspace_not_found", "We couldn't find that workspace.")
    return ws


@router.get("/workspaces/{public_id}")
async def workspace_detail(public_id: str, base=Depends(require_admin), wallet: WalletGateway = Depends(get_wallet)):
    session, _ = base
    ws = await _workspace(session, public_id)
    s = await bl.get_settings(session, ws)
    await session.commit()
    try:
        w = await wallet.summary(ws.live_org_id)
    except Exception:  # noqa: BLE001
        w = {}
    members = (await session.execute(select(UserModel.email, ProductMembershipModel.role).join(ProductMembershipModel, ProductMembershipModel.user_id == UserModel.id).where(ProductMembershipModel.workspace_id == ws.id))).all()
    agents = (await session.scalars(select(ProductAgentModel).where(ProductAgentModel.workspace_id == ws.id).order_by(ProductAgentModel.id.desc()))).all()
    day = datetime.now(UTC) - timedelta(days=30)
    start, end = bl.month_bounds(bl.current_period())
    entries = await bl.usage_entries(session, ws.live_org_id, start, end) + await bl.practice_entries(session, ws, start, end)
    return {
        "id": ws.public_id, "name": ws.name, "created": ws.created_at, "adopted": ws.adopted, "currency": config.CURRENCY,
        "balance": float(w.get("balance", 0) or 0), "minutes_available": float(w.get("minutes_available", 0) or 0),
        "month_minutes": round(sum(e["minutes"] for e in entries), 2), "month_spend": round(sum(e["value"] for e in entries), 2),
        "calls_30d": (await _calls(session, [ws.live_org_id], day)).get(ws.live_org_id, 0),
        "phone_verified": s.phone_verified_at is not None, "verified_phone": f"+{s.verified_phone}" if s.verified_phone else None, "bonus_given": s.signup_bonus_at is not None,
        "members": [{"email": e, "role": r} for e, r in members],
        "agents": [{"id": a.public_id, "name": a.name, "status": a.status, "voice": a.voice_id} for a in agents],
        "swarvo_tts": ws.public_id in await swarvo_access.workspace_ids_with_access(session),
        "voice_pulse": s.voice_pulse if s.voice_pulse in (30, 60) else 60, "ivr_pulse": s.ivr_pulse if s.ivr_pulse in (30, 60) else None,
        "account": await _account(session, ws, s),
        "origin": _origin(ws, await _parent_names(session, {i for i in (ws.parent_workspace_id, ws.reseller_workspace_id) if i})),
        "contact": {"email": ws.contact_email, "phone": ws.contact_phone},
        "quiet": ws.parent_workspace_id is not None or ws.reseller_workspace_id is not None,
    }


async def _account(session, ws: ProductWorkspaceModel, s: ProductBillingSettingsModel) -> dict:
    """Everything the owner controls about one account: its place in the tree, what a sub-account may see, calls at once and prices."""
    org = await session.get(OrganizationModel, ws.live_org_id)
    parent = await session.get(ProductWorkspaceModel, ws.parent_workspace_id) if ws.parent_workspace_id else None
    subs = []
    for w in await sa.children(session, ws):
        o = await session.get(OrganizationModel, w.live_org_id)
        subs.append({"id": w.public_id, "name": w.name, "billing": w.billing_mode, "suspended": bool(w.suspended), "show_pricing": bool(w.show_pricing), "show_wallet": bool(w.show_wallet),
                     "use_parent_numbers": bool(w.use_parent_numbers), "products": sa.products_of(w), "concurrency": o.concurrency_limit if o else None,
                     "cap_value": o.wallet_cap_value if o else None, "cap_minutes": o.wallet_cap_minutes if o else None})
    return {
        "is_sub": parent is not None, "parent": {"id": parent.public_id, "name": parent.name} if parent else None, "billing": ws.billing_mode, "suspended": bool(ws.suspended),
        "show_pricing": bool(ws.show_pricing), "show_wallet": bool(ws.show_wallet), "use_parent_numbers": bool(ws.use_parent_numbers),
        "products": sa.products_of(ws), "all_products": [{"id": p, "name": sa.PRODUCT_NAMES[p]} for p in sa.PRODUCTS],
        "logins": await sa.logins(session, ws) if parent is not None else [],
        "concurrency": org.concurrency_limit if org else None, "concurrency_default": int(DEFAULT_ORG_CONCURRENCY_LIMIT),
        "voice_rate": s.voice_rate, "ivr_rate": s.ivr_rate, "ivr_rate_30": s.ivr_rate_30, "standard_voice_rate": config.PRICE_PER_MIN, "standard_ivr_rate": ivr_mod.rate_per_minute(60), "standard_ivr_rate_30": ivr_mod.rate_per_minute(30),
        "subaccounts": subs,
    }


class CycleIn(BaseModel):
    voice: int | None = Field(default=None)  # 30 or 60: AI voice agent calls
    ivr: int | None = Field(default=None)  # 30 or 60 forces it; None lets the customer choose per menu
    set_ivr: bool = False  # true to apply `ivr` (so that None can mean "let the customer choose")


@router.put("/workspaces/{public_id}/billing-cycle")
async def billing_cycle(public_id: str, body: CycleIn, base=Depends(require_admin)):
    """Bill this customer's AI voice calls and IVR every 30 or every 60 seconds."""
    session, admin = base
    ws = await _workspace(session, public_id)
    if body.voice is not None and body.voice not in (30, 60):
        raise product_error(400, "bad_cycle", "Choose 30 or 60 seconds.")
    if body.set_ivr and body.ivr not in (None, 30, 60):
        raise product_error(400, "bad_cycle", "Choose 30 or 60 seconds.")
    s = await bl.get_settings(session, ws)
    if body.voice is not None:
        s.voice_pulse = body.voice
        org = await session.get(OrganizationModel, ws.live_org_id)
        if org is not None and not ws.adopted:
            org.billing_pulse = body.voice
    if body.set_ivr:
        s.ivr_pulse = body.ivr
    await audit.record(session, ws.id, admin.id, "admin.billing_cycle", None, {"voice": body.voice, "ivr": body.ivr if body.set_ivr else "unchanged", "by": admin.email})
    await session.commit()
    return {"voice_pulse": s.voice_pulse if s.voice_pulse in (30, 60) else 60, "ivr_pulse": s.ivr_pulse if s.ivr_pulse in (30, 60) else None}


@router.get("/swarvo-api-pricing")
async def swarvo_prices(base=Depends(require_admin)):
    from api.product import swarvo_api

    session, _ = base
    return (await swarvo_api.get_prices(session)).model_dump(mode="json")


@router.put("/swarvo-api-pricing")
async def swarvo_prices_save(body: dict, base=Depends(require_admin)):
    from pydantic import ValidationError

    from api.product import swarvo_api

    session, admin = base
    try:
        prices = swarvo_api.PriceList.model_validate(body)
    except ValidationError as e:
        first = e.errors()[0]
        raise product_error(400, "bad_prices", str(first.get("msg", "Check the prices.")).removeprefix("Value error, "))
    out = (await swarvo_api.put_prices(session, prices)).model_dump(mode="json")
    await session.commit()
    return out


class SwarvoIn(BaseModel):
    everyone: bool | None = None
    enabled: bool | None = None  # for one workspace


@router.get("/swarvo-tts")
async def swarvo_status(base=Depends(require_admin)):
    """Who can use the swarvo-tts 2.5 voices. They are 'coming soon' for everyone else."""
    session, _ = base
    cur = await swarvo_access.get_setting(session)
    names = {}
    if cur["workspaces"]:
        rows = (await session.execute(select(ProductWorkspaceModel.public_id, ProductWorkspaceModel.name).where(ProductWorkspaceModel.public_id.in_(cur["workspaces"])))).all()
        names = dict(rows)
    return {"everyone": cur["everyone"], "workspaces": [{"id": i, "name": names.get(i, i)} for i in cur["workspaces"]], "discount_percent": swarvo_access.discount_percent()}


@router.put("/swarvo-tts")
async def swarvo_everyone(body: SwarvoIn, base=Depends(require_admin)):
    session, _ = base
    if body.everyone is None:
        raise product_error(400, "need_value", "Say whether everyone should have it.")
    cur = await swarvo_access.put_setting(session, everyone=body.everyone)
    await session.commit()
    return {"everyone": cur["everyone"]}


@router.put("/workspaces/{public_id}/swarvo-tts")
async def swarvo_workspace(public_id: str, body: SwarvoIn, base=Depends(require_admin)):
    session, _ = base
    ws = await _workspace(session, public_id)
    if body.enabled is None:
        raise product_error(400, "need_value", "Say whether to turn it on or off.")
    await swarvo_access.set_workspace(session, ws.public_id, body.enabled)
    await session.commit()
    return {"id": ws.public_id, "swarvo_tts": body.enabled}


class EmailIn(BaseModel):
    audience: str = Field(pattern="^(all|one|list)$")  # every main account's owner, one customer, or a list of addresses
    workspace_id: str | None = None
    emails: list[str] = Field(default_factory=list, max_length=200)
    subject: str = Field(min_length=3, max_length=150)
    message: str = Field(min_length=3, max_length=5000)
    test: bool = False  # send only to yourself first, to see how it looks


async def _send_all(mailer, items: list[tuple[str, str, str, str]]) -> None:
    import asyncio

    for to, subject, text, html in items:
        await mailer.send(to, subject, text, html)
        await asyncio.sleep(0.6)  # the email service allows only a couple of messages a second


@router.post("/email")
async def email_customers(body: EmailIn, tasks: BackgroundTasks, base=Depends(require_admin), mailer: emailer.Mailer = Depends(emailer.get_mailer)):
    """Write to your customers: product news, maintenance notices, a personal note. `test` sends one copy to you only. Messages go out one by one in the background."""
    import html as h

    session, admin = base
    if not mailer.enabled:
        raise product_error(503, "email_off", "Email isn't set up yet. Add PRODUCT_RESEND_API_KEY and PRODUCT_EMAIL_FROM on the server.")
    to: dict[str, int | None] = {}  # address -> workspace to note it in
    if body.test:
        to[admin.email] = None
    elif body.audience == "one":
        ws = await _workspace(session, body.workspace_id or "")
        owner = await session.get(UserModel, ws.owner_user_id)
        if owner and owner.email:
            to[owner.email] = ws.id
    elif body.audience == "list":
        for e in body.emails:
            e = e.strip().lower()
            if "@" in e and "." in e.split("@")[-1]:
                to[e] = None
    else:
        for ws in (await session.scalars(select(ProductWorkspaceModel).where(ProductWorkspaceModel.parent_workspace_id.is_(None)))).all():
            owner = await session.get(UserModel, ws.owner_user_id)
            if owner and owner.email:
                to.setdefault(owner.email, ws.id)
    if not to:
        raise product_error(400, "nobody", "There is nobody to send this to.")
    if len(to) > 500:
        raise product_error(400, "too_many", "That is more than 500 people in one go. Send it in parts.")
    paragraphs = "".join(f"<p>{h.escape(line)}</p>" for line in body.message.strip().splitlines() if line.strip())
    page = emailer.wrap(h.escape(body.subject), paragraphs)
    items = [(e, ("[Test] " if body.test else "") + body.subject, body.message.strip(), page) for e in to]
    tasks.add_task(_send_all, mailer, items)
    if not body.test:
        for ws_id in {w for w in to.values() if w}:
            await audit.record(session, ws_id, admin.id, "admin.email_sent", body.subject[:120], {"by": admin.email})
        await session.commit()
    return {"queued": len(items), "test": body.test}


class GiveNumberIn(BaseModel):
    number: str = Field(pattern=r"^\+[1-9]\d{7,14}$")  # a number already on the platform's own carrier account, e.g. +14155550123
    point_to_platform: bool = True  # set the number up at the carrier so calls to it reach this account


def _granted(row) -> dict:
    return {"id": row.id, "number": row.address, "active": bool(row.is_active), "agent": row.inbound_workflow_id is not None or bool((row.extra_metadata or {}).get("ivr_id"))}


async def _number_rows(session, ws: ProductWorkspaceModel) -> list[dict]:
    """Every number of an account, as support needs to see it: who answers it, where it came from, and what looks wrong."""
    from api.db.models import TelephonyConfigurationModel, TelephonyPhoneNumberModel
    from api.db.product_models import ProductAgentModel, ProductIvrModel

    rows = (await session.scalars(select(TelephonyPhoneNumberModel).where(TelephonyPhoneNumberModel.organization_id == ws.live_org_id).order_by(TelephonyPhoneNumberModel.id))).all()
    cfgs = {c.id: c for c in (await session.scalars(select(TelephonyConfigurationModel).where(TelephonyConfigurationModel.organization_id == ws.live_org_id))).all()}
    agents = (await session.scalars(select(ProductAgentModel).where(ProductAgentModel.workspace_id == ws.id))).all()
    by_wf = {a.live_workflow_id: a for a in agents if a.live_workflow_id}
    menus = {m.public_id: m for m in (await session.scalars(select(ProductIvrModel).where(ProductIvrModel.workspace_id == ws.id))).all()}
    out = []
    for r in rows:
        m = r.extra_metadata or {}
        a = by_wf.get(r.inbound_workflow_id) if r.inbound_workflow_id else None
        menu = menus.get(m.get("ivr_id")) if m.get("ivr_id") else None
        issues = []
        if not r.is_active:
            issues.append("The number is switched off or still pending, so calls to it are not answered.")
        if a is None and menu is None:
            issues.append("Nothing answers this number yet.")
        if a is not None and a.status != "live":
            issues.append(f"The agent {a.name} is not live, so callers won't reach it.")
        if menu is not None and menu.status != "live":
            issues.append(f"The menu {menu.name} is not live, so callers hear that the line is not taking calls.")
        if r.inbound_workflow_id and a is None:
            issues.append("It points at an agent that was deleted or is no longer live.")
        out.append({"id": r.id, "number": r.address, "country": r.country_code, "kind": m.get("kind", "local"), "active": bool(r.is_active), "granted": bool(m.get("granted")),
                    "carrier": m.get("carrier") or (cfgs[r.telephony_configuration_id].provider if r.telephony_configuration_id in cfgs else None), "sandbox": bool(m.get("sandbox")),
                    "monthly": float(m.get("monthly") or 0), "agent_id": a.public_id if a else None, "agent_name": a.name if a else None, "ivr_id": menu.public_id if menu else None,
                    "ivr_name": menu.name if menu else None, "fallback": m.get("fallback"), "hours": bool((m.get("hours") or {}).get("enabled")), "issues": issues,
                    "agent": r.inbound_workflow_id is not None or bool(m.get("ivr_id"))})
    return out


@router.get("/workspaces/{public_id}/numbers")
async def account_numbers(public_id: str, base=Depends(require_admin)):
    """All of a customer's phone numbers, with what answers each one and anything that looks wrong, plus the agents and menus a number can be pointed at."""
    from api.db.product_models import ProductAgentModel, ProductIvrModel

    session, _ = base
    ws = await _workspace(session, public_id)
    agents = (await session.scalars(select(ProductAgentModel).where(ProductAgentModel.workspace_id == ws.id).order_by(ProductAgentModel.id))).all()
    menus = (await session.scalars(select(ProductIvrModel).where(ProductIvrModel.workspace_id == ws.id).order_by(ProductIvrModel.id))).all()
    return {"numbers": await _number_rows(session, ws),
            "agents": [{"id": a.public_id, "name": a.name, "live": a.live_workflow_id is not None and a.status == "live"} for a in agents],
            "menus": [{"id": m.public_id, "name": m.name, "status": m.status} for m in menus]}


class FixNumberIn(BaseModel):
    answer: str | None = None  # "" = nobody; an agent id (agt_...) or "ivr:<menu id>"
    active: bool | None = None
    fallback: str | None = Field(default=None, pattern=r"^\+[1-9]\d{7,14}$")
    clear_fallback: bool = False
    clear_hours: bool = False


@router.patch("/workspaces/{public_id}/numbers/{number_id}")
async def fix_number(public_id: str, number_id: int, body: FixNumberIn, base=Depends(require_admin)):
    """Support: change what answers a customer's number, switch it on or off, or clear a fallback or business hours that are in the way. Every change is logged."""
    from api.db.models import TelephonyPhoneNumberModel
    from api.db.product_models import ProductAgentModel, ProductIvrModel

    session, admin = base
    ws = await _workspace(session, public_id)
    row = await session.scalar(select(TelephonyPhoneNumberModel).where(TelephonyPhoneNumberModel.id == number_id, TelephonyPhoneNumberModel.organization_id == ws.live_org_id))
    if row is None:
        raise product_error(404, "number_not_found", "That number isn't on this account.")
    meta, did = dict(row.extra_metadata or {}), {}
    if body.answer is not None:
        if body.answer == "":
            row.inbound_workflow_id = None
            meta.pop("ivr_id", None)
        elif body.answer.startswith("ivr:"):
            menu = await session.scalar(select(ProductIvrModel).where(ProductIvrModel.public_id == body.answer[4:], ProductIvrModel.workspace_id == ws.id))
            if menu is None:
                raise product_error(404, "ivr_not_found", "That menu isn't on this account.")
            if meta.get("carrier") == "smartflo" or meta.get("sandbox"):
                raise product_error(400, "no_menu_here", "A menu can't answer this kind of number.")
            row.inbound_workflow_id, meta["ivr_id"] = None, menu.public_id
        else:
            agent = await session.scalar(select(ProductAgentModel).where(ProductAgentModel.public_id == body.answer, ProductAgentModel.workspace_id == ws.id))
            if agent is None:
                raise product_error(404, "agent_not_found", "That agent isn't on this account.")
            if agent.live_workflow_id is None:
                raise product_error(400, "not_live_yet", "That agent has never been put live, so a number can't be connected to it.")
            row.inbound_workflow_id = agent.live_workflow_id
            meta.pop("ivr_id", None)
        did["answer"] = body.answer
    if body.active is not None:
        row.is_active = body.active
        did["active"] = body.active
    if body.clear_fallback:
        meta.pop("fallback", None)
        did["fallback"] = None
    elif body.fallback is not None:
        meta["fallback"] = body.fallback
        did["fallback"] = body.fallback
    if body.clear_hours:
        meta.pop("hours", None)
        did["hours"] = "cleared"
    row.extra_metadata = meta  # a new dict, so the change is saved
    if did:
        await audit.record(session, ws.id, admin.id, "admin.number_changed", row.address, {"by": admin.email, **did})
    await session.commit()
    return next(n for n in await _number_rows(session, ws) if n["id"] == row.id)


@router.post("/workspaces/{public_id}/numbers", status_code=201)
async def give_number(public_id: str, body: GiveNumberIn, base=Depends(require_admin), mailer: emailer.Mailer = Depends(emailer.get_mailer)):
    """Give a customer a number that is on the platform's own carrier account (a free testing number, for example). The customer sees it in Phone Numbers, pays no rent for it,
    and it is never released at the carrier when they remove it."""
    from api.db.models import TelephonyPhoneNumberModel
    from api.product import number_providers as providers
    from api.product.numbers_router import _inbound_url
    from api.utils.telephony_address import normalize_telephony_address

    session, admin = base
    ws = await _workspace(session, public_id)
    n = normalize_telephony_address(body.number)
    if await session.scalar(select(TelephonyPhoneNumberModel.id).where(TelephonyPhoneNumberModel.address_normalized == n.canonical)):
        raise product_error(409, "number_taken", "That number is already on an account. Remove it there first.")
    live = providers.live_config()
    prov = providers.provider_for("live")
    if live is None or prov is None:
        raise product_error(503, "numbers_unavailable", "Live phone numbers aren't set up yet, so there is no carrier account to take the number from.")
    if body.point_to_platform:
        try:
            await prov.link_existing(body.number, _inbound_url())
        except providers.NumberError as e:
            raise product_error(400, "link_failed", str(e))
    name, creds = live
    from api.db.models import TelephonyConfigurationModel as Cfg

    cfg = await session.scalar(select(Cfg).where(Cfg.organization_id == ws.live_org_id, Cfg.provider == name).limit(1))
    if cfg is None:
        cfg = Cfg(organization_id=ws.live_org_id, name="Phone numbers", provider=name, credentials=creds, is_default_outbound=True)
        session.add(cfg)
        await session.flush()
    row = TelephonyPhoneNumberModel(organization_id=ws.live_org_id, telephony_configuration_id=cfg.id, address=body.number, address_normalized=n.canonical, address_type=n.address_type,
                                    country_code=n.country_code, is_active=True, extra_metadata={"kind": "local", "granted": True, "sandbox": False, "monthly": 0.0, "reputation": "unknown"})
    session.add(row)
    await audit.record(session, ws.id, admin.id, "admin.number_given", body.number, {"by": admin.email})
    await session.commit()
    owner = await session.get(UserModel, ws.owner_user_id)
    if owner is not None and owner.email:
        await mailer.send(owner.email, "A phone number was added to your account", f"We added {body.number} to your account. Open Phone Numbers to connect it to an agent or a menu.",
                          emailer.wrap("A phone number was added", f"<p>We added <b>{body.number}</b> to your account at no charge. Open <b>Phone Numbers</b> to connect it to an agent or a menu.</p>",
                                       ("Open Phone Numbers", f"{emailer.app_url()}/numbers")))
    return _granted(row)


@router.delete("/workspaces/{public_id}/numbers/{number_id}", status_code=204)
async def take_number_back(public_id: str, number_id: int, base=Depends(require_admin)):
    """Take a given number back. It stays on the platform's carrier account: only the link to the customer is removed."""
    from api.db.models import TelephonyPhoneNumberModel

    session, admin = base
    ws = await _workspace(session, public_id)
    row = await session.scalar(select(TelephonyPhoneNumberModel).where(TelephonyPhoneNumberModel.id == number_id, TelephonyPhoneNumberModel.organization_id == ws.live_org_id))
    if row is None or not (row.extra_metadata or {}).get("granted"):
        raise product_error(404, "number_not_found", "That isn't a number you gave this account.")
    await audit.record(session, ws.id, admin.id, "admin.number_taken_back", row.address, {"by": admin.email})
    await session.delete(row)
    await session.commit()


class BalanceIn(BaseModel):
    amount: float = Field(ge=-1_000_000, le=1_000_000)  # positive adds money, negative takes it away
    note: str = Field(min_length=3, max_length=120)


@router.post("/workspaces/{public_id}/balance")
async def adjust_balance(public_id: str, body: BalanceIn, base=Depends(require_admin), wallet: WalletGateway = Depends(get_wallet)):
    session, admin = base
    ws = await _workspace(session, public_id)
    if body.amount == 0:
        raise product_error(400, "zero_amount", "Enter an amount above or below zero.")
    await wallet.credit(ws.live_org_id, body.amount, f"Admin adjustment: {body.note}", f"admin:{ws.id}:{uuid.uuid4().hex}")
    await audit.record(session, ws.id, admin.id, "admin.balance", body.note, {"amount": body.amount, "by": admin.email})
    await session.commit()
    w = await wallet.summary(ws.live_org_id)
    return {"balance": float(w.get("balance", 0) or 0)}


@router.post("/workspaces/{public_id}/verify-phone")
async def verify_phone(public_id: str, base=Depends(require_admin), wallet: WalletGateway = Depends(get_wallet)):
    """Mark a workspace's number check as done by hand (for a customer who cannot receive WhatsApp codes). Gives the bonus if it was waiting."""
    session, admin = base
    ws = await _workspace(session, public_id)
    s = await bl.get_settings(session, ws)
    if s.phone_verified_at is None:
        s.phone_verified_at = datetime.now(UTC)
        await audit.record(session, ws.id, admin.id, "admin.verify_phone", None, {"by": admin.email})
        await session.commit()
        await bl.ensure_billing(session, wallet, ws)
        await session.commit()
    return {"phone_verified": True}

# ---------------- accounts and sub-accounts: access, calls at once, prices, members ----------------
class RatesIn(BaseModel):
    voice_rate: float | None = Field(default=None, ge=0, le=10000)  # price per minute for AI voice calls; None with set_voice clears it
    ivr_rate: float | None = Field(default=None, ge=0, le=10000)
    ivr_rate_30: float | None = Field(default=None, ge=0, le=10000)  # IVR billed every 30 seconds; ivr_rate is the 60-second price
    set_voice: bool = False
    set_ivr: bool = False
    set_ivr_30: bool = False


@router.put("/workspaces/{public_id}/rates")
async def set_rates(public_id: str, body: RatesIn, base=Depends(require_admin)):
    """Set this account's own price per minute (AI voice calls, IVR). A sub-account on a shared wallet pays its main account's price, so set it on the main account."""
    session, admin = base
    ws = await _workspace(session, public_id)
    if ws.parent_workspace_id and ws.billing_mode == "shared":
        raise product_error(400, "shared_wallet", "This sub-account pays from its main account's wallet, at the main account's price. Set the price on the main account.")
    if not (body.set_voice or body.set_ivr or body.set_ivr_30):
        raise product_error(400, "nothing_to_change", "Say which price to change.")
    s = await bl.get_settings(session, ws)
    if body.set_voice:
        s.voice_rate = body.voice_rate
    if body.set_ivr:
        s.ivr_rate = body.ivr_rate
    if body.set_ivr_30:
        s.ivr_rate_30 = body.ivr_rate_30
    await audit.record(session, ws.id, admin.id, "admin.rates", None, {"voice": body.voice_rate if body.set_voice else "unchanged", "ivr": body.ivr_rate if body.set_ivr else "unchanged", "ivr_30": body.ivr_rate_30 if body.set_ivr_30 else "unchanged", "by": admin.email})
    await session.flush()
    await rates.sync_org_rate(session, ws)
    await session.commit()
    return {"voice_rate": s.voice_rate, "ivr_rate": s.ivr_rate, "ivr_rate_30": s.ivr_rate_30, "standard_voice_rate": config.PRICE_PER_MIN, "standard_ivr_rate": ivr_mod.rate_per_minute(60), "standard_ivr_rate_30": ivr_mod.rate_per_minute(30)}


class ConcurrencyIn(BaseModel):
    limit: int | None = Field(default=None, ge=1, le=1000)  # None goes back to the platform default


@router.put("/workspaces/{public_id}/concurrency")
async def set_concurrency(public_id: str, body: ConcurrencyIn, base=Depends(require_admin)):
    """How many calls this account can have running at the same moment. For a main account, its sub-accounts are held to the same ceiling."""
    session, admin = base
    ws = await _workspace(session, public_id)
    org = await session.get(OrganizationModel, ws.live_org_id)
    changed = 0
    if ws.parent_workspace_id:
        parent = await session.get(ProductWorkspaceModel, ws.parent_workspace_id)
        await sa.check_concurrency(session, parent, body.limit)
    org.concurrency_limit = body.limit
    if not ws.parent_workspace_id:
        changed = await sa.clamp_children(session, ws, body.limit)
    await audit.record(session, ws.id, admin.id, "admin.concurrency", None, {"limit": body.limit, "sub_accounts_lowered": changed, "by": admin.email})
    await session.commit()
    return {"concurrency": body.limit, "default": int(DEFAULT_ORG_CONCURRENCY_LIMIT), "sub_accounts_lowered": changed}


class AccessIn(BaseModel):
    show_pricing: bool | None = None
    show_wallet: bool | None = None
    use_parent_numbers: bool | None = None
    products: list[str] | None = None  # the products this sub-account may use (voice, chat, ivr, api)


@router.put("/workspaces/{public_id}/access")
async def set_access(public_id: str, body: AccessIn, base=Depends(require_admin)):
    """What a sub-account may see (prices, wallet) and use (the main account's numbers, for outbound calls only)."""
    session, admin = base
    ws = await _workspace(session, public_id)
    if not ws.parent_workspace_id:
        raise product_error(400, "not_a_sub_account", "These switches are for sub-accounts. A main account always has its wallet, prices and numbers.")
    for f in ("show_pricing", "show_wallet", "use_parent_numbers"):
        v = getattr(body, f)
        if v is not None:
            setattr(ws, f, v)
    if body.products is not None:
        ws.products = sa.clean_products(body.products)
    await audit.record(session, ws.id, admin.id, "admin.access", None, {**body.model_dump(exclude_none=True), "by": admin.email})
    await session.commit()
    return {"show_pricing": bool(ws.show_pricing), "show_wallet": bool(ws.show_wallet), "use_parent_numbers": bool(ws.use_parent_numbers), "products": sa.products_of(ws)}


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=128)
    name: str | None = Field(default=None, max_length=80)
    role: str = "admin"


class PasswordIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)


async def _sub(session, public_id: str) -> ProductWorkspaceModel:
    ws = await _workspace(session, public_id)
    if not ws.parent_workspace_id:
        raise product_error(400, "not_a_sub_account", "Sign-ins here are for sub-accounts. A main account signs in with its owner's email.")
    return ws


@router.post("/workspaces/{public_id}/logins", status_code=201)
async def add_login(public_id: str, body: LoginIn, base=Depends(require_admin)):
    """Give a sub-account its own email and password: that sign-in opens this sub-account only."""
    session, admin = base
    ws = await _sub(session, public_id)
    out = await sa.add_login(session, ws, body.email, body.password, body.name, body.role, admin.id)
    await session.commit()
    return out


@router.put("/workspaces/{public_id}/logins/password")
async def set_login_password(public_id: str, body: PasswordIn, base=Depends(require_admin)):
    session, admin = base
    ws = await _sub(session, public_id)
    await sa.set_login_password(session, ws, body.email, body.password, admin.id)
    await session.commit()
    return {"ok": True}


@router.delete("/workspaces/{public_id}/logins")
async def remove_login(public_id: str, email: str = Query(..., max_length=254), base=Depends(require_admin)):
    session, admin = base
    ws = await _sub(session, public_id)
    await sa.remove_login(session, ws, email, admin.id)
    await session.commit()
    return {"ok": True}


class SubCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    billing: str = "shared"
    cap_value: float | None = Field(default=None, gt=0, le=10_000_000)
    cap_minutes: float | None = Field(default=None, gt=0, le=10_000_000)
    max_concurrent: int | None = Field(default=None, ge=1, le=1000)


@router.post("/workspaces/{public_id}/sub-accounts", status_code=201)
async def create_sub(public_id: str, body: SubCreateIn, base=Depends(require_admin)):
    """Add a sub-account under a main account (the main account's owner becomes its owner)."""
    session, admin = base
    parent = await _workspace(session, public_id)
    if parent.parent_workspace_id:
        raise product_error(400, "not_a_parent", "Sub-accounts can only be added to a main account.")
    if body.billing not in sa.MODES:
        raise product_error(400, "bad_billing", "Choose the shared wallet or the sub-account's own wallet.")
    if len(await sa.children(session, parent)) >= sa.max_sub_accounts():
        raise product_error(400, "too_many", f"A main account can have up to {sa.max_sub_accounts()} sub-accounts.")
    await sa.check_concurrency(session, parent, body.max_concurrent)
    owner = await session.get(UserModel, parent.owner_user_id)
    ws = await sa.create(session, parent, owner, body.name.strip(), mode=body.billing, cap_value=body.cap_value, cap_minutes=body.cap_minutes, max_concurrent=body.max_concurrent)
    await audit.record(session, parent.id, admin.id, "admin.sub_account_created", ws.public_id, {"name": ws.name, "by": admin.email})
    await session.commit()
    return {"id": ws.public_id, "name": ws.name}


class SubChangeIn(BaseModel):
    billing: str | None = None
    cap_value: float | None = Field(default=None, gt=0, le=10_000_000)
    cap_minutes: float | None = Field(default=None, gt=0, le=10_000_000)
    clear_cap_value: bool = False
    clear_cap_minutes: bool = False
    paused: bool | None = None


@router.patch("/workspaces/{public_id}/sub-account")
async def change_sub(public_id: str, body: SubChangeIn, base=Depends(require_admin)):
    """Billing mode, monthly caps and pause/resume for a sub-account."""
    session, admin = base
    ws = await _workspace(session, public_id)
    if not ws.parent_workspace_id:
        raise product_error(400, "not_a_sub_account", "This is a main account.")
    if body.billing is not None and body.billing not in sa.MODES:
        raise product_error(400, "bad_billing", "Choose the shared wallet or the sub-account's own wallet.")
    parent = await session.get(ProductWorkspaceModel, ws.parent_workspace_id)
    org = await session.get(OrganizationModel, ws.live_org_id)
    sa.apply(org, parent, ws, mode=body.billing if body.billing != ws.billing_mode else None,
             cap_value=None if body.clear_cap_value else (body.cap_value if body.cap_value is not None else ...),
             cap_minutes=None if body.clear_cap_minutes else (body.cap_minutes if body.cap_minutes is not None else ...))
    if body.paused is not None:
        await sa.set_paused(session, ws, body.paused)
    await audit.record(session, ws.id, admin.id, "admin.sub_account_changed", None, {**body.model_dump(exclude_none=True, exclude_defaults=True), "by": admin.email})
    await session.commit()
    return {"billing": ws.billing_mode, "suspended": bool(ws.suspended)}


class MemberRoleIn(BaseModel):
    email: str = Field(max_length=200)
    role: str


@router.put("/workspaces/{public_id}/members")
async def set_member_role(public_id: str, body: MemberRoleIn, base=Depends(require_admin)):
    """Change what one person can do in an account (owner, admin, developer or viewer). An account always keeps at least one owner."""
    session, admin = base
    ws = await _workspace(session, public_id)
    if body.role not in {r.value for r in Role}:
        raise product_error(400, "bad_role", "Choose owner, admin, developer or viewer.")
    row = (await session.execute(select(ProductMembershipModel).join(UserModel, UserModel.id == ProductMembershipModel.user_id).where(
        ProductMembershipModel.workspace_id == ws.id, func.lower(UserModel.email) == body.email.strip().lower()))).scalars().first()
    if row is None:
        raise product_error(404, "member_not_found", "That person is not in this account.")
    if row.role == Role.OWNER.value and body.role != Role.OWNER.value:
        owners = await session.scalar(select(func.count(ProductMembershipModel.id)).where(ProductMembershipModel.workspace_id == ws.id, ProductMembershipModel.role == Role.OWNER.value)) or 0
        if owners <= 1:
            raise product_error(400, "last_owner", "An account needs at least one owner. Make someone else an owner first.")
    old = row.role
    row.role = body.role
    await audit.record(session, ws.id, admin.id, "admin.member_role", body.email.strip().lower(), {"from": old, "to": body.role, "by": admin.email})
    await session.commit()
    return {"email": body.email.strip().lower(), "role": body.role}


# ---------------- support requests (from the help form and the chat assistant) ----------------
class TicketChange(BaseModel):
    status: str | None = Field(default=None, pattern="^(open|closed)$")
    reply: str | None = Field(default=None, max_length=2000)


@router.get("/support")
async def support_list(status: str = Query(default="open", pattern="^(open|closed|all)$"), limit: int = Query(default=50, le=200), base=Depends(require_admin)):
    """Support requests, newest first. Each carries the customer's account summary and the chat that led to it."""
    from api.db.product_models import ProductSupportMessageModel as T
    from api.product import support_bot as sb

    session, _ = base
    q = select(T, ProductWorkspaceModel.name, UserModel.email).join(ProductWorkspaceModel, ProductWorkspaceModel.id == T.workspace_id).outerjoin(UserModel, UserModel.id == T.user_id).order_by(T.id.desc()).limit(limit)
    if status != "all":
        q = q.where(T.status == status)
    return [{"id": t.id, "ref": sb.ticket_ref(t.id), "workspace": ws, "email": email, "topic": t.topic, "source": t.source, "status": t.status, "subject": t.subject, "body": t.body,
             "reply": t.reply, "created": t.created_at.isoformat() if t.created_at else None} for t, ws, email in (await session.execute(q)).all()]


@router.patch("/support/{ticket_id}")
async def support_change(ticket_id: int, body: TicketChange, base=Depends(require_admin), mailer=Depends(emailer.get_mailer)):
    """Answer or close a request. A reply is emailed to the customer and shown to the chat assistant, so it can tell them."""
    from api.db.product_models import ProductSupportMessageModel as T
    from api.product import support_bot as sb

    session, admin = base
    t = await session.get(T, ticket_id)
    if t is None:
        raise product_error(404, "ticket_not_found", "We couldn't find that request.")
    if body.status:
        t.status = body.status
    if body.reply is not None and body.reply.strip():
        t.reply = body.reply.strip()
    t.updated_at = datetime.now(UTC)
    ref, reply, owner = sb.ticket_ref(t.id), t.reply, await session.get(UserModel, t.user_id) if t.user_id else None
    await session.commit()
    if body.reply and body.reply.strip() and owner and owner.email and getattr(mailer, "enabled", False):
        await mailer.send(owner.email, f"Re: your support request {ref}", f"{reply}\n\nYour request {ref} is {body.status or 'still open'}. You can reply in the chat or write back to this email.")
    return {"ok": True, "ref": ref}
