"""Swarvo IVR on the phone network (Plivo): answering a call with the menu, carrying it step by step, handing it to an AI agent, and billing it.

State lives in the database (one row per call), and every callback address is signed, so Plivo can call any worker and nobody else can forge a step.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from sqlalchemy import select

from api.constants import OSS_JWT_SECRET
from api.db.product_models import ProductAgentModel, ProductBillingSettingsModel, ProductIvrCallModel, ProductIvrModel, ProductWorkspaceModel
from api.product import hours as hours_mod
from api.product import ivr_engine as eng

log = logging.getLogger(__name__)

# Voices Plivo can speak with. Polly voices cover Indian English and Hindi, and the common English voices.
_POLLY = [
    {"id": "Polly.Aditi", "label": "Aditi (woman, Indian English / Hindi)", "languages": ["en-IN", "hi-IN"]},
    {"id": "Polly.Kajal", "label": "Kajal (woman, Indian English / Hindi)", "languages": ["en-IN", "hi-IN"]},
    {"id": "Polly.Raveena", "label": "Raveena (woman, Indian English)", "languages": ["en-IN"]},
    {"id": "Polly.Joanna", "label": "Joanna (woman, US English)", "languages": ["en-US"]},
    {"id": "Polly.Salli", "label": "Salli (woman, US English)", "languages": ["en-US"]},
    {"id": "Polly.Kendra", "label": "Kendra (woman, US English)", "languages": ["en-US"]},
    {"id": "Polly.Kimberly", "label": "Kimberly (woman, US English)", "languages": ["en-US"]},
    {"id": "Polly.Ivy", "label": "Ivy (girl, US English)", "languages": ["en-US"]},
    {"id": "Polly.Matthew", "label": "Matthew (man, US English)", "languages": ["en-US"]},
    {"id": "Polly.Joey", "label": "Joey (man, US English)", "languages": ["en-US"]},
    {"id": "Polly.Justin", "label": "Justin (boy, US English)", "languages": ["en-US"]},
    {"id": "Polly.Amy", "label": "Amy (woman, UK English)", "languages": ["en-GB"]},
    {"id": "Polly.Emma", "label": "Emma (woman, UK English)", "languages": ["en-GB"]},
    {"id": "Polly.Brian", "label": "Brian (man, UK English)", "languages": ["en-GB"]},
    {"id": "Polly.Nicole", "label": "Nicole (woman, Australian English)", "languages": ["en-AU"]},
    {"id": "Polly.Russell", "label": "Russell (man, Australian English)", "languages": ["en-AU"]},
]
ENGLISH = ("en-IN", "en-US", "en-GB", "en-AU")
# Every English voice can read an English menu in any region (in its own accent); Hindi needs Aditi or Kajal.
# "native" is what the voice really speaks: the phone network is asked for that, while the menu's language still guides listening.
VOICES = [{**v, "native": v["languages"], "languages": sorted({*v["languages"], *(ENGLISH if any(x.startswith("en-") for x in v["languages"]) else ())}, key=lambda x: (x not in v["languages"], x))} for v in _POLLY]


def speak_language(voice: str, language: str) -> str:
    native = next((v["native"] for v in VOICES if v["id"] == voice), [language])
    return language if language in native else native[0]
LANGUAGES = {"en-IN": "English (India)", "hi-IN": "Hindi", "en-US": "English (US)", "en-GB": "English (UK)", "en-AU": "English (Australia)"}
DEFAULT_SETTINGS = {"voice": "Polly.Aditi", "language": "en-IN", "speed": 100, "volume": 0, "pulse": 60, "hours": None, "max_seconds": None, "outbound_number": None, "ab": None, "paused_message": "Sorry, this line isn't taking calls right now. Please try again later."}
AB_GOALS = {"transferred": "Reached a person", "agent": "Reached the AI agent", "voicemail": "Left a message", "hangup": "Listened to the end"}
LIVE_FOR = timedelta(seconds=90)  # a call with no step for this long is over; it is billed then


def rate_per_minute(pulse: int) -> float:
    """Price of one IVR minute: ₹1 a minute when billed every 60 seconds, ₹0.50 for each 30 seconds (also ₹1 a minute)."""
    if pulse == 30:
        return float(os.getenv("PRODUCT_IVR_RATE_30", "1.0"))
    return float(os.getenv("PRODUCT_IVR_RATE_60", "1.0"))


async def rate_for(session, ws: ProductWorkspaceModel, pulse: int) -> float:
    """What this workspace pays for an IVR minute: the platform owner's price for the account that pays (the main account, for a sub-account on a shared wallet), else the standard price."""
    payer = ws
    if ws.billing_mode == "shared" and ws.parent_workspace_id:
        payer = await session.get(ProductWorkspaceModel, ws.parent_workspace_id) or ws
    owner = await session.get(ProductBillingSettingsModel, payer.id)
    if owner is not None:
        own = owner.ivr_rate_30 if pulse == 30 else owner.ivr_rate
        if own is not None and own >= 0:
            return float(own)
    return rate_per_minute(pulse)


def settings_of(ivr: ProductIvrModel) -> dict:
    s = {**DEFAULT_SETTINGS, **(ivr.settings or {})}
    s["pulse"] = 30 if int(s.get("pulse") or 60) == 30 else 60
    return s


def clean_settings(raw: dict, current: dict) -> dict:
    s = {**current}
    if "voice" in raw:
        if raw["voice"] not in {v["id"] for v in VOICES}:
            raise eng.FlowError("Choose one of the listed voices.")
        s["voice"] = raw["voice"]
    if "language" in raw:
        if raw["language"] not in LANGUAGES:
            raise eng.FlowError("Choose one of the listed languages.")
        s["language"] = raw["language"]
    if "speed" in raw:
        if not isinstance(raw["speed"], int) or not 70 <= raw["speed"] <= 130:
            raise eng.FlowError("Speaking speed is between 70% and 130%.")
        s["speed"] = raw["speed"]
    if "volume" in raw:
        if not isinstance(raw["volume"], int) or not -6 <= raw["volume"] <= 6:
            raise eng.FlowError("Volume is between -6 and +6.")
        s["volume"] = raw["volume"]
    if "pulse" in raw:
        if int(raw["pulse"]) not in (30, 60):
            raise eng.FlowError("Billing is either every 30 seconds or every 60 seconds.")
        s["pulse"] = int(raw["pulse"])
    if "max_seconds" in raw:
        v = raw["max_seconds"]
        if v is not None and (not isinstance(v, int) or not 10 <= v <= 14400):
            raise eng.FlowError("Cut the call after between 10 seconds and 4 hours, or leave it empty for no limit.")
        s["max_seconds"] = v
    if "hours" in raw:
        s["hours"] = hours_mod.validate_hours(raw["hours"]) if raw["hours"] else None
    if "outbound_number" in raw:  # the number this menu rings people from (test calls and campaigns); the router checks it is the account's own
        v = raw["outbound_number"]
        s["outbound_number"] = str(v)[:40] if v else None
    if "ab" in raw:  # an A/B test: part of the calls go to another menu, and one result is counted
        v = raw["ab"]
        if not v:
            s["ab"] = None
        else:
            goal, pct = v.get("goal"), v.get("percent")
            if goal not in AB_GOALS or not isinstance(pct, int) or not 1 <= pct <= 99 or not str(v.get("with") or ""):
                raise eng.FlowError("Choose the other menu, what share of calls it gets (1 to 99%), and the result to count.")
            same = (current.get("ab") or {})
            s["ab"] = {"with": str(v["with"])[:40], "percent": pct, "goal": goal,
                       "since": same["since"] if same.get("with") == v["with"] and same.get("goal") == goal and "since" in same else datetime.now(UTC).isoformat(timespec="seconds")}
    if "paused_message" in raw:
        s["paused_message"] = str(raw["paused_message"] or "")[:200] or DEFAULT_SETTINGS["paused_message"]
    # a voice that can't speak the language would mispronounce everything: pick one that can
    langs = {v["id"]: v["languages"] for v in VOICES}
    if s.get("language") not in langs.get(s.get("voice"), []):
        s["voice"] = next((v["id"] for v in VOICES if s.get("language") in v["languages"]), s.get("voice"))
    return s


def seconds_billed(seconds: float, pulse: int) -> float:
    """Minutes charged: every started 30 (or 60) second block counts in full. A call that never got a step is free."""
    if seconds <= 0:
        return 0.0
    blocks = -(-int(seconds) // pulse)
    return blocks * pulse / 60


# ---------------- signed callbacks ----------------
def _sig(pid: str, kind: str, node: str, tries: int) -> str:
    return hmac.new(OSS_JWT_SECRET.encode(), f"ivr|{pid}|{kind}|{node}|{tries}".encode(), hashlib.sha256).hexdigest()[:24]


def sig_ok(pid: str, kind: str, node: str, tries: int, sig: str) -> bool:
    return hmac.compare_digest(_sig(pid, kind, node, tries), sig or "")


def make_url(base: str, pid: str):
    def url(kind: str, node: str, tries: int) -> str:
        q = urlencode({"k": kind, "node": node, "tries": tries, "sig": _sig(pid, kind, node, tries)})
        return f"{base}/api/v1/ivr/plivo/{pid}/step?{q}"

    return url


def open_checker(settings: dict, now: datetime | None = None):
    now = now or datetime.now(UTC)
    return lambda hrs: hours_mod.is_open(hrs, now)


def seconds_left(call: ProductIvrCallModel, settings: dict, now: datetime | None = None) -> int | None:
    """How long this call may still last under the menu's time limit (None = no limit)."""
    limit = settings.get("max_seconds")
    if not limit:
        return None
    now = now or datetime.now(UTC)
    started = call.started_at if call.started_at.tzinfo else call.started_at.replace(tzinfo=UTC)
    return int(limit - (now - started).total_seconds())


TIME_UP = "We've reached the time limit for this call. Thank you for calling. Goodbye."


def audio_address(base: str, rid: str) -> str:
    """Where Plivo fetches a recording from. The id is long and random, so only a call that plays it can know the address."""
    return f"{base}/api/v1/ivr/audio/{rid}.wav"


def xml(step: eng.Step, settings: dict, base: str, pid: str, caller_id: str = "", left: int | None = None) -> str:
    return '<?xml version="1.0" encoding="UTF-8"?>' + eng.to_xml(step, voice=settings["voice"], language=settings["language"], url=make_url(base, pid), caller_id=caller_id, left=left,
                                                                    speak_language=speak_language(settings["voice"], settings["language"]),
                                                                    audio_url=lambda rid: audio_address(base, rid), pro=eng.prosody(settings.get("speed", 100), settings.get("volume", 0)))


def say_and_hangup(text: str, settings: dict | None = None) -> str:
    s = {**DEFAULT_SETTINGS, **(settings or {})}
    return '<?xml version="1.0" encoding="UTF-8"?>' + eng.to_xml(eng.Step(say=[text], then={"kind": "hangup"}), voice=s["voice"], language=s["language"], url=lambda *_: "")


# ---------------- a call's life ----------------
def _start_node(config_id: int, number_id: int, contact_id: int) -> str:
    return f"{config_id}:{number_id}" + (f":{contact_id}" if contact_id else "")


def start_url(base: str, pid: str, config_id: int, number_id: int, contact_id: int = 0) -> str:
    """The address Plivo asks for the first step when an outgoing call is answered. The ids it carries (and the campaign contact, if any) are part of the signature."""
    q = urlencode({"cfg": config_id, "num": number_id, **({"ct": contact_id} if contact_id else {}), "sig": _sig(pid, "start", _start_node(config_id, number_id, contact_id), 0)})
    return f"{base}/api/v1/ivr/plivo/{pid}/start?{q}"


def start_sig_ok(pid: str, config_id: int, number_id: int, sig: str, contact_id: int = 0) -> bool:
    return sig_ok(pid, "start", _start_node(config_id, number_id, contact_id), 0, sig)


async def caller_number(session, ws: ProductWorkspaceModel, ivr: ProductIvrModel, prefer: str | None = None):
    """The workspace's own Plivo number an outgoing call is placed from: the one asked for, else the one chosen in the menu's settings,
    else the one this menu answers, else any. (configuration, number row), or (None, None)."""
    from api.product.ids import encode_id
    from api.db.models import TelephonyConfigurationModel, TelephonyPhoneNumberModel

    rows = (await session.execute(
        select(TelephonyPhoneNumberModel, TelephonyConfigurationModel)
        .join(TelephonyConfigurationModel, TelephonyConfigurationModel.id == TelephonyPhoneNumberModel.telephony_configuration_id)
        .where(TelephonyPhoneNumberModel.organization_id == ws.live_org_id, TelephonyPhoneNumberModel.is_active.is_(True), TelephonyConfigurationModel.provider == "plivo")
        .order_by(TelephonyPhoneNumberModel.id))).all()
    for want in (prefer, settings_of(ivr).get("outbound_number")):
        for row, cfg in rows:
            if want and encode_id("num", row.id) == want:
                return cfg, row
    for row, cfg in rows:
        if (row.extra_metadata or {}).get("ivr_id") == ivr.public_id:
            return cfg, row
    return (rows[0][1], rows[0][0]) if rows else (None, None)


async def dial_out(config, from_number: str, to_number: str, answer_url: str) -> None:
    """Place a call with Plivo that asks `answer_url` what to do when answered (a seam for tests)."""
    from api.services.telephony.factory import get_telephony_provider_by_id

    provider = await get_telephony_provider_by_id(config.id, config.organization_id)
    if not getattr(provider, "from_numbers", None):
        provider.from_numbers = [from_number]
    await provider.initiate_call(to_number=to_number, webhook_url=answer_url, workflow_run_id=None, from_number=from_number)


async def ab_pick(session, ivr: ProductIvrModel) -> ProductIvrModel:
    """With an A/B test running, some calls play the other menu instead (only if that menu is live and the account's own)."""
    import random

    ab = settings_of(ivr).get("ab")
    if not ab or random.random() * 100 >= int(ab.get("percent") or 0):
        return ivr
    other = await session.scalar(select(ProductIvrModel).where(ProductIvrModel.public_id == ab.get("with"), ProductIvrModel.workspace_id == ivr.workspace_id))
    return other if other is not None and other.status == "live" and other.id != ivr.id else ivr


async def begin(session, ivr: ProductIvrModel, *, org_id: int, number_id: int | None, config_id: int | None, call_uuid: str, from_number: str, to_number: str, base: str, test: bool = False, extra_vars: dict | None = None) -> str:
    """A call arrived on a number that points at this IVR (or a test call to the owner). Returns the XML for the first step."""
    s = settings_of(ivr)
    if ivr.status != "live" and not test:  # a test call may try a menu that is still a draft
        return say_and_hangup(s["paused_message"], s)
    if not test:
        ivr = await ab_pick(session, ivr)
    flow, pid, ivr_pk, ws_id = ivr.flow, ivr.public_id, ivr.id, ivr.workspace_id  # read now: a commit expires loaded values on the platform's sessions
    call = await session.scalar(select(ProductIvrCallModel).where(ProductIvrCallModel.call_uuid == call_uuid))
    if call is None:
        call = ProductIvrCallModel(ivr_id=ivr_pk, workspace_id=ws_id, org_id=org_id, number_id=number_id, config_id=config_id, call_uuid=call_uuid,
                                   from_number=from_number, to_number=to_number, trail=[], vars={**(extra_vars or {}), "caller": "".join(c for c in from_number if c.isdigit())[-10:], **({"_test": "yes"} if test else {})})
        session.add(call)
    st = eng.step(flow, flow["start"], vars=call.vars, is_open=open_checker(s), hours=s.get("hours"))
    _log(call, st, "start")
    await session.commit()
    return xml(st, s, base, pid, caller_id=to_number, left=s.get("max_seconds"))


def _log(call: ProductIvrCallModel, st: eng.Step, event: str, **extra) -> None:
    call.trail = [*(call.trail or []), *({"at": datetime.now(UTC).isoformat(timespec="seconds"), "node": n, "event": event if i == 0 else "next", **(extra if i == 0 else {})} for i, n in enumerate(st.trail))][-80:]
    call.last_at = datetime.now(UTC)
    kind = st.then.get("kind")
    call.outcome = {"dial": "transferred", "agent": "agent", "record": "voicemail", "hangup": "hangup"}.get(kind, "menu")


async def carry_on(session, ivr: ProductIvrModel, call: ProductIvrCallModel, kind: str, node: str, tries: int, form: dict, base: str) -> tuple[eng.Step, str]:
    """The caller answered (or the phone network reported back). Returns the next Step and its XML."""
    s = settings_of(ivr)
    flow, nodes, pid, to_num = ivr.flow, ivr.flow["nodes"], ivr.public_id, call.to_number
    left = seconds_left(call, s)
    if left is not None and left <= 0 and kind != "agent":  # the time limit is up: say so and hang up, whatever the caller was doing
        st = eng.Step(say=[TIME_UP], then={"kind": "hangup"}, trail=[node] if node in nodes else [])
        _log(call, st, "time_limit")
        call.outcome = "time_limit"
        await session.commit()
        return st, xml(st, s, base, pid, caller_id=to_num)
    common = dict(is_open=open_checker(s), hours=s.get("hours"))
    vars_ = dict(call.vars or {})
    n = nodes.get(node)
    if n is None:
        st = eng.Step(say=[eng.DEFAULT_GOODBYE])
    elif kind == "input":
        digits, speech = str(form.get("Digits") or ""), str(form.get("Speech") or "")
        st = eng.answer(flow, node, digits=digits, speech=speech, tries=tries, vars=vars_, **common)
        if n["type"] == "collect" and digits:
            vars_[n["var"]] = "".join(c for c in digits if c.isdigit())[:20]
            call.vars = vars_
        _log(call, st, "input", digits=("*" * len(digits)) if n["type"] == "collect" else digits, speech=speech[:80])
    elif kind == "noinput":
        st = eng.answer(flow, node, tries=tries, vars=vars_, **common)
        _log(call, st, "no_input")
    elif kind == "dial":
        status = str(form.get("DialStatus") or form.get("DialBLegStatus") or "").lower()
        st = eng.after_dial(flow, node, status, vars=vars_, **common)
        _log(call, st, "dial_" + (status or "ended"))
    elif kind == "record":
        call.voicemail_url = str(form.get("RecordUrl") or form.get("RecordingUrl") or "")[:500] or None
        st = eng.after_record(flow, node, vars=vars_, **common)
        _log(call, st, "voicemail")
        call.outcome = "voicemail"
    else:
        st = eng.Step(say=[eng.DEFAULT_GOODBYE])
    await session.commit()
    return st, xml(st, s, base, pid, caller_id=to_num, left=left)


def duration_seconds(call: ProductIvrCallModel) -> int:
    """How long the IVR carried this call: from the first step to the last one we heard of (plus the few seconds before the caller hung up)."""
    if call.seconds:
        return call.seconds
    end = call.last_at or call.started_at
    start = call.started_at
    if end is None or start is None:
        return 0
    return max(1, int((end - start).total_seconds()) + 3)


async def charge_calls(session, wallet, now: datetime | None = None, limit: int = 200) -> int:
    """Bill finished IVR calls (no step for 90 seconds, or handed to an AI agent) to the Live wallet, once each."""
    now = now or datetime.now(UTC)
    rows = (await session.scalars(select(ProductIvrCallModel).where(ProductIvrCallModel.billed.is_(False), ProductIvrCallModel.last_at < now - LIVE_FOR).order_by(ProductIvrCallModel.id).limit(limit))).all()
    done = 0
    for c in rows:
        if c.outcome == "transferred" and c.last_at > now - timedelta(hours=3):
            continue  # still talking to the transfer number; the call's end is reported when it finishes
        ivr = await session.get(ProductIvrModel, c.ivr_id)
        ws = await session.get(ProductWorkspaceModel, c.workspace_id)
        if ivr is None or ws is None:
            c.billed = True
            continue
        owner = await session.get(ProductBillingSettingsModel, c.workspace_id)
        pulse = owner.ivr_pulse if owner is not None and owner.ivr_pulse in (30, 60) else settings_of(ivr)["pulse"]
        c.seconds = duration_seconds(c)
        minutes = seconds_billed(c.seconds, pulse)
        rate = await rate_for(session, ws, pulse)
        try:
            amount = await wallet.charge(ws.live_org_id, minutes, rate, f"Swarvo IVR call {c.id} ({pulse}s billing)", f"ivr:{c.id}") if minutes else 0.0
        except Exception as e:  # noqa: BLE001 - one call that can't be charged must not stop the rest; it is tried again next time
            log.warning("IVR call %s could not be charged: %s", c.id, e)
            continue
        c.minutes, c.amount, c.billed = minutes, amount, True
        done += 1
    await session.commit()
    return done


async def agent_workflow(session, ivr: ProductIvrModel, agent_public_id: str) -> int | None:
    a = await session.scalar(select(ProductAgentModel).where(ProductAgentModel.public_id == agent_public_id, ProductAgentModel.workspace_id == ivr.workspace_id))
    return a.live_workflow_id if a else None
