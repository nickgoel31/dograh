"""Read-only lists for the platform owner's automations (ActivePieces): who used the Swarvo API, and who signed up.

Guarded by one long random token, not by a login: set PLATFORM_ADMIN_TOKEN on the server (``openssl rand -hex 32``) and send
``Authorization: Bearer <token>``. With no token set these addresses do not exist (404).

    GET /api/v1/admin/usage     every account that has used text to speech
    GET /api/v1/admin/signups   new accounts since ?since=<ISO time> (default: the last 24 hours)
"""

from __future__ import annotations

import hmac
import os
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.models import UserModel
from api.db.product_models import ProductTtsUsageModel, ProductUserProfileModel, ProductWorkspaceModel
from api.product import emailer, swarvo_api
from api.product.deps import get_session
from api.product.errors import product_error

router = APIRouter(prefix="/admin", tags=["platform-admin"])
CHARS_PER_MINUTE = 400


async def platform_token(authorization: str | None = Header(default=None)) -> None:
    expected = os.getenv("PLATFORM_ADMIN_TOKEN", "").strip()
    if not expected:
        raise product_error(404, "not_found", "Not found.")
    given = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else ""
    if not given or not hmac.compare_digest(given.encode(), expected.encode()):
        raise product_error(401, "bad_token", "That token isn't valid.")


def _utm(profile) -> dict:
    """Which ad brought them (saved at sign-up from the page's utm tags); empty strings when unknown."""
    a = (profile.signup_attribution if profile else None) or {}
    return {"utm_source": a.get("source", ""), "utm_medium": a.get("medium", ""), "utm_campaign": a.get("campaign", "")}


async def _names(session: AsyncSession, user_ids: set[int]) -> dict[int, tuple[str, str, dict]]:
    """user id -> (email, name, utm tags)"""
    out: dict[int, tuple[str, str, dict]] = {}
    for uid in user_ids:
        user = await session.get(UserModel, uid)
        if user is None or not getattr(user, "email", None):
            continue
        profile = await session.get(ProductUserProfileModel, uid)
        out[uid] = (user.email, (profile.display_name if profile and profile.display_name else "") or user.email.split("@")[0], _utm(profile))
    return out


@router.get("/usage", dependencies=[Depends(platform_token)])
async def usage(session: AsyncSession = Depends(get_session)):
    today = swarvo_api.today()
    y_start = datetime.combine(today - timedelta(days=1), datetime.min.time(), swarvo_api.IST).astimezone(UTC)
    t_start = datetime.combine(today, datetime.min.time(), swarvo_api.IST).astimezone(UTC)
    yesterday = func.coalesce(func.sum(case((ProductTtsUsageModel.created_at >= y_start, case((ProductTtsUsageModel.created_at < t_start, ProductTtsUsageModel.chars), else_=0)), else_=0)), 0)
    rows = (await session.execute(select(ProductTtsUsageModel.workspace_id, func.sum(ProductTtsUsageModel.chars), yesterday).group_by(ProductTtsUsageModel.workspace_id))).all()
    owners = {w.id: w for w in (await session.scalars(select(ProductWorkspaceModel).where(ProductWorkspaceModel.id.in_([r[0] for r in rows])))).all()} if rows else {}
    people = await _names(session, {w.owner_user_id for w in owners.values()})
    topup = f"{emailer.app_url()}/billing"
    out = []
    for ws_id, total, y in rows:
        ws = owners.get(ws_id)
        who = people.get(ws.owner_user_id) if ws else None
        if who:
            out.append({"email": who[0], "name": who[1], "company": ws.name, "characters_total": int(total or 0), "characters_yesterday": int(y or 0),
                        "minutes_total": round((total or 0) / CHARS_PER_MINUTE), "topup_url": topup, **who[2]})
    return sorted(out, key=lambda r: -r["characters_total"])


@router.get("/signups", dependencies=[Depends(platform_token)])
async def signups(since: datetime | None = Query(default=None), session: AsyncSession = Depends(get_session)):
    since = since or datetime.now(UTC) - timedelta(hours=24)
    if since.tzinfo is None:
        since = since.replace(tzinfo=UTC)
    rows = (await session.scalars(select(ProductWorkspaceModel).where(ProductWorkspaceModel.parent_workspace_id.is_(None), ProductWorkspaceModel.created_at >= since).order_by(ProductWorkspaceModel.id))).all()
    people = await _names(session, {w.owner_user_id for w in rows})
    out = []
    for w in rows:
        who = people.get(w.owner_user_id)
        if not who:
            continue
        profile = await session.get(ProductUserProfileModel, w.owner_user_id)
        source = "company" if w.reseller_workspace_id is not None else "swarvo-api" if profile and profile.home_product == "api" else "app"
        out.append({"email": who[0], "name": who[1], "company": w.name, "source": source, "created_at": w.created_at.isoformat() if w.created_at else None, **_utm(profile)})
    return out
