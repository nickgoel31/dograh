"""Campaigns for phone menus: upload a list, pick a menu and a number to call from, and the platform rings everyone and plays the menu."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from api.db.product_models import ProductIvrCallModel, ProductIvrModel, ProductCampaignAuditModel
from api.db.product_models import ProductIvrCampaignContactModel as Contact
from api.db.product_models import ProductIvrCampaignModel as Campaign
from api.product import campaigns as camp
from api.product import contacts as ct
from api.product import ivr as ivr_mod
from api.product import ivr_campaigns as svc
from api.product import ivr_engine as eng
from api.product.campaigns_router import ContactsBody, SlotIn
from api.product.deps import Ctx, get_ctx, product_enabled, require
from api.product.errors import product_error
from api.product.ids import new_public_id
from api.product.roles import Perm

router = APIRouter(prefix="/product/ivr-campaigns", tags=["ivr-campaigns"], dependencies=[Depends(product_enabled("ivr"))])


class CreateBody(ContactsBody):
    name: str = Field(min_length=1, max_length=120)
    ivr_id: str
    number_id: str | None = None  # call from this number; empty = the menu's own outbound number
    start_at: datetime | None = None  # begin by itself at this local time (in `timezone`); empty = wait for Start
    timezone: str = "Asia/Kolkata"
    slots: list[SlotIn] = Field(min_length=1, max_length=14)
    max_retries: int = Field(default=2, ge=0, le=5)
    retry_delay_minutes: int = Field(default=30, ge=1, le=240)
    consent_confirmed: bool = False
    dnc_checked: bool = False


class CampaignOut(BaseModel):
    id: str
    name: str
    ivr_id: str
    ivr_name: str
    status: str
    number: str | None
    start_at: str | None = None
    total: int = 0
    dialed: int = 0
    answered: int = 0
    no_answer: int = 0
    failed: int = 0
    waiting: int = 0


async def _get(ctx: Ctx, public_id: str) -> Campaign:
    row = await ctx.session.scalar(select(Campaign).where(Campaign.public_id == public_id, Campaign.workspace_id == ctx.workspace.id))
    if row is None:
        raise product_error(404, "campaign_not_found", "We couldn't find that campaign.")
    return row


async def _out(ctx: Ctx, c: Campaign) -> CampaignOut:
    from api.db.models import TelephonyPhoneNumberModel

    ivr = await ctx.session.get(ProductIvrModel, c.ivr_id)
    num = await ctx.session.get(TelephonyPhoneNumberModel, c.number_id) if c.number_id else None
    return CampaignOut(id=c.public_id, name=c.name, ivr_id=ivr.public_id if ivr else "", ivr_name=ivr.name if ivr else "", status=c.status, number=num.address if num else None, start_at=c.start_at.isoformat() if c.start_at else None,
                       **await svc.counters(ctx.session, c.id))


class EstimateBody(BaseModel):
    ivr_id: str
    people: int = Field(ge=1, le=100_000)


@router.post("/estimate")
async def estimate(body: EstimateBody, ctx: Ctx = Depends(get_ctx)):
    """What a campaign would about cost, before starting it."""
    ivr = await ctx.session.scalar(select(ProductIvrModel).where(ProductIvrModel.public_id == body.ivr_id, ProductIvrModel.workspace_id == ctx.workspace.id))
    if ivr is None:
        raise product_error(404, "ivr_not_found", "We couldn't find that menu.")
    est = await svc.estimate(ctx.session, ctx.workspace, ivr, body.people)
    if not ctx.sees_pricing:  # prices are the main account's business
        est = {k: v for k, v in est.items() if k not in ("expected", "most", "per_minute")}
    return est


@router.get("", response_model=list[CampaignOut])
async def list_campaigns(ctx: Ctx = Depends(get_ctx)):
    rows = (await ctx.session.scalars(select(Campaign).where(Campaign.workspace_id == ctx.workspace.id).order_by(Campaign.id.desc()))).all()
    return [await _out(ctx, c) for c in rows]


@router.post("", response_model=CampaignOut, status_code=201)
async def create(body: CreateBody, ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    from api.product.ids import decode_id

    if ctx.environment != "live":
        raise product_error(400, "live_only", "Campaigns call real people, so they run in Live mode. Switch to Live to start one.")
    ivr = await ctx.session.scalar(select(ProductIvrModel).where(ProductIvrModel.public_id == body.ivr_id, ProductIvrModel.workspace_id == ctx.workspace.id))
    if ivr is None:
        raise product_error(404, "ivr_not_found", "We couldn't find that menu.")
    if ivr.status != "live":
        raise product_error(400, "ivr_not_live", "Put this menu live first, then call people with it.")
    cfg, num = await ivr_mod.caller_number(ctx.session, ctx.workspace, ivr, prefer=body.number_id)
    if cfg is None:
        raise product_error(400, "no_number", "Campaigns call from your own phone numbers. Get a number on the Phone Numbers page first.")
    if body.number_id and decode_id("num", body.number_id) != num.id:
        raise product_error(400, "bad_number", "Choose one of your own phone numbers to call from.")
    slots = [s.model_dump() for s in body.slots]
    try:
        camp.check_compliance(consent=body.consent_confirmed, dnc_checked=body.dnc_checked, tz=body.timezone, slots=slots)
        r = camp.check_contacts(body.csv_text, body.country.upper())
    except ValueError as e:
        raise product_error(400, "compliance_blocked", str(e))
    stop = await ct.blocked_set(ctx.session, ctx.workspace.id)
    valid = [v for v in r["valid"] if v["phone_number"] not in stop]
    if not valid:
        raise product_error(400, "bad_contacts", "None of the phone numbers in this file could be used." if not r["valid"] else "Everyone in this file is on your do-not-call list.")
    start_at = None
    if body.start_at is not None:
        from datetime import timedelta
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            tz = ZoneInfo(body.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise product_error(400, "bad_timezone", "We don't recognise that time zone.")
        start_at = (body.start_at.replace(tzinfo=tz) if body.start_at.tzinfo is None else body.start_at).astimezone(UTC)
        if start_at < datetime.now(UTC) - timedelta(minutes=1):
            raise product_error(400, "in_the_past", "Pick a start time that hasn't passed yet.")
        if start_at > datetime.now(UTC) + timedelta(days=90):
            raise product_error(400, "too_far", "A campaign can be scheduled up to 90 days ahead.")
    row = Campaign(public_id=new_public_id("ivc"), start_at=start_at, workspace_id=ctx.workspace.id, ivr_id=ivr.id, name=body.name.strip(), status="scheduled", timezone=body.timezone, slots=slots,
                   retry={"max_retries": body.max_retries, "delay_minutes": body.retry_delay_minutes}, number_id=num.id if body.number_id else None)
    ctx.session.add(row)
    await ctx.session.flush()
    for v in valid:
        ctx.session.add(Contact(campaign_id=row.id, phone=v["phone_number"], vars={k: x for k, x in v.items() if k != "phone_number"}))
    ctx.session.add(ProductCampaignAuditModel(workspace_id=ctx.workspace.id, user_id=ctx.user.id, campaign_ref=row.id, action="ivr_created", at=datetime.now(UTC),
                                              detail={"contacts": len(valid), "invalid": len(r["invalid"]), "duplicates": r["duplicates"], "skipped_do_not_call": len(r["valid"]) - len(valid), "consent_confirmed": True,
                                                      "dnc_attested": True, "timezone": body.timezone, "slots": slots, "menu": ivr.public_id}))
    await ctx.session.commit()
    await ctx.session.refresh(row)  # the platform's sessions forget loaded values after a commit
    return await _out(ctx, row)


async def _set(ctx: Ctx, campaign_id: str, status: str, allowed: tuple[str, ...]) -> CampaignOut:
    row = await _get(ctx, campaign_id)
    if row.status not in allowed:
        raise product_error(400, "bad_state", "That can't be done to this campaign right now.")
    row.status = status
    await ctx.session.commit()
    await ctx.session.refresh(row)  # the platform's sessions forget loaded values after a commit
    return await _out(ctx, row)


@router.post("/{campaign_id}/start", response_model=CampaignOut)
async def start(campaign_id: str, ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    return await _set(ctx, campaign_id, "running", ("scheduled",))


@router.post("/{campaign_id}/pause", response_model=CampaignOut)
async def pause(campaign_id: str, ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    return await _set(ctx, campaign_id, "paused", ("running",))


@router.post("/{campaign_id}/resume", response_model=CampaignOut)
async def resume(campaign_id: str, ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    return await _set(ctx, campaign_id, "running", ("paused",))


@router.delete("/{campaign_id}", status_code=204)
async def remove(campaign_id: str, ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    row = await _get(ctx, campaign_id)
    if row.status == "running":
        raise product_error(400, "bad_state", "Pause the campaign before deleting it.")
    await ctx.session.delete(row)
    await ctx.session.commit()


def _cell(v) -> str:
    s = str(v if v is not None else "")
    return "'" + s if s[:1] in "=+-@" else s


@router.get("/{campaign_id}/results.csv")
async def results(campaign_id: str, ctx: Ctx = Depends(get_ctx)):
    """Who was called, how many tries it took, and what each person did in the menu: a spreadsheet to download."""
    row = await _get(ctx, campaign_id)
    contacts = (await ctx.session.scalars(select(Contact).where(Contact.campaign_id == row.id).order_by(Contact.id))).all()
    calls = {c.call_uuid: c for c in (await ctx.session.scalars(select(ProductIvrCallModel).where(ProductIvrCallModel.call_uuid.in_([c.call_uuid for c in contacts if c.call_uuid])))).all()} if contacts else {}
    from zoneinfo import ZoneInfo

    from api.product.ivr_router import OUTCOME_LABEL, _keys

    ist = ZoneInfo("Asia/Kolkata")
    extra = sorted({k for c in contacts for k in (c.vars or {})})
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Phone", *extra, "Call status", "Tries", "Last try (IST)", "Seconds", "What happened", "What the caller did", "Answers given"])
    for c in contacts:
        call = calls.get(c.call_uuid)
        last = (c.last_at if c.last_at is None or c.last_at.tzinfo else c.last_at.replace(tzinfo=UTC))
        answers = "; ".join(f"{k}: {v}" for k, v in ((call.vars if call else None) or {}).items() if k not in ("caller", "_test", "_campaign") and k not in (c.vars or {}))
        status = (c.status or "").replace("_", " ").capitalize()
        happened = OUTCOME_LABEL.get(call.outcome, call.outcome) if call else ""
        did = (" , ".join(_keys(call)) or "Nothing pressed") if call else ""
        w.writerow([_cell(c.phone), *[_cell((c.vars or {}).get(k, "")) for k in extra], status, c.attempts, last.astimezone(ist).strftime("%d-%m-%Y %I:%M %p") if last else "",
                    ivr_mod.duration_seconds(call) if call else "", happened, did, _cell(answers)])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="campaign-results.csv"'})
