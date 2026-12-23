"""Campaigns that play a phone menu (Swarvo IVR) to a list of people.

The scheduled job calls `tick`: for each running campaign inside its calling window it rings a few contacts at a time from the chosen number,
and the menu starts when a person answers (`answered`). A call nobody picks up is tried again later, up to the retries the customer chose.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select

from api.db.product_models import ProductIvrCampaignContactModel as Contact
from api.db.product_models import ProductIvrCampaignModel as Campaign
from api.db.product_models import ProductIvrModel, ProductWorkspaceModel
from api.product import contacts as ct
from api.product import ivr as ivr_mod

log = logging.getLogger(__name__)
AT_ONCE = 5  # calls a campaign has ringing at the same time
RING_FOR = timedelta(minutes=2)  # a call not answered by then is counted as unanswered


def in_window(slots: list[dict], tz: str, now: datetime) -> bool:
    local = now.astimezone(ZoneInfo(tz))
    hm = local.strftime("%H:%M")
    return any(int(s["day_of_week"]) == local.weekday() and s["start_time"] <= hm < s["end_time"] for s in slots or [])


async def counters(session, campaign_id: int) -> dict:
    # Postgres cannot sum a true/false, so rung contacts are counted with a CASE
    rows = (await session.execute(select(Contact.status, func.count(Contact.id), func.sum(case((Contact.attempts > 0, 1), else_=0))).where(Contact.campaign_id == campaign_id).group_by(Contact.status))).all()
    by = {s: int(n) for s, n, _ in rows}
    return {"total": sum(by.values()), "dialed": sum(int(d or 0) for _, _, d in rows), "answered": by.get("answered", 0), "no_answer": by.get("no_answer", 0),
            "failed": by.get("failed", 0), "waiting": by.get("pending", 0) + by.get("calling", 0)}


def _after_miss(c: Contact, camp: Campaign, now: datetime, final: str) -> None:
    """A try that did not connect: wait and try again, or give up."""
    tries = int((camp.retry or {}).get("max_retries") or 0)
    if c.attempts <= tries:
        c.status, c.next_at = "pending", now + timedelta(minutes=int((camp.retry or {}).get("delay_minutes") or 30))
    else:
        c.status = final


async def estimate(session, ws: ProductWorkspaceModel, ivr: ProductIvrModel, people: int) -> dict:
    """About what a campaign costs: people who pick up, times how long they usually stay on this menu, at this account's price per minute."""
    from api.db.product_models import ProductIvrCallModel as Call

    rows = (await session.execute(select(Call.seconds).where(Call.ivr_id == ivr.id, Call.seconds > 0).order_by(Call.id.desc()).limit(200))).all()
    secs = [int(r[0]) for r in rows]
    basis = "your recent calls on this menu" if len(secs) >= 5 else "a typical menu call (1 minute)"
    avg = sum(secs) / len(secs) if len(secs) >= 5 else 60.0
    pulse = int(ivr_mod.settings_of(ivr)["pulse"])
    rate = await ivr_mod.rate_for(session, ws, pulse)
    per_call = ivr_mod.seconds_billed(avg, pulse) * rate  # what one answered call is billed
    pickup = float((await session.scalar(select(func.count(Contact.id)).join(Campaign, Campaign.id == Contact.campaign_id).where(Campaign.workspace_id == ws.id, Contact.status == "answered")) or 0))
    tried = float(await session.scalar(select(func.count(Contact.id)).join(Campaign, Campaign.id == Contact.campaign_id).where(Campaign.workspace_id == ws.id, Contact.attempts > 0)) or 0)
    rate_up = pickup / tried if tried >= 20 else 0.5
    return {"people": people, "pickup_rate": round(rate_up, 2), "avg_seconds": round(avg), "per_minute": rate, "basis": basis,
            "expected": round(people * rate_up * per_call, 2), "most": round(people * per_call, 2), "pulse": pulse}


async def answered(session, contact_id: int, ivr_pk: int, call_uuid: str) -> dict:
    """A contact picked up: remember the call and give the menu their details ({name} ...). Returns the call's starting variables."""
    c = await session.get(Contact, contact_id)
    camp = await session.get(Campaign, c.campaign_id) if c else None
    if c is None or camp is None or camp.ivr_id != ivr_pk:  # (a menu with an A/B partner may answer in its place: begin() picks it after this check)
        return {}
    c.status, c.call_uuid, c.last_at = "answered", call_uuid, datetime.now(UTC)
    return {**{str(k)[:40]: str(v)[:200] for k, v in (c.vars or {}).items() if k != "phone_number"}, "_campaign": camp.public_id}


async def tick(session, base: str, now: datetime | None = None, dial=None) -> int:
    """Ring the people who are due. Returns how many calls were placed."""
    now = now or datetime.now(UTC)
    dial = dial or ivr_mod.dial_out
    placed = 0
    for due in (await session.scalars(select(Campaign).where(Campaign.status == "scheduled", Campaign.start_at.is_not(None), Campaign.start_at <= now))).all():
        due.status = "running"  # made for later: its time has come
    await session.commit()
    for camp in (await session.scalars(select(Campaign).where(Campaign.status == "running"))).all():
        try:
            placed += await _run(session, camp, base, now, dial)
        except Exception:  # noqa: BLE001 - one campaign never stops the others
            await session.rollback()
            log.warning("IVR campaign %s could not be run", camp.public_id, exc_info=True)
    return placed


async def _run(session, camp: Campaign, base: str, now: datetime, dial) -> int:
    for c in (await session.scalars(select(Contact).where(Contact.campaign_id == camp.id, Contact.status == "calling", Contact.last_at < now - RING_FOR))).all():
        _after_miss(c, camp, now, "no_answer")
    left = await session.scalar(select(func.count(Contact.id)).where(Contact.campaign_id == camp.id, Contact.status.in_(("pending", "calling"))))
    if not left:
        camp.status = "done"
        await session.commit()
        return 0
    if not in_window(camp.slots, camp.timezone, now):
        await session.commit()
        return 0
    ivr = await session.get(ProductIvrModel, camp.ivr_id)
    ws = await session.get(ProductWorkspaceModel, camp.workspace_id)
    if ivr is None or ws is None or ivr.status != "live":
        await session.commit()  # the menu is not live: wait, nothing is dialled
        return 0
    from api.product import billing
    from api.product.ids import encode_id

    if await billing.company_dry(session, ws):  # the reseller is out of money: wait, nothing is dialled
        await session.commit()
        return 0
    cfg, num = await ivr_mod.caller_number(session, ws, ivr, prefer=encode_id("num", camp.number_id) if camp.number_id else None)
    if cfg is None:
        await session.commit()
        return 0
    ringing = await session.scalar(select(func.count(Contact.id)).where(Contact.campaign_id == camp.id, Contact.status == "calling")) or 0
    due = (await session.scalars(select(Contact).where(Contact.campaign_id == camp.id, Contact.status == "pending", (Contact.next_at.is_(None)) | (Contact.next_at <= now))
                                 .order_by(Contact.id).limit(max(0, AT_ONCE - ringing)))).all()
    stop = await ct.blocked_set(session, camp.workspace_id) if due else set()
    placed = 0
    for c in due:
        if c.phone in stop:  # added to the do-not-call list after the campaign was made
            c.status = "failed"
            continue
        c.attempts, c.last_at, c.status = c.attempts + 1, now, "calling"
        await session.commit()  # saved before ringing, so a crash never rings the same person twice at once
        try:
            await dial(cfg, num.address, c.phone, ivr_mod.start_url(base, ivr.public_id, cfg.id, num.id, c.id))
            placed += 1
        except Exception:  # noqa: BLE001
            log.warning("IVR campaign %s: could not ring contact %s", camp.public_id, c.id, exc_info=True)
            _after_miss(c, camp, now, "failed")
    await session.commit()
    return placed
