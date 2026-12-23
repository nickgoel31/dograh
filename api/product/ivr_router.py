"""Swarvo IVR over HTTP: the workspace's menus (build, test, publish), their calls, and the signed Plivo callbacks that run a live call."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from api.db.product_models import ProductAgentModel, ProductBillingSettingsModel, ProductIvrAudioModel, ProductIvrCallModel, ProductIvrDialModel, ProductIvrModel
from api.product import ivr as ivr_mod
from api.product import ivr_audio
from api.product import ivr_engine as eng
from api.product import rates
from api.product.deps import Ctx, get_ctx, get_session, require
from api.product.errors import product_error
from api.product.ids import encode_id
from api.product.ids import new_public_id
from api.product.roles import Perm
from sqlalchemy.ext.asyncio import AsyncSession

from api.product.deps import product_enabled  # noqa: E402

router = APIRouter(prefix="/product/ivr", tags=["ivr"], dependencies=[Depends(product_enabled("ivr"))])
public = APIRouter(prefix="/ivr", tags=["ivr-callbacks"], include_in_schema=False)


def _outbound_starter() -> dict:
    """A menu that rings people: say who is calling and why, then take their answer. No opening hours, a campaign has its own."""
    return eng.clean({"start": "main", "nodes": {
        "main": {"type": "menu", "label": "Why we are calling", "say": "Hello! I am calling from our team with a quick offer. If you are interested and would like a call back, press 1. If not, press 2.",
                 "options": {"1": "yes", "2": "no"}, "retries": 1},
        "yes": {"type": "say", "label": "Interested", "say": "Thank you! Our team will call you back shortly.", "next": "bye"},
        "no": {"type": "say", "label": "Not interested", "say": "No problem. Thank you for your time.", "next": "bye"},
        "bye": {"type": "hangup", "label": "Goodbye", "say": "Have a nice day."},
    }})


def _starter() -> dict:
    """A menu most businesses want on day one: open or closed, then sales / support / a person."""
    return eng.clean({"start": "hours", "nodes": {
        "hours": {"type": "hours", "label": "Are we open?", "open": "main", "closed": "closed"},
        "main": {"type": "menu", "label": "Main menu", "say": "Thank you for calling. For sales, press 1. For support, press 2. To leave a message, press 3.",
                 "options": {"1": "sales", "2": "support", "3": "vm"}, "retries": 2},
        "sales": {"type": "say", "label": "Sales", "say": "Our sales team will be happy to help. Please leave your name and number after the beep.", "next": "vm"},
        "support": {"type": "say", "label": "Support", "say": "For support, please leave a message and we will call you back today.", "next": "vm"},
        "closed": {"type": "say", "label": "We are closed", "say": "We are closed right now. Please leave a message and we will call you back.", "next": "vm"},
        "vm": {"type": "voicemail", "label": "Voicemail", "say": "Please leave your message after the beep, then press hash.", "seconds": 60, "next": "bye"},
        "bye": {"type": "hangup", "label": "Goodbye", "say": "Thank you. Goodbye."},
    }})


class IvrOut(BaseModel):
    id: str
    name: str
    status: str
    flow: dict
    settings: dict
    problems: list[str]
    numbers: list[str]
    calls: int
    pulse_locked: bool = False  # the platform owner set this customer's IVR billing cycle
    updated: str | None


class CreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    starter: bool = True
    kind: str = Field(default="inbound", pattern="^(inbound|outbound)$")  # people ring the menu, or the menu rings people


class ChangeBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    flow: dict | None = None
    settings: dict | None = None


class TestCallBody(BaseModel):
    number: str = Field(max_length=24)
    mine: bool = False  # the person confirms the number is theirs


class SimBody(BaseModel):
    node: str | None = None
    digits: str = ""
    speech: str = ""
    tries: int = 0
    vars: dict = Field(default_factory=dict)
    open: bool = True
    recorded: bool = False  # the caller finished leaving a message at this step


async def _get(ctx: Ctx, public_id: str) -> ProductIvrModel:
    row = await ctx.session.scalar(select(ProductIvrModel).where(ProductIvrModel.public_id == public_id, ProductIvrModel.workspace_id == ctx.workspace.id))
    if row is None:
        raise product_error(404, "ivr_not_found", "We couldn't find that menu.")
    return row


async def _numbers_of(ctx: Ctx, public_id: str) -> list[str]:
    from api.db.models import TelephonyPhoneNumberModel

    rows = (await ctx.session.scalars(select(TelephonyPhoneNumberModel).where(TelephonyPhoneNumberModel.organization_id == ctx.workspace.live_org_id))).all()
    return [r.address for r in rows if (r.extra_metadata or {}).get("ivr_id") == public_id]


async def _out(ctx: Ctx, r: ProductIvrModel) -> IvrOut:
    calls = await ctx.session.scalar(select(func.count(ProductIvrCallModel.id)).where(ProductIvrCallModel.ivr_id == r.id)) or 0
    owner = await ctx.session.get(ProductBillingSettingsModel, ctx.workspace.id)
    st = ivr_mod.settings_of(r)
    locked = owner is not None and owner.ivr_pulse in (30, 60)
    if locked:
        st["pulse"] = owner.ivr_pulse
    elif cycle := await rates.company_pulse(ctx.session, ctx.workspace, "ivr"):  # their company sets the billing cycle
        st["pulse"], locked = cycle, True
    return IvrOut(id=r.public_id, name=r.name, status=r.status, flow=r.flow or {}, settings=st, pulse_locked=locked, problems=eng.problems(r.flow) if r.flow else [],
                  numbers=await _numbers_of(ctx, r.public_id), calls=int(calls), updated=r.updated_at.isoformat() if r.updated_at else None)


@router.get("/options")
async def options(ctx: Ctx = Depends(get_ctx)):
    """What the builder offers: voices, languages, billing choices and today's prices."""
    return {"voices": ivr_mod.VOICES, "languages": ivr_mod.LANGUAGES, "types": list(eng.TYPES),
            "pricing": [{"pulse": p, "per_minute": await ivr_mod.rate_for(ctx.session, ctx.workspace, p)} for p in (60, 30)] if ctx.sees_pricing else []}


@router.get("", response_model=list[IvrOut])
async def list_ivrs(ctx: Ctx = Depends(get_ctx)):
    rows = (await ctx.session.scalars(select(ProductIvrModel).where(ProductIvrModel.workspace_id == ctx.workspace.id).order_by(ProductIvrModel.id))).all()
    return [await _out(ctx, r) for r in rows]


@router.post("", response_model=IvrOut, status_code=201)
async def create(body: CreateBody, ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    n = await ctx.session.scalar(select(func.count(ProductIvrModel.id)).where(ProductIvrModel.workspace_id == ctx.workspace.id)) or 0
    if n >= 25:
        raise product_error(400, "too_many", "You can have up to 25 menus. Delete one you no longer use.")
    out = body.kind == "outbound"
    flow = (_outbound_starter() if out else _starter()) if body.starter else eng.clean({"start": "hello", "nodes": {"hello": {"type": "say", "label": "Greeting", "say": "Hello! I am calling from our team." if out else "Hello, thank you for calling.", "next": "bye"}, "bye": {"type": "hangup", "label": "Goodbye", "say": "Goodbye."}}})
    row = ProductIvrModel(public_id=new_public_id("ivr"), workspace_id=ctx.workspace.id, name=body.name.strip(), status="draft", flow=flow, settings={"kind": body.kind})
    ctx.session.add(row)
    await ctx.session.commit()
    return await _out(ctx, row)


def _call_query(ctx: Ctx, ivr: str | None, outcome: str | None, search: str | None, start: str | None, end: str | None):
    """The workspace's calls, newest first, narrowed by menu, outcome, a number fragment and a date range (YYYY-MM-DD)."""
    q = select(ProductIvrCallModel, ProductIvrModel).join(ProductIvrModel, ProductIvrModel.id == ProductIvrCallModel.ivr_id).where(ProductIvrCallModel.workspace_id == ctx.workspace.id)
    if ivr:
        q = q.where(ProductIvrModel.public_id == ivr)
    if outcome == "test":  # the "Call me" test calls
        q = q.where(ProductIvrCallModel.vars["_test"].as_string() == "yes")
    elif outcome:
        q = q.where(ProductIvrCallModel.outcome == outcome)
    if search and search.strip():
        like = f"%{search.strip()}%"
        q = q.where(ProductIvrCallModel.from_number.like(like) | ProductIvrCallModel.to_number.like(like))
    try:
        if start:
            q = q.where(ProductIvrCallModel.started_at >= datetime.fromisoformat(start).replace(tzinfo=UTC))
        if end:
            q = q.where(ProductIvrCallModel.started_at < datetime.fromisoformat(end).replace(tzinfo=UTC) + timedelta(days=1))
    except ValueError:
        raise product_error(400, "bad_date", "Dates must look like 2026-03-31.")
    return q.order_by(ProductIvrCallModel.id.desc())


def _labels(flow: dict | None) -> dict[str, str]:
    return {k: (v.get("label") or k) for k, v in ((flow or {}).get("nodes") or {}).items()}


def _keys(c: ProductIvrCallModel) -> list[str]:
    """What the caller did, in order, for the call list and the export. Every silence in a row counts once ("No response x3")."""
    out: list[str] = []
    silent = 0

    def flush():
        nonlocal silent
        if silent:
            out.append("No response" + (f" x{silent}" if silent > 1 else ""))
            silent = 0

    for t in c.trail or []:
        if t.get("event") == "no_input":
            silent += 1
        elif t.get("event") == "input" and (t.get("digits") or t.get("speech")):
            flush()
            out.append(f"Pressed {t['digits']}" if t.get("digits") else f"Said \u201c{t['speech']}\u201d")
    flush()
    return out


def _row(c: ProductIvrCallModel, ivr: ProductIvrModel, price: bool = True) -> dict:
    return {"id": c.id, "ivr": ivr.name, "ivr_id": ivr.public_id, "from": c.from_number, "to": c.to_number, "started": c.started_at.isoformat() if c.started_at else None,
            "seconds": ivr_mod.duration_seconds(c), "outcome": c.outcome, "path": [t["node"] for t in (c.trail or [])], "pressed": _keys(c),
            "voicemail_url": c.voicemail_url, "cost": c.amount if price else None, "billed": c.billed if price else None,
            "test": (c.vars or {}).get("_test") == "yes", "campaign": (c.vars or {}).get("_campaign"), "manual": (c.vars or {}).get("_dial") == "manual"}


@router.get("/calls")
async def all_calls(ivr: str | None = None, outcome: str | None = None, search: str | None = None, start: str | None = None, end: str | None = None,
                    limit: int = Query(default=50, le=200), offset: int = Query(default=0, ge=0), ctx: Ctx = Depends(get_ctx)):
    rows = (await ctx.session.execute(_call_query(ctx, ivr, outcome, search, start, end).limit(limit).offset(offset))).all()
    return [_row(c, m, ctx.sees_pricing) for c, m in rows]


OUTCOME_LABEL = {"menu": "Hung up in the menu", "transferred": "Transferred to a person", "agent": "Passed to the AI agent", "voicemail": "Left a voicemail",
                 "hangup": "Finished (the menu ended the call)", "time_limit": "Cut at the time limit", "hard_cut": "Hard cut (line dropped)"}


def _length(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def _export_rows(rows, sees_pricing: bool, csv_safe: bool = False):
    from zoneinfo import ZoneInfo

    ist = ZoneInfo("Asia/Kolkata")
    out = []
    for c, m in rows:
        lab = _labels(m.flow)
        at = c.started_at if c.started_at is None or c.started_at.tzinfo else c.started_at.replace(tzinfo=UTC)
        at = at.astimezone(ist) if at else None
        secs = ivr_mod.duration_seconds(c)
        kind = "Test call" if (c.vars or {}).get("_test") == "yes" else "Manual call" if (c.vars or {}).get("_dial") else "Campaign" if (c.vars or {}).get("_campaign") else "Incoming"
        nodes_seen: list[str] = []
        for t in c.trail or []:
            name = lab.get(t["node"], t["node"])
            if not nodes_seen or nodes_seen[-1] != name:
                nodes_seen.append(name)
        steps = " > ".join(nodes_seen)
        answers = "; ".join(f"{k}: {v}" for k, v in (c.vars or {}).items() if k not in ("caller", "_test", "_campaign"))
        row = [at.strftime("%d-%m-%Y") if at else "", at.strftime("%I:%M:%S %p") if at else "", kind, m.name, (_cell if csv_safe else _xl)(c.from_number), (_cell if csv_safe else _xl)(c.to_number), secs, _length(secs),
               OUTCOME_LABEL.get(c.outcome, c.outcome), " , ".join(_keys(c)) or "Nothing pressed", steps, answers, c.voicemail_url or ""]
        if sees_pricing:
            row += ["Yes" if c.billed else "Not yet", round(c.amount or 0, 2) if c.billed else ""]
        out.append(row)
    return out


@router.get("/calls/export")
async def export_calls(ivr: str | None = None, outcome: str | None = None, search: str | None = None, start: str | None = None, end: str | None = None,
                       format: str = Query(default="xlsx", pattern="^(xlsx|csv)$"), ctx: Ctx = Depends(get_ctx)):
    """Every matching call as a tidy spreadsheet (Excel, or CSV): date, time (India), caller, length, what happened and what the caller did, voicemail link, cost."""
    rows = (await ctx.session.execute(_call_query(ctx, ivr, outcome, search, start, end).limit(5000))).all()
    head = ["Date", "Time (IST)", "Type", "Menu", "Caller", "Number called", "Seconds", "Length (min:sec)", "What happened", "What the caller did", "Path through the menu", "Answers given", "Voicemail"]
    if ctx.sees_pricing:
        head += ["Billed", "Cost (INR)"]
    body = _export_rows(rows, ctx.sees_pricing, csv_safe=format == "csv")
    if format == "csv":
        import csv
        import io

        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(head)
        w.writerows(body)
        return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="ivr-calls.csv"'})
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Calls"
    ws.append(head)
    for r in body:
        ws.append(r)
    fill, white = PatternFill("solid", fgColor="1F2A44"), Font(bold=True, color="FFFFFF")
    for cell in ws[1]:
        cell.fill, cell.font, cell.alignment = fill, white, Alignment(vertical="center", horizontal="left", wrap_text=True)
    ws.row_dimensions[1].height = 26
    widths = [12, 13, 11, 20, 16, 16, 9, 12, 28, 30, 44, 30, 14, 9, 11]
    for i, _ in enumerate(head):
        ws.column_dimensions[get_column_letter(i + 1)].width = widths[i]
    banded = PatternFill("solid", fgColor="F3F5FA")
    for n, row in enumerate(ws.iter_rows(min_row=2), start=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if n % 2 == 0:
                cell.fill = banded
        link = row[12]
        if link.value:
            link.hyperlink, link.value = str(link.value), "Listen"
            link.font = Font(color="0563C1", underline="single")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    s = wb.create_sheet("Summary")
    total = sum(r[6] for r in body)
    result_counts: dict[str, int] = {}
    for r in body:
        result_counts[r[8]] = result_counts.get(r[8], 0) + 1
    s.append(["IVR calls export"])
    s["A1"].font = Font(bold=True, size=14)
    s.append(["Calls in this file", len(body)])
    s.append(["Total talk time (min:sec)", _length(total)])
    s.append(["Voicemails left", sum(1 for r in body if r[12])])
    if ctx.sees_pricing:
        s.append(["Total billed (INR)", round(sum(r[14] or 0 for r in body if isinstance(r[14], (int, float))), 2)])
    s.append([])
    s.append(["What happened", "Calls"])
    s.cell(row=s.max_row, column=1).font = s.cell(row=s.max_row, column=2).font = Font(bold=True)
    for k, v in sorted(result_counts.items(), key=lambda kv: -kv[1]):
        s.append([k, v])
    s.column_dimensions["A"].width = 34
    s.column_dimensions["B"].width = 16
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": 'attachment; filename="ivr-calls.xlsx"'})


@router.get("/calls/{call_id}/voicemail")
async def call_voicemail(call_id: int, ctx: Ctx = Depends(get_ctx)):
    """The voicemail of one call, streamed through us so it plays in the call details (the phone provider's own link can be blocked by the browser)."""
    import httpx

    c = await ctx.session.scalar(select(ProductIvrCallModel).where(ProductIvrCallModel.id == call_id, ProductIvrCallModel.workspace_id == ctx.workspace.id))
    if c is None:
        raise product_error(404, "call_not_found", "We couldn't find that call.")
    url = c.voicemail_url
    if not url and c.outcome == "voicemail":  # the link never reached us (the line was cut mid-message): ask the phone provider for it
        try:
            provider = await ivr_mod.provider_for(c.config_id, c.org_id)
            url = (await provider.recording_for(c.call_uuid)) if provider is not None and hasattr(provider, "recording_for") else None
        except Exception as e:  # noqa: BLE001
            logger.warning(f"IVR voicemail lookup failed for call {call_id}: {e}")
        if url:
            c.voicemail_url = url[:500]
            await ctx.session.commit()
    if not url:
        raise product_error(404, "no_voicemail", "This call has no voicemail yet. A message that was just left can take a minute to appear.")
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as http:
            r = await http.get(url)
        r.raise_for_status()
    except httpx.HTTPError:
        raise product_error(502, "voicemail_unavailable", "We couldn't fetch the recording from the phone provider. Try again in a minute.")
    kind = r.headers.get("content-type", "").split(";")[0] or "audio/mpeg"
    return Response(content=r.content, media_type=kind if kind.startswith("audio/") else "audio/mpeg", headers={"Cache-Control": "private, max-age=3600"})


def _xl(v: str) -> str:
    """A phone number in an Excel cell stays text; only a leading = would be read as a formula."""
    v = v or ""
    return "'" + v if v[:1] == "=" else v


def _cell(v: str) -> str:
    """Stop a spreadsheet from treating text as a formula, and keep phone numbers from turning into 9.1E+11."""
    v = v or ""
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=600)
    voice: str
    language: str
    speed: int = Field(100, ge=70, le=130)
    volume: int = Field(0, ge=-6, le=6)


@router.post("/speech")
async def simulator_speech(body: SpeakIn, ctx: Ctx = Depends(get_ctx)):
    """The simulator's audio for one sentence, in the real call voice. Each sentence is made once and then replayed for free."""
    from api.product import ivr_preview
    from api.utils import rate_limit

    if body.voice not in {v["id"] for v in ivr_mod.VOICES} or body.language not in ivr_mod.LANGUAGES:
        raise product_error(400, "bad_voice", "Choose one of the voices in the list.")
    await rate_limit.enforce(f"ivrspeech:{ctx.workspace.id}", 300, 3600, "That's a lot of tries. Please wait a few minutes.")
    audio = await ivr_preview.speech(ctx.session, body.voice, ivr_mod.speak_language(body.voice, body.language), body.text, speed=body.speed, volume=body.volume)
    if audio is None:
        raise product_error(503, "no_voice", "The voice preview isn't set up. The words are shown as text; use “Call me” to hear them.")
    return Response(content=audio, media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/live")
async def live_calls(ctx: Ctx = Depends(get_ctx)):
    """Calls on the line right now. The phone provider is asked which calls are still connected, so a call disappears as soon as it is cut;
    only when it can't be asked do we fall back to "a step in the last 90 seconds"."""
    from sqlalchemy import and_, or_

    now = datetime.now(UTC)
    q = (select(ProductIvrCallModel, ProductIvrModel).join(ProductIvrModel, ProductIvrModel.id == ProductIvrCallModel.ivr_id)
         .where(ProductIvrCallModel.workspace_id == ctx.workspace.id, ProductIvrCallModel.billed.is_(False), ProductIvrCallModel.ended_at.is_(None),
                ProductIvrCallModel.started_at >= now - timedelta(hours=5))
         .order_by(ProductIvrCallModel.id.desc()).limit(200))
    lines: dict[tuple, set[str] | None] = {}
    out = []
    for c, m in (await ctx.session.execute(q)).all():
        key = (c.config_id, c.org_id)
        if key not in lines:
            lines[key] = await ivr_mod.live_ids(*key)
        live = lines[key]
        last_at = c.last_at if c.last_at is None or c.last_at.tzinfo else c.last_at.replace(tzinfo=UTC)
        if live is not None:
            if c.call_uuid not in live:
                continue  # the phone provider says it is over
        elif not ((c.outcome == "menu" and last_at >= now - ivr_mod.LIVE_FOR) or (c.outcome == "voicemail" and last_at >= now - timedelta(minutes=4))
                  or (c.outcome in ("transferred", "agent") and last_at >= now - timedelta(hours=3))):
            continue
        lab = _labels(m.flow)
        last = (c.trail or [])[-1]["node"] if c.trail else None
        started = c.started_at if c.started_at is None or c.started_at.tzinfo else c.started_at.replace(tzinfo=UTC)
        out.append({"id": c.id, "ivr": m.name, "ivr_id": m.public_id, "from": c.from_number, "to": c.to_number, "started": started.isoformat() if started else None,
                    "seconds": int((now - started).total_seconds()) if started else 0, "outcome": c.outcome,
                    "where": {"menu": "In the menu", "voicemail": "Leaving a message", "transferred": "Talking to a person", "agent": "Talking to the AI agent"}.get(c.outcome, c.outcome),
                    "step": lab.get(last, last) if last else None, "pressed": _keys(c)})
    return out


@router.get("/calls/{call_id}")
async def call_detail(call_id: int, ctx: Ctx = Depends(get_ctx)):
    """One call in full: each step the caller heard, what they pressed or said, answers they gave, the voicemail and the cost."""
    r = (await ctx.session.execute(select(ProductIvrCallModel, ProductIvrModel).join(ProductIvrModel, ProductIvrModel.id == ProductIvrCallModel.ivr_id)
                                   .where(ProductIvrCallModel.id == call_id, ProductIvrCallModel.workspace_id == ctx.workspace.id))).first()
    if r is None:
        raise product_error(404, "call_not_found", "We couldn't find that call.")
    c, m = r
    lab, nodes = _labels(m.flow), (m.flow or {}).get("nodes") or {}
    steps = [{"at": t.get("at"), "node": t["node"], "label": lab.get(t["node"], t["node"]), "type": (nodes.get(t["node"]) or {}).get("type"), "event": t.get("event"),
              "digits": t.get("digits") or "", "speech": t.get("speech") or ""} for t in (c.trail or [])]
    lines = []
    for st, t in zip(steps, c.trail or []):
        said = eng.fill((nodes.get(t["node"]) or {}).get("say") or "", c.vars or {}).strip()
        st["said"] = said
        if st["digits"]:
            lines.append(f"Caller pressed: {st['digits']}")
        if st["speech"]:
            lines.append(f"Caller said: {st['speech']}")
        if said:
            lines.append(f"Menu ({st['label']}): {said}")
    return {**_row(c, m, ctx.sees_pricing), "transcript": chr(10).join(lines), "steps": steps, "answers": {k: v for k, v in (c.vars or {}).items() if k not in ("caller", "_test", "_campaign")}, "minutes": c.minutes if ctx.sees_pricing else None, "agent_run": c.run_id}


@router.get("/{ivr_id}/ab")
async def ab_results(ivr_id: str, ctx: Ctx = Depends(get_ctx)):
    """How the two menus of an A/B test did, counting only calls since the test began: calls, how many reached the chosen result, and the average length."""
    row = await _get(ctx, ivr_id)
    ab = ivr_mod.settings_of(row).get("ab")
    if not ab:
        raise product_error(404, "no_test", "This menu has no A/B test running.")
    other = await ctx.session.scalar(select(ProductIvrModel).where(ProductIvrModel.public_id == ab["with"], ProductIvrModel.workspace_id == ctx.workspace.id))
    if other is None:
        raise product_error(404, "no_test", "The other menu of this test was deleted.")
    since = datetime.fromisoformat(ab["since"]) if ab.get("since") else datetime.now(UTC)
    out = []
    for m, share in ((row, 100 - int(ab["percent"])), (other, int(ab["percent"]))):
        calls = (await ctx.session.execute(select(ProductIvrCallModel.outcome, ProductIvrCallModel.seconds, ProductIvrCallModel.vars).where(
            ProductIvrCallModel.ivr_id == m.id, ProductIvrCallModel.started_at >= since))).all()
        real = [c for c in calls if (c[2] or {}).get("_test") != "yes"]
        hits = sum(1 for c in real if c[0] == ab["goal"])
        out.append({"id": m.public_id, "name": m.name, "share": share, "calls": len(real), "hits": hits, "rate": round(100 * hits / len(real), 1) if real else 0.0,
                    "avg_seconds": round(sum(int(c[1] or 0) for c in real) / len(real)) if real else 0})
    a, b = out
    leader = None
    if a["calls"] >= 20 and b["calls"] >= 20 and abs(a["rate"] - b["rate"]) >= 5:
        leader = (a if a["rate"] > b["rate"] else b)["id"]
    return {"goal": ab["goal"], "goal_label": ivr_mod.AB_GOALS[ab["goal"]], "since": ab.get("since"), "menus": out, "leader": leader,
            "note": "A winner shows once both menus have at least 20 calls and differ by 5 points or more." if leader is None else None}


@router.get("/overview")
async def overview(ctx: Ctx = Depends(get_ctx)):
    ws = ctx.workspace.id
    total = await ctx.session.scalar(select(func.count(ProductIvrCallModel.id)).where(ProductIvrCallModel.workspace_id == ws)) or 0
    by = (await ctx.session.execute(select(ProductIvrCallModel.outcome, func.count(ProductIvrCallModel.id)).where(ProductIvrCallModel.workspace_id == ws).group_by(ProductIvrCallModel.outcome))).all()
    spent = await ctx.session.scalar(select(func.coalesce(func.sum(ProductIvrCallModel.amount), 0.0)).where(ProductIvrCallModel.workspace_id == ws)) or 0.0
    menus = await ctx.session.scalar(select(func.count(ProductIvrModel.id)).where(ProductIvrModel.workspace_id == ws)) or 0
    return {"menus": int(menus), "calls": int(total), "outcomes": {k: int(v) for k, v in by}, "spent": round(float(spent), 2)}


# ---------------- the person's own recordings ----------------
async def _used_by(ctx: Ctx) -> dict[str, list[str]]:
    """Which menus play each recording."""
    used: dict[str, list[str]] = {}
    for name, flow in (await ctx.session.execute(select(ProductIvrModel.name, ProductIvrModel.flow).where(ProductIvrModel.workspace_id == ctx.workspace.id))).all():
        for rid in ivr_audio.ids_in(flow):
            used.setdefault(rid, []).append(name)
    return used


@router.get("/audio")
async def list_audio(ctx: Ctx = Depends(get_ctx)):
    """The recordings this workspace has made or uploaded, newest first, with a link to play each and the menus that use it."""
    from api.utils.common import get_backend_endpoints

    base, _ = await get_backend_endpoints()
    rows = (await ctx.session.execute(select(ProductIvrAudioModel.public_id, ProductIvrAudioModel.name, ProductIvrAudioModel.seconds).where(ProductIvrAudioModel.workspace_id == ctx.workspace.id).order_by(ProductIvrAudioModel.id.desc()))).all()
    used = await _used_by(ctx)
    return [{"id": pid, "name": name, "seconds": float(sec or 0), "url": ivr_mod.audio_address(base, pid), "used_in": used.get(pid, [])} for pid, name, sec in rows]


@router.post("/audio", status_code=201)
async def add_audio(request: Request, name: str = Query(min_length=1, max_length=120), ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    """Save a recording. The body is the WAV file itself (the browser converts what the person recorded or chose)."""
    from api.utils.common import get_backend_endpoints

    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > ivr_audio.MAX_BYTES + 1024:
        raise product_error(413, "audio_too_big", "That recording is too long. Keep each one under two minutes.")
    data = await request.body()
    try:
        seconds = ivr_audio.inspect(data)
    except ivr_audio.BadAudio as e:
        raise product_error(400, "bad_audio", str(e))
    have = await ctx.session.scalar(select(func.count(ProductIvrAudioModel.id)).where(ProductIvrAudioModel.workspace_id == ctx.workspace.id)) or 0
    if have >= ivr_audio.MAX_PER_WORKSPACE:
        raise product_error(400, "too_many", f"You can keep up to {ivr_audio.MAX_PER_WORKSPACE} recordings. Delete ones you no longer use.")
    pid, clean_name = new_public_id("rec"), name.strip()
    ctx.session.add(ProductIvrAudioModel(public_id=pid, workspace_id=ctx.workspace.id, name=clean_name, seconds=seconds, data=data))
    await ctx.session.commit()
    base, _ = await get_backend_endpoints()
    return {"id": pid, "name": clean_name, "seconds": seconds, "url": ivr_mod.audio_address(base, pid), "used_in": []}


@router.delete("/audio/{audio_id}", status_code=204)
async def remove_audio(audio_id: str, ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    row = await ctx.session.scalar(select(ProductIvrAudioModel).where(ProductIvrAudioModel.public_id == audio_id, ProductIvrAudioModel.workspace_id == ctx.workspace.id))
    if row is None:
        raise product_error(404, "audio_not_found", "We couldn't find that recording.")
    menus = (await _used_by(ctx)).get(audio_id, [])
    if menus:
        raise product_error(409, "audio_in_use", f"This recording is used in “{menus[0]}”. Take it out of the menu first.")
    await ctx.session.delete(row)
    await ctx.session.commit()


class ImportBody(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    flow: dict | None = None
    settings: dict | None = None
    start: str | None = None  # a bare flow ({"start", "nodes"}) is accepted too
    nodes: dict | None = None


@router.post("/import", response_model=IvrOut, status_code=201)
async def import_menu(body: ImportBody, ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    """Make a menu from a JSON file: all its steps and settings. It starts as a draft. Recordings and phone numbers belong to the account, so they are not carried over."""
    n = await ctx.session.scalar(select(func.count(ProductIvrModel.id)).where(ProductIvrModel.workspace_id == ctx.workspace.id)) or 0
    if n >= 25:
        raise product_error(400, "too_many", "You can have up to 25 menus. Delete one you no longer use.")
    raw = body.flow if body.flow is not None else ({"start": body.start, "nodes": body.nodes} if body.nodes is not None else None)
    if not isinstance(raw, dict):
        raise product_error(400, "bad_menu", "That file has no menu in it. It needs a \"flow\" with a \"start\" step and its \"nodes\".")
    try:
        flow = ivr_audio.keep_known(eng.clean(raw), set((await ctx.session.scalars(select(ProductIvrAudioModel.public_id).where(ProductIvrAudioModel.workspace_id == ctx.workspace.id))).all()))
        mine = {k: v for k, v in (body.settings or {}).items() if k not in ("outbound_number", "ab")}  # these point at this account's own numbers and menus
        settings = ivr_mod.clean_settings(mine, ivr_mod.settings_of(ProductIvrModel(settings={})))
    except (eng.FlowError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise product_error(400, "bad_menu", f"That menu can't be used: {e}")
    row = ProductIvrModel(public_id=new_public_id("ivr"), workspace_id=ctx.workspace.id, name=(body.name or "Imported menu").strip() or "Imported menu", status="draft", flow=flow, settings=settings)
    ctx.session.add(row)
    await ctx.session.commit()
    return await _out(ctx, row)


@router.get("/{ivr_id}/export")
async def export_menu(ivr_id: str, ctx: Ctx = Depends(get_ctx)):
    """The menu as a JSON file: its name, steps and settings, ready to import again here or in another account."""
    row = await _get(ctx, ivr_id)
    st = {k: v for k, v in ivr_mod.settings_of(row).items() if k not in ("outbound_number", "ab")}
    return Response(json.dumps({"name": row.name, "flow": row.flow, "settings": st}, indent=2, ensure_ascii=False), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="menu.json"'})


@router.get("/{ivr_id}", response_model=IvrOut)
async def get_one(ivr_id: str, ctx: Ctx = Depends(get_ctx)):
    return await _out(ctx, await _get(ctx, ivr_id))


@router.patch("/{ivr_id}", response_model=IvrOut)
async def change(ivr_id: str, body: ChangeBody, ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    row = await _get(ctx, ivr_id)
    try:
        if body.name is not None:
            row.name = body.name.strip()
        if body.flow is not None:
            row.flow = ivr_audio.keep_known(eng.clean(body.flow), set((await ctx.session.scalars(select(ProductIvrAudioModel.public_id).where(ProductIvrAudioModel.workspace_id == ctx.workspace.id))).all()))
            if row.status == "live" and eng.problems(row.flow):
                row.status = "draft"  # a menu with a dead end never stays live
        if body.settings is not None:
            row.settings = ivr_mod.clean_settings(body.settings, ivr_mod.settings_of(row))
            ab = row.settings.get("ab")
            if ab:
                other = await ctx.session.scalar(select(ProductIvrModel).where(ProductIvrModel.public_id == ab["with"], ProductIvrModel.workspace_id == ctx.workspace.id))
                if other is None or other.id == row.id:
                    raise ValueError("Choose another one of your own menus to test against.")
            if row.settings.get("outbound_number"):
                cfg, num = await ivr_mod.caller_number(ctx.session, ctx.workspace, row, prefer=row.settings["outbound_number"])
                if num is None or encode_id("num", num.id) != row.settings["outbound_number"]:
                    raise ValueError("Choose one of your own phone numbers to call from.")
    except (eng.FlowError, ValueError) as e:
        raise product_error(400, "bad_menu", str(e))
    row.updated_at = datetime.now(UTC)
    await ctx.session.commit()
    return await _out(ctx, row)


@router.post("/{ivr_id}/status", response_model=IvrOut)
async def set_status(ivr_id: str, status: str = Query(pattern="^(live|paused|draft)$"), ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    row = await _get(ctx, ivr_id)
    if status == "live":
        issues = eng.problems(row.flow)
        if issues:
            raise product_error(400, "not_ready", "Fix this first: " + issues[0])
    row.status = status
    await ctx.session.commit()
    return await _out(ctx, row)


@router.delete("/{ivr_id}", status_code=204)
async def remove(ivr_id: str, ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    from api.db.models import TelephonyPhoneNumberModel

    row = await _get(ctx, ivr_id)
    for n in (await ctx.session.scalars(select(TelephonyPhoneNumberModel).where(TelephonyPhoneNumberModel.organization_id == ctx.workspace.live_org_id))).all():
        if (n.extra_metadata or {}).get("ivr_id") == ivr_id:
            n.extra_metadata = {k: v for k, v in (n.extra_metadata or {}).items() if k != "ivr_id"}
    await ctx.session.delete(row)
    await ctx.session.commit()


@router.post("/{ivr_id}/simulate")
async def simulate(ivr_id: str, body: SimBody, ctx: Ctx = Depends(get_ctx)):
    """Try the menu in the browser, free: what a caller would hear, and where each answer leads."""
    row = await _get(ctx, ivr_id)
    flow, s = row.flow, ivr_mod.settings_of(row)
    node = body.node or flow["start"]
    if node not in flow["nodes"]:
        raise product_error(400, "bad_step", "That step doesn't exist.")
    common = dict(vars=body.vars, is_open=lambda _h: body.open, hours=s.get("hours"))
    if body.node and body.recorded:
        st = eng.after_record(flow, node, **common)
    elif body.node and (body.digits or body.speech or body.tries):
        st = eng.answer(flow, node, digits=body.digits, speech=body.speech, tries=body.tries, **common)
    else:
        st = eng.step(flow, node, **common)
    return {"say": st.say, "then": st.then, "trail": st.trail}


@router.post("/{ivr_id}/test-call")
async def test_call(ivr_id: str, body: TestCallBody, ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    """Ring the number the person typed with this menu, as a real call from one of their own numbers. It is billed like any menu call."""
    import re

    from api.product import audit
    from api.product import contacts as ct
    from api.utils import rate_limit
    from api.utils.common import get_backend_endpoints

    row = await _get(ctx, ivr_id)
    number = re.sub(r"[\s()-]", "", body.number)
    if not re.fullmatch(r"\+[1-9]\d{7,14}", number):
        raise product_error(400, "bad_number", "Enter your number with its country code, like +919876543210.")
    if not body.mine:
        raise product_error(400, "confirm_number", "Tick the box to confirm this number is yours. We only ring your own phone for a test.")
    issues = eng.problems(row.flow)
    if issues:
        raise product_error(400, "not_ready", "Fix this first: " + issues[0])
    if ct.normalize(number) in await ct.blocked_set(ctx.session, ctx.workspace.id):
        raise product_error(400, "blocked_number", "That number is on your do-not-call list.")
    cfg, num = await ivr_mod.caller_number(ctx.session, ctx.workspace, row)
    if cfg is None:
        raise product_error(400, "no_number", "To get a test call you need a phone number first. Get one in Phone Numbers, then try again.")
    await rate_limit.enforce(f"ivrtest:{ctx.workspace.id}", 15, 600, "That's a lot of test calls in a row. Please try again in a few minutes.")
    base, _ = await get_backend_endpoints()
    try:
        await ivr_mod.dial_out(cfg, num.address, number, ivr_mod.start_url(base, row.public_id, cfg.id, num.id))
    except Exception as e:  # noqa: BLE001
        detail = getattr(e, "detail", None) or str(e)
        logger.warning(f"IVR test call failed: {detail}")
        raise product_error(502, "call_failed", "We couldn't place the call. If your phone provider is on a trial, it may only call numbers you have verified with them.")
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "ivr.test_call", row.public_id, {"to_last4": number[-4:]})
    await ctx.session.commit()
    return {"ok": True, "from": num.address}


@router.get("/{ivr_id}/calls")
async def calls_of(ivr_id: str, limit: int = Query(default=50, le=200), ctx: Ctx = Depends(get_ctx)):
    return await all_calls(ivr=ivr_id, limit=limit, offset=0, ctx=ctx)


# ---------------- the one-by-one dialer (Try it panel) ----------------
class DialBody(BaseModel):
    number: str = Field(max_length=24)
    name: str | None = Field(default=None, max_length=80)
    consent: bool = False  # the person confirms they may call this number


RING_SECONDS = 45  # how long we let it ring before the network gives up
STUCK_AFTER = timedelta(seconds=100)  # no news from the network by now: call it unanswered


def _dial_out(d: ProductIvrDialModel) -> dict:
    now = datetime.now(UTC)

    def aware(t):
        return t if t is None or t.tzinfo else t.replace(tzinfo=UTC)

    done = d.status in ("ended", "no_answer", "busy", "failed", "cancelled")
    answered, ended, started = aware(d.answered_at), aware(d.ended_at), aware(d.started_at)
    return {"id": d.public_id, "number": d.to_number, "from": d.from_number, "name": d.name, "status": d.status, "reason": d.reason, "done": done,
            "started_at": started.isoformat() if started else None, "answered_at": answered.isoformat() if answered else None, "ended_at": ended.isoformat() if ended else None,
            "seconds": d.seconds if done else (int((now - answered).total_seconds()) if answered else 0),
            "ringing_for": int((now - started).total_seconds()) if started and not done and not answered else 0}


@router.post("/{ivr_id}/dial")
async def dial(ivr_id: str, body: DialBody, ctx: Ctx = Depends(require(Perm.AGENTS_WRITE))):
    """Ring one person now with this live menu, from one of the account's own numbers. A real, billed call. The Try it panel then follows it with GET /dials/{id}."""
    import re

    from api.product import audit
    from api.product import billing
    from api.product import contacts as ct
    from api.utils import rate_limit
    from api.utils.common import get_backend_endpoints

    row = await _get(ctx, ivr_id)
    number = re.sub(r"[\s()-]", "", body.number)
    if not re.fullmatch(r"\+[1-9]\d{7,14}", number):
        raise product_error(400, "bad_number", "Enter the number with its country code, like +919876543210.")
    if not body.consent:
        raise product_error(400, "confirm_consent", "Tick the box to confirm this person has agreed to be called.")
    if row.status != "live":
        raise product_error(400, "not_live", "Put this menu live first. Manual calls play the live menu. To hear a draft, use Get a test call.")
    issues = eng.problems(row.flow)
    if issues:
        raise product_error(400, "not_ready", "Fix this first: " + issues[0])
    if ct.normalize(number) in await ct.blocked_set(ctx.session, ctx.workspace.id):
        raise product_error(400, "blocked_number", "That number is on your do-not-call list.")
    if await billing.limit_reached(ctx.session, ctx.workspace.live_org_id):
        raise product_error(400, "limit_reached", "You've reached your monthly spending limit, so calls are paused.")
    cfg, num = await ivr_mod.caller_number(ctx.session, ctx.workspace, row)
    if cfg is None:
        raise product_error(400, "no_number", "You need a phone number to call from. Get one in Phone Numbers first.")
    await rate_limit.enforce(f"ivrdial:{ctx.workspace.id}", 120, 3600, "That's a lot of calls in a row. Please wait a few minutes.")
    d = ProductIvrDialModel(public_id=new_public_id("dial"), workspace_id=ctx.workspace.id, ivr_id=row.id, created_by=ctx.user.id, to_number=number, from_number=num.address,
                            name=(body.name or "").strip() or None, status="calling", started_at=datetime.now(UTC))
    ctx.session.add(d)
    await ctx.session.flush()
    base, _ = await get_backend_endpoints()
    try:
        await ivr_mod.dial_out(cfg, num.address, number, ivr_mod.start_url(base, row.public_id, cfg.id, num.id, 0, d.id), extra={
            "ring_url": ivr_mod.dial_event_url(base, d.public_id, "ring"), "ring_method": "POST",
            "hangup_url": ivr_mod.dial_event_url(base, d.public_id, "hangup"), "hangup_method": "POST", "ring_timeout": RING_SECONDS})
    except Exception as e:  # noqa: BLE001
        detail = str(getattr(e, "detail", None) or e)
        logger.warning(f"IVR manual call failed: {detail}")
        d.status, d.ended_at = "failed", datetime.now(UTC)
        d.reason = ivr_mod.why_not_connected("failed", detail)[:300]
    await audit.record(ctx.session, ctx.workspace.id, ctx.user.id, "ivr.manual_call", row.public_id, {"to_last4": number[-4:]})
    await ctx.session.commit()
    return _dial_out(d)


@router.get("/dials/recent")
async def recent_dials(ctx: Ctx = Depends(get_ctx)):
    rows = (await ctx.session.scalars(select(ProductIvrDialModel).where(ProductIvrDialModel.workspace_id == ctx.workspace.id).order_by(ProductIvrDialModel.id.desc()).limit(8))).all()
    return [_dial_out(d) for d in rows]


@router.get("/dials/{dial_id}")
async def dial_status(dial_id: str, ctx: Ctx = Depends(get_ctx)):
    d = await ctx.session.scalar(select(ProductIvrDialModel).where(ProductIvrDialModel.public_id == dial_id, ProductIvrDialModel.workspace_id == ctx.workspace.id))
    if d is None:
        raise product_error(404, "dial_not_found", "We couldn't find that call.")
    now = datetime.now(UTC)
    started = d.started_at if d.started_at is None or d.started_at.tzinfo else d.started_at.replace(tzinfo=UTC)
    if d.status in ("calling", "ringing") and started and now - started > STUCK_AFTER:  # the network never reported back
        d.status, d.ended_at, d.reason = "no_answer", now, "Nobody picked up, or the phone network didn't report back. Try again."
    elif d.status == "answered" and d.call_uuid:  # the menu's own call record knows when the line dropped
        call = await ctx.session.scalar(select(ProductIvrCallModel).where(ProductIvrCallModel.call_uuid == d.call_uuid))
        if call is not None and call.ended_at is not None:
            d.status, d.ended_at, d.seconds = "ended", call.ended_at, int(call.seconds or 0) or int((call.ended_at - (d.answered_at or call.ended_at)).total_seconds() if call.ended_at.tzinfo and d.answered_at and d.answered_at.tzinfo else 0)
            d.reason = "The call ended."
    await ctx.session.commit()
    return _dial_out(d)


@public.post("/plivo/dial/{dial_pid}/{kind}")
async def dial_event(dial_pid: str, kind: str, request: Request, sig: str = "", session: AsyncSession = Depends(get_session)):
    """The phone network reports a hand-dialled call: it is ringing, or it ended (and how)."""
    if kind not in ("ring", "hangup") or not ivr_mod.dial_sig_ok(dial_pid, kind, sig):
        return Response(status_code=403)
    d = await session.scalar(select(ProductIvrDialModel).where(ProductIvrDialModel.public_id == dial_pid))
    if d is None:
        return Response(status_code=404)
    form = dict(await request.form())
    now = datetime.now(UTC)
    if kind == "ring":
        if d.status == "calling":
            d.status, d.ringing_at = "ringing", now
    elif d.status not in ("ended", "no_answer", "busy", "failed", "cancelled"):
        st = str(form.get("CallStatus") or "").lower()
        cause = str(form.get("HangupCauseName") or form.get("HangupCause") or "")
        length = str(form.get("Duration") or "")
        if d.answered_at is not None or st == "completed" and length.isdigit() and int(length) > 0:
            d.status, d.reason = "ended", "The call ended."
            d.seconds = int(length) if length.isdigit() else d.seconds
        else:
            d.status = {"busy": "busy", "no-answer": "no_answer", "timeout": "no_answer", "cancel": "cancelled", "canceled": "cancelled"}.get(st, "failed")
            d.reason = ivr_mod.why_not_connected(st, cause)[:300]
        d.ended_at = now
    await session.commit()
    return Response(content="OK")


# ---------------- Plivo callbacks (signed) ----------------
def _xml(body: str) -> Response:
    return Response(content=body, media_type="application/xml")


@public.get("/audio/{name}")
async def play_audio(name: str, session: AsyncSession = Depends(get_session)):
    """Plivo fetches a recording here while a call is playing it. The address carries a long random id and nothing else."""
    rid = name[:-4] if name.endswith(".wav") else name
    row = await session.scalar(select(ProductIvrAudioModel).where(ProductIvrAudioModel.public_id == rid))
    if row is None:
        return Response(status_code=404)
    return Response(content=row.data, media_type="audio/wav", headers={"Cache-Control": "public, max-age=3600"})


@public.post("/plivo/{pid}/step")
async def plivo_step(pid: str, request: Request, k: str, node: str = "", tries: int = 0, sig: str = "", session: AsyncSession = Depends(get_session)):
    """Every step after the first. Plivo posts here when the caller answers, says nothing, or a transfer or recording finishes."""
    from api.utils.common import get_backend_endpoints

    if not ivr_mod.sig_ok(pid, k, node, tries, sig):
        logger.warning(f"IVR step with a bad signature for {pid}")
        return _xml(ivr_mod.say_and_hangup("Sorry, something went wrong. Goodbye."))
    form = dict(await request.form())
    uuid = str(form.get("CallUUID") or "")
    ivr = await session.scalar(select(ProductIvrModel).where(ProductIvrModel.public_id == pid))
    call = await session.scalar(select(ProductIvrCallModel).where(ProductIvrCallModel.call_uuid == uuid)) if uuid else None
    if ivr is None or call is None:
        return _xml(ivr_mod.say_and_hangup("Sorry, something went wrong. Goodbye."))
    base, _ = await get_backend_endpoints()
    if k == "agent":
        return await _hand_to_agent(session, ivr, call, node, form, request)
    st, body = await ivr_mod.carry_on(session, ivr, call, k, node, tries, form, base)
    return _xml(body)


@public.post("/plivo/{pid}/start")
async def plivo_start(pid: str, request: Request, cfg: int, num: int, ct: int = 0, dl: int = 0, sig: str = "", session: AsyncSession = Depends(get_session)):
    """An outgoing call (a test call, or one of a campaign) was answered: begin the menu for the person who was rung."""
    from api.db.product_models import ProductWorkspaceModel
    from api.utils.common import get_backend_endpoints

    if not ivr_mod.start_sig_ok(pid, cfg, num, sig, ct, dl):
        logger.warning(f"IVR test start with a bad signature for {pid}")
        return _xml(ivr_mod.say_and_hangup("Sorry, something went wrong. Goodbye."))
    form = dict(await request.form())
    ivr = await session.scalar(select(ProductIvrModel).where(ProductIvrModel.public_id == pid))
    ws = await session.get(ProductWorkspaceModel, ivr.workspace_id) if ivr else None
    if ivr is None or ws is None or not form.get("CallUUID"):
        return _xml(ivr_mod.say_and_hangup("Sorry, something went wrong. Goodbye."))
    if str(form.get("Event") or "").lower() == "hangup" or str(form.get("CallStatus") or "").lower() in ("completed", "busy", "failed", "no-answer", "timeout", "cancel", "canceled"):
        # With no hangup address of its own the phone network reports the end of the call here. It is not a new call, and not an answer.
        return await _ended(session, str(form["CallUUID"]), form)
    base, _ = await get_backend_endpoints()
    extra: dict = {}
    if dl:  # a call placed by hand from the Try it panel: it is a real call on the live menu, and the panel is told it was answered
        dial = await session.get(ProductIvrDialModel, dl)
        if dial is not None and dial.ivr_id == ivr.id:
            dial.status, dial.call_uuid, dial.answered_at = "answered", str(form["CallUUID"]), datetime.now(UTC)
            dial.reason = None
            extra = {"_dial": "manual", **({"name": dial.name} if dial.name else {})}
            await session.commit()
    if ct:
        from api.product import ivr_campaigns

        extra = await ivr_campaigns.answered(session, ct, ivr.id, str(form["CallUUID"]))
    body = await ivr_mod.begin(session, ivr, org_id=ws.live_org_id, number_id=num, config_id=cfg, call_uuid=str(form["CallUUID"]),
                               from_number=str(form.get("To") or ""), to_number=str(form.get("From") or ""), base=base, test=not ct and not dl, extra_vars=extra)
    return _xml(body)


async def _ended(session, call_uuid: str, form: dict) -> Response:
    call = await session.scalar(select(ProductIvrCallModel).where(ProductIvrCallModel.call_uuid == call_uuid))
    if call is not None and call.ended_at is None and call.outcome != "agent":
        call.ended_at = datetime.now(UTC)
        length = str(form.get("Duration") or "")
        if length.isdigit() and int(length) > 0:
            call.seconds = int(length)
        await session.commit()
    return _xml('<?xml version="1.0" encoding="UTF-8"?><Response/>')


async def _hand_to_agent(session, ivr: ProductIvrModel, call: ProductIvrCallModel, node: str, form: dict, request: Request) -> Response:
    """The menu passes the call to an AI voice agent: it becomes a normal agent call (same pipeline, recording, summary and billing)."""
    from api.db import db_client
    from api.routes.telephony import _create_inbound_workflow_run
    from api.services.telephony.factory import get_telephony_provider_by_id
    from api.services.telephony.providers.plivo.provider import PlivoProvider
    from api.services.campaign.rate_limiter import rate_limiter
    from api.services.quota_service import check_dograh_quota_by_user_id
    from api.utils.common import get_backend_endpoints

    s = ivr_mod.settings_of(ivr)
    sorry = lambda: _xml(ivr_mod.say_and_hangup("Sorry, we can't connect you right now. Goodbye.", s))  # noqa: E731
    n = ivr.flow["nodes"].get(node) or {}
    agent_pid = n.get("agent_id")
    wid = await ivr_mod.agent_workflow(session, ivr, agent_pid) if agent_pid else None
    if not wid or not call.config_id:
        return sorry()
    workflow = await db_client.get_workflow_by_id(wid)
    if workflow is None:
        return sorry()
    user_id = workflow.user_id
    if not (await check_dograh_quota_by_user_id(user_id, workflow_id=wid)).has_quota:
        return _xml(ivr_mod.say_and_hangup("Sorry, we can't take your call right now. Goodbye.", s))
    org_id = workflow.organization_id
    slot = await rate_limiter.try_acquire_concurrent_slot(org_id, wid, await _org_limit(org_id), await _wf_limit(wid))
    if not slot:
        return sorry()
    normalized = PlivoProvider.parse_inbound_webhook(form)
    run_id = await _create_inbound_workflow_run(wid, user_id, "plivo", normalized, telephony_configuration_id=call.config_id, from_phone_number_id=call.number_id,
                                                extra_context={"ivr": ivr.public_id, "ivr_call": call.id})
    await rate_limiter.store_workflow_slot_mapping(run_id, org_id, wid, slot)
    call.run_id, call.outcome, call.last_at = run_id, "agent", datetime.now(UTC)
    await session.commit()
    backend, wss = await get_backend_endpoints()
    provider = await get_telephony_provider_by_id(call.config_id, call.org_id)
    return await provider.start_inbound_stream(websocket_url=f"{wss}/api/v1/telephony/ws/{wid}/{user_id}/{run_id}", workflow_run_id=run_id, normalized_data=normalized, backend_endpoint=backend)


async def _org_limit(org_id: int):
    from api.services.campaign.campaign_call_dispatcher import campaign_call_dispatcher

    return await campaign_call_dispatcher.get_org_concurrent_limit(org_id)


async def _wf_limit(wid: int):
    from api.services.campaign.campaign_call_dispatcher import campaign_call_dispatcher

    return await campaign_call_dispatcher.get_workflow_concurrent_limit(wid)
