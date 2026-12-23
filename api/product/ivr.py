"""Swarvo IVR on the phone network (Plivo): answering a call with the menu, carrying it step by step, handing it to an AI agent, and billing it.

State lives in the database (one row per call), and every callback address is signed, so Plivo can call any worker and nobody else can forge a step.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from sqlalchemy import select

from api.constants import OSS_JWT_SECRET
from api.db.models import OrganizationModel
from api.db.product_models import ProductAgentModel, ProductBillingSettingsModel, ProductIvrCallModel, ProductIvrModel, ProductWorkspaceModel
from api.product import hours as hours_mod
from api.product import ivr_engine as eng
from api.services.billing.wallet_service import wholesale_price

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
DEFAULT_SETTINGS = {"voice": "Polly.Aditi", "language": "en-IN", "speed": 100, "volume": 0, "pulse": 60, "hours": None, "max_seconds": None, "hard_cut_seconds": None, "input_wait": 10, "no_retry": False, "outbound_number": None, "ab": None, "paused_message": "Sorry, this line isn't taking calls right now. Please try again later."}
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
    from api.product import rates
    from api.product.resellers import slab_rate

    steps, payer = await rates.company_slabs(session, ws, "ivr")
    if steps:  # a company's own IVR price steps, by wallet balance; the cheapest step reached is kept
        payer_org = await session.get(OrganizationModel, payer.live_org_id)
        now = slab_rate(steps, float(payer_org.balance or 0.0) if payer_org is not None else 0.0, pulse)
        if owner is not None:
            rate = min(now, owner.ivr_locked_rate) if owner.ivr_locked_rate else now
            if not owner.ivr_locked_rate or rate < owner.ivr_locked_rate:
                owner.ivr_locked_rate = rate
            return rate
        return now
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
    if "hard_cut_seconds" in raw:  # the phone line is cut with no goodbye at this point (a voicemail being recorded is kept)
        v = raw["hard_cut_seconds"]
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 5 <= v <= 14400):
            raise eng.FlowError("Hard cut the call after between 5 seconds and 4 hours, or leave it empty to switch it off.")
        s["hard_cut_seconds"] = v
    if "input_wait" in raw:
        v = raw["input_wait"]
        if isinstance(v, bool) or not isinstance(v, int) or not 3 <= v <= 60:
            raise eng.FlowError("Wait for an answer between 3 and 60 seconds.")
        s["input_wait"] = v
    if "no_retry" in raw:
        s["no_retry"] = bool(raw["no_retry"])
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


def _left(call: ProductIvrCallModel, limit, now: datetime | None = None) -> int | None:
    if not limit:
        return None
    now = now or datetime.now(UTC)
    started = call.started_at if call.started_at.tzinfo else call.started_at.replace(tzinfo=UTC)
    return int(limit - (now - started).total_seconds())


def soft_left(call: ProductIvrCallModel, settings: dict, now: datetime | None = None) -> int | None:
    """Seconds until the polite time limit (the goodbye), None = no limit."""
    return _left(call, settings.get("max_seconds"), now)


def hard_left(call: ProductIvrCallModel, settings: dict, now: datetime | None = None) -> int | None:
    """Seconds until the hard cut (the line is dropped with no goodbye), None = switched off."""
    return _left(call, settings.get("hard_cut_seconds"), now)


def seconds_left(call: ProductIvrCallModel, settings: dict, now: datetime | None = None) -> int | None:
    """How long this call may still last under either limit: transfers and recordings never run past it (None = no limit)."""
    a, b = soft_left(call, settings, now), hard_left(call, settings, now)
    return min(x for x in (a, b) if x is not None) if a is not None or b is not None else None


def first_limit(settings: dict) -> int | None:
    """The shortest limit set on the menu, for the first step of a call."""
    xs = [x for x in (settings.get("max_seconds"), settings.get("hard_cut_seconds")) if x]
    return min(xs) if xs else None


TIME_UP = "We've reached the time limit for this call. Thank you for calling. Goodbye."


def audio_address(base: str, rid: str) -> str:
    """Where Plivo fetches a recording from. The id is long and random, so only a call that plays it can know the address."""
    return f"{base}/api/v1/ivr/audio/{rid}.wav"


# Kajal exists only as a Polly neural voice, and menus set to it played as silence on calls. Aditi speaks the same two languages.
PHONE_VOICE = {"Polly.Kajal": "Polly.Aditi"}


def xml(step: eng.Step, settings: dict, base: str, pid: str, caller_id: str = "", left: int | None = None) -> str:
    return '<?xml version="1.0" encoding="UTF-8"?>' + eng.to_xml(step, voice=PHONE_VOICE.get(settings["voice"], settings["voice"]), language=settings["language"], url=make_url(base, pid), caller_id=caller_id, left=left,
                                                                    speak_language=speak_language(settings["voice"], settings["language"]),
                                                                    audio_url=lambda rid: audio_address(base, rid), pro=eng.prosody(settings.get("speed", 100), settings.get("volume", 0)),
                                                                    wait=int(settings.get("input_wait") or 10))


def say_and_hangup(text: str, settings: dict | None = None) -> str:
    s = {**DEFAULT_SETTINGS, **(settings or {})}
    return '<?xml version="1.0" encoding="UTF-8"?>' + eng.to_xml(eng.Step(say=[text], then={"kind": "hangup"}), voice=PHONE_VOICE.get(s["voice"], s["voice"]), language=s["language"], url=lambda *_: "")


# ---------------- a call's life ----------------
def _start_node(config_id: int, number_id: int, contact_id: int, dial_id: int = 0) -> str:
    return f"{config_id}:{number_id}" + (f":{contact_id}" if contact_id else "") + (f":d{dial_id}" if dial_id else "")


def start_url(base: str, pid: str, config_id: int, number_id: int, contact_id: int = 0, dial_id: int = 0) -> str:
    """The address Plivo asks for the first step when an outgoing call is answered. The ids it carries (and the campaign contact, if any) are part of the signature."""
    q = urlencode({"cfg": config_id, "num": number_id, **({"ct": contact_id} if contact_id else {}), **({"dl": dial_id} if dial_id else {}), "sig": _sig(pid, "start", _start_node(config_id, number_id, contact_id, dial_id), 0)})
    return f"{base}/api/v1/ivr/plivo/{pid}/start?{q}"


def start_sig_ok(pid: str, config_id: int, number_id: int, sig: str, contact_id: int = 0, dial_id: int = 0) -> bool:
    return sig_ok(pid, "start", _start_node(config_id, number_id, contact_id, dial_id), 0, sig)


def dial_event_url(base: str, dial_pid: str, kind: str) -> str:
    """Where the phone network reports a hand-dialled call: kind is "ring" or "hangup". Signed, so nobody else can post a result."""
    return f"{base}/api/v1/ivr/plivo/dial/{dial_pid}/{kind}?" + urlencode({"sig": _sig(dial_pid, "dial", kind, 0)})


def dial_sig_ok(dial_pid: str, kind: str, sig: str) -> bool:
    return sig_ok(dial_pid, "dial", kind, 0, sig)


def why_not_connected(status: str, cause: str = "", code: str = "") -> str:
    """The phone network's result, in words a person understands."""
    c = (cause or "").lower()
    st = (status or "").lower()
    if st == "busy" or "busy" in c:
        return "The line was busy. Try again in a little while."
    if st in ("no-answer", "timeout") or "no answer" in c or "no_answer" in c:
        return "Nobody picked up. The phone rang until it timed out."
    if st in ("cancel", "canceled", "cancelled") or "originator cancel" in c:
        return "The call was cancelled before anyone answered."
    if any(k in c for k in ("unallocated", "number not found", "invalid number", "no route", "not in service")):
        return "That number doesn't exist or isn't in service. Check the digits and the country code."
    if "reject" in c or "declin" in c:
        return "The person declined the call (or the phone blocked it)."
    if any(k in c for k in ("out of order", "unreachable", "subscriber absent", "not registered", "switched off")):
        return "The phone is switched off or out of coverage."
    if "blacklist" in c or "dnd" in c or "do not disturb" in c:
        return "The number is on a do-not-disturb list, so the network blocked the call."
    if "caller id" in c or "not authorized" in c or "unauthor" in c:
        return "Your phone provider didn't allow this call. Check the number you call from, and that your provider account can call this country."
    if "insufficient" in c or "balance" in c:
        return "Your phone provider account is out of credit."
    return f"The phone network couldn't connect the call{f' ({cause})' if cause else ''}."


async def caller_number(session, ws: ProductWorkspaceModel, ivr: ProductIvrModel, prefer: str | None = None):
    """The workspace's own Plivo number an outgoing call is placed from: the one asked for, else the one chosen in the menu's settings,
    else the one this menu answers, else any. (configuration, number row), or (None, None)."""
    from api.product.ids import encode_id
    from api.db.models import TelephonyConfigurationModel, TelephonyPhoneNumberModel

    from api.product.subaccounts import dialing_orgs

    orgs = await dialing_orgs(session, ws)
    rows = (await session.execute(
        select(TelephonyPhoneNumberModel, TelephonyConfigurationModel)
        .join(TelephonyConfigurationModel, TelephonyConfigurationModel.id == TelephonyPhoneNumberModel.telephony_configuration_id)
        .where(TelephonyPhoneNumberModel.organization_id.in_(orgs), TelephonyPhoneNumberModel.is_active.is_(True), TelephonyConfigurationModel.provider == "plivo")
        .order_by(TelephonyPhoneNumberModel.id))).all()
    rows = sorted(rows, key=lambda r: orgs.index(r[0].organization_id))  # the account's own numbers come before borrowed ones
    for want in (prefer, settings_of(ivr).get("outbound_number")):
        for row, cfg in rows:
            if want and encode_id("num", row.id) == want:
                return cfg, row
    for row, cfg in rows:
        if (row.extra_metadata or {}).get("ivr_id") == ivr.public_id:
            return cfg, row
    return (rows[0][1], rows[0][0]) if rows else (None, None)


async def dial_out(config, from_number: str, to_number: str, answer_url: str, extra: dict | None = None) -> None:
    """Place a call with Plivo that asks `answer_url` what to do when answered (a seam for tests). `extra` adds Plivo options (ring and hangup reports, ring time)."""
    from api.services.telephony.factory import get_telephony_provider_by_id

    provider = await get_telephony_provider_by_id(config.id, config.organization_id)
    if not getattr(provider, "from_numbers", None):
        provider.from_numbers = [from_number]
    await provider.initiate_call(to_number=to_number, webhook_url=answer_url, workflow_run_id=None, from_number=from_number, **(extra or {}))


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
    from api.product import billing

    owner_ws = await session.get(ProductWorkspaceModel, ivr.workspace_id)
    dry = owner_ws is not None and await billing.company_dry(session, owner_ws)  # the reseller has no money with the platform
    if dry or (ivr.status != "live" and not test):  # a test call may try a menu that is still a draft
        return say_and_hangup(s["paused_message"], s)
    if not test:
        ivr = await ab_pick(session, ivr)
    flow, pid, ivr_pk, ws_id = ivr.flow, ivr.public_id, ivr.id, ivr.workspace_id  # read now: a commit expires loaded values on the platform's sessions
    call = await session.scalar(select(ProductIvrCallModel).where(ProductIvrCallModel.call_uuid == call_uuid))
    if call is None:
        call = ProductIvrCallModel(ivr_id=ivr_pk, workspace_id=ws_id, org_id=org_id, number_id=number_id, config_id=config_id, call_uuid=call_uuid,
                                   from_number=from_number, to_number=to_number, trail=[], vars={**(extra_vars or {}), "caller": "".join(c for c in from_number if c.isdigit())[-10:], **({"_test": "yes"} if test else {})})
        session.add(call)
    fresh = call.id is None  # a repeat of the same call must not start a second timer
    st = eng.step(flow, flow["start"], vars=call.vars, is_open=open_checker(s), hours=s.get("hours"))
    _log(call, st, "start")
    await session.commit()
    if fresh and s.get("max_seconds"):
        await schedule_hard_stop(call_uuid, pid, base, s["max_seconds"])
    if fresh and s.get("hard_cut_seconds"):
        await schedule_hard_stop(call_uuid, pid, base, s["hard_cut_seconds"], hard=True)
    return xml(st, s, base, pid, caller_id=to_number, left=first_limit(s))


async def schedule_hard_stop(call_uuid: str, pid: str, base: str, seconds: int, hard: bool = False) -> None:
    """Queue the hang-up for the moment the call has lasted `seconds`, counted from when it was answered. Never fails the call."""
    try:
        from api.tasks.arq import enqueue_job
        from api.tasks.function_names import FunctionNames

        args = (call_uuid, pid, base, True) if hard else (call_uuid, pid, base)
        await asyncio.wait_for(enqueue_job(FunctionNames.IVR_TIME_LIMIT, *args, defer_by=seconds), timeout=2)  # never hold the caller waiting on the queue
    except Exception as e:  # noqa: BLE001  the next-step check still applies if the queue is down
        log.warning("Could not schedule the IVR time limit for %s: %s", call_uuid, e)


def _log(call: ProductIvrCallModel, st: eng.Step, event: str, **extra) -> None:
    call.trail = [*(call.trail or []), *({"at": datetime.now(UTC).isoformat(timespec="seconds"), "node": n, "event": event if i == 0 else "next", **(extra if i == 0 else {})} for i, n in enumerate(st.trail))][-80:]
    call.last_at = datetime.now(UTC)
    kind = st.then.get("kind")
    call.outcome = {"dial": "transferred", "agent": "agent", "record": "voicemail", "hangup": "hangup"}.get(kind, "menu")


async def carry_on(session, ivr: ProductIvrModel, call: ProductIvrCallModel, kind: str, node: str, tries: int, form: dict, base: str) -> tuple[eng.Step, str]:
    """The caller answered (or the phone network reported back). Returns the next Step and its XML."""
    s = settings_of(ivr)
    flow, nodes, pid, to_num = ivr.flow, ivr.flow["nodes"], ivr.public_id, call.to_number
    if kind == "recorded":  # the phone network reports a finished recording (also when the call was cut mid-message): keep whatever was recorded
        url = str(form.get("RecordUrl") or form.get("RecordingUrl") or "")[:500]
        if url:
            call.voicemail_url = url
            await session.commit()
        return eng.Step(), '<?xml version="1.0" encoding="UTF-8"?><Response/>'
    left = seconds_left(call, s)
    hl, sl = hard_left(call, s), soft_left(call, s)
    if hl is not None and hl <= 0 and kind != "agent":  # the hard cut is due: drop the line with no goodbye
        st = eng.Step(then={"kind": "hangup"}, trail=[node] if node in nodes else [])
        was = call.outcome
        _log(call, st, "hard_cut")
        call.outcome = "voicemail" if was == "voicemail" else "hard_cut"
        await session.commit()
        return st, '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>'
    if sl is not None and sl <= 0 and kind != "agent":  # the time limit is up: say so and hang up, whatever the caller was doing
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
        st = eng.answer(flow, node, digits=digits, speech=speech, tries=99 if s.get("no_retry") else tries, vars=vars_, **common)
        if n["type"] == "collect" and digits:
            vars_[n["var"]] = "".join(c for c in digits if c.isdigit())[:20]
            call.vars = vars_
        _log(call, st, "input", digits=("*" * len(digits)) if n["type"] == "collect" else digits, speech=speech[:80])
    elif kind == "noinput":
        st = eng.answer(flow, node, tries=99 if s.get("no_retry") else tries, vars=vars_, **common)
        if s.get("no_retry") and st.then.get("kind") == "hangup" and not n.get("on_fail") and not n.get("next"):
            st.say = []  # "don't ask again" and nowhere else to go: cut the call now instead of reading an apology first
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


# ---------------- knowing when a call really ended ----------------
_live_cache: dict[int, tuple[float, set[str]]] = {}


async def provider_for(config_id: int | None, org_id: int):
    """The phone provider a call came in on (a seam for tests)."""
    from api.services.telephony.factory import get_telephony_provider_by_id

    return await get_telephony_provider_by_id(config_id, org_id) if config_id else None


async def live_ids(config_id: int | None, org_id: int) -> set[str] | None:
    """The calls the phone provider says are on the line right now (None when it can't be asked). Asked at most once every 2 seconds per line."""
    import time

    if not config_id:
        return None
    hit = _live_cache.get(config_id)
    if hit and time.monotonic() - hit[0] < 2:
        return hit[1]
    try:
        provider = await provider_for(config_id, org_id)
        ids = set(await provider.live_call_ids()) if provider is not None and hasattr(provider, "live_call_ids") else None
    except Exception as e:  # noqa: BLE001 - not knowing is fine: the old "no step for a while" rule still applies
        log.warning("Could not ask the phone provider for live calls: %s", e)
        return None
    if ids is not None:
        _live_cache[config_id] = (time.monotonic(), ids)
    return ids


async def reconcile(session, calls, now: datetime | None = None) -> int:
    """Mark calls the phone provider says are over, with the length it measured (the same number the phone log shows),
    and fetch a voicemail that never reached us. Calls an AI agent took over are left to the agent's own billing."""
    now = now or datetime.now(UTC)
    done = 0
    by_line: dict[tuple, set[str] | None] = {}
    for c in calls:
        if c.ended_at is not None or c.outcome == "agent" or (c.last_at and (now - (c.last_at if c.last_at.tzinfo else c.last_at.replace(tzinfo=UTC))).total_seconds() < 2):
            continue
        key = (c.config_id, c.org_id)
        if key not in by_line:
            by_line[key] = await live_ids(*key)
        live = by_line[key]
        if live is None or c.call_uuid in live:
            continue
        provider = await provider_for(c.config_id, c.org_id)
        rec = await provider.call_record(c.call_uuid) if provider is not None and hasattr(provider, "call_record") else None
        if not rec or rec.get("seconds") is None:
            continue  # the provider's record of the call isn't ready yet: try again on the next sweep
        c.seconds = max(1, int(rec["seconds"])) if rec["seconds"] else duration_seconds(c)
        c.ended_at = rec.get("ended_at") or now
        if c.outcome == "voicemail" and not c.voicemail_url and hasattr(provider, "recording_for"):
            try:
                c.voicemail_url = (await provider.recording_for(c.call_uuid)) or None
            except Exception as e:  # noqa: BLE001
                log.warning("Could not fetch the voicemail of call %s: %s", c.id, e)
        done += 1
    if done:
        await session.commit()
    return done


def is_over(call: ProductIvrCallModel) -> bool:
    return call.ended_at is not None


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
    quiet = (await session.scalars(select(ProductIvrCallModel).where(ProductIvrCallModel.billed.is_(False), ProductIvrCallModel.ended_at.is_(None),
                                                                      ProductIvrCallModel.last_at < now - timedelta(seconds=2)).order_by(ProductIvrCallModel.id).limit(limit))).all()
    await reconcile(session, quiet, now)  # calls the phone provider says are over are billed now, for the length it measured
    rows = (await session.scalars(select(ProductIvrCallModel).where(ProductIvrCallModel.billed.is_(False), (ProductIvrCallModel.ended_at.isnot(None)) | (ProductIvrCallModel.last_at < now - LIVE_FOR)).order_by(ProductIvrCallModel.id).limit(limit))).all()
    done = 0
    for c in rows:
        if c.ended_at is None and c.outcome == "transferred" and c.last_at > now - timedelta(hours=3):
            continue  # still talking to the transfer number; the call's end is reported when it finishes
        ivr = await session.get(ProductIvrModel, c.ivr_id)
        ws = await session.get(ProductWorkspaceModel, c.workspace_id)
        if ivr is None or ws is None:
            c.billed = True
            continue
        owner = await session.get(ProductBillingSettingsModel, c.workspace_id)
        from api.product import rates

        pulse = owner.ivr_pulse if owner is not None and owner.ivr_pulse in (30, 60) else await rates.company_pulse(session, ws, "ivr") or settings_of(ivr)["pulse"]
        c.seconds = duration_seconds(c)
        minutes = seconds_billed(c.seconds, pulse)
        rate = await rate_for(session, ws, pulse)
        try:
            amount = await wallet.charge(ws.live_org_id, minutes, rate, f"Swarvo IVR call {c.id} ({pulse}s billing)", f"ivr:{c.id}") if minutes else 0.0
        except Exception as e:  # noqa: BLE001 - one call that can't be charged must not stop the rest; it is tried again next time
            log.warning("IVR call %s could not be charged: %s", c.id, e)
            continue
        c.minutes, c.amount, c.billed = minutes, amount, True
        if ws.reseller_workspace_id is not None and minutes:  # a company's customer: the company pays us the standard IVR price for the minutes
            try:
                company = await session.get(ProductWorkspaceModel, ws.reseller_workspace_id)
                if company is not None:
                    company_org = await session.get(OrganizationModel, company.live_org_id)
                    own = wholesale_price(company_org, "ivr")  # worked out on the balance before this call
                    cycle = company_org.wholesale_ivr_pulse or pulse
                    await wallet.charge(company.live_org_id, seconds_billed(c.seconds, cycle), rate_per_minute(cycle) if own is None else own, f"IVR wholesale, call {c.id} ({cycle}s billing)", f"ivrw:{c.id}")
                    if own is not None:
                        company_org.wholesale_ivr_rate = own
            except Exception as e:  # noqa: BLE001 - the customer is already billed; a company that can't be debited must not hold the call back
                log.warning("IVR wholesale for call %s could not be charged: %s", c.id, e)
        done += 1
    await session.commit()
    return done


async def agent_workflow(session, ivr: ProductIvrModel, agent_public_id: str) -> int | None:
    a = await session.scalar(select(ProductAgentModel).where(ProductAgentModel.public_id == agent_public_id, ProductAgentModel.workspace_id == ivr.workspace_id))
    return a.live_workflow_id if a else None
