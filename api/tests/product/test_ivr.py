"""Swarvo IVR: the menu engine, the Plivo XML, signed callbacks, billing and the product API."""

from datetime import UTC, datetime, timedelta
from xml.etree import ElementTree as ET

import pytest

from api.product import ivr as ivr_mod
from api.product import ivr_engine as eng
from api.product.ivr_router import _starter

FLOW = eng.clean({"start": "hrs", "nodes": {
    "hrs": {"type": "hours", "open": "main", "closed": "shut"},
    "main": {"type": "menu", "say": "Press 1 for sales, 2 for a person, 3 for your balance.", "options": {"1": "sales", "2": "xfer", "3": "ask"},
             "keywords": {"pricing, price": "sales"}, "retries": 1, "on_fail": "bye"},
    "sales": {"type": "say", "say": "Sales here.", "next": "bye"},
    "xfer": {"type": "transfer", "say": "Connecting you.", "number": "+91 98765-43210", "fail_say": "Nobody is free.", "on_fail": "vm"},
    "ask": {"type": "collect", "say": "Type your account number.", "digits": 4, "var": "acct", "next": "echo"},
    "echo": {"type": "say", "say": "You typed {{acct}}.", "next": "bye"},
    "vm": {"type": "voicemail", "say": "Leave a message.", "seconds": 30, "next": "bye"},
    "shut": {"type": "say", "say": "We are closed.", "next": "vm"},
    "bye": {"type": "hangup", "say": "Goodbye."},
}})


def xml_of(st, **kw):
    url = lambda kind, node, tries: f"https://x.test/step?k={kind}&node={node}&tries={tries}"  # noqa: E731
    return ET.fromstring(eng.to_xml(st, voice="Polly.Aditi", language="en-IN", url=url, **kw))


def test_clean_rejects_what_cannot_work():
    with pytest.raises(eng.FlowError):
        eng.clean({"nodes": {}})
    with pytest.raises(eng.FlowError):
        eng.clean({"start": "a", "nodes": {"a": {"type": "menu", "say": "hi"}}})  # no choices
    with pytest.raises(eng.FlowError):
        eng.clean({"start": "a", "nodes": {"a": {"type": "transfer", "number": "12345"}}})  # no country code
    with pytest.raises(eng.FlowError):
        eng.clean({"start": "a", "nodes": {"a": {"type": "agent"}}})  # no agent chosen
    assert FLOW["nodes"]["xfer"]["number"] == "+919876543210"


def test_open_goes_to_the_menu_and_closed_to_voicemail_path():
    st = eng.step(FLOW, "hrs", is_open=lambda _h: True)
    assert st.then["kind"] == "gather" and st.then["node"] == "main" and st.trail == ["hrs", "main"]
    st = eng.step(FLOW, "hrs", is_open=lambda _h: False)
    assert st.say == ["We are closed."] and st.then["kind"] == "record"


def test_pressing_digits_and_saying_words():
    assert eng.answer(FLOW, "main", digits="1").say == ["Sales here.", "Goodbye."]
    assert eng.answer(FLOW, "main", digits="9", tries=0).then["tries"] == 1  # wrong key: asks again
    again = eng.answer(FLOW, "main", digits="9", tries=0)
    assert again.say == [eng.DEFAULT_INVALID]
    last = eng.answer(FLOW, "main", digits="9", tries=1)  # out of tries: on_fail
    assert last.say == ["Goodbye."] and last.then["kind"] == "hangup"


def test_menus_only_listen_for_keys():
    f = eng.clean({"start": "m", "nodes": {"m": {"type": "menu", "say": "Hi", "options": {"1": "m"}, "keywords": {"a": "m"}, "agent_id": "agt_1"}}})
    n = f["nodes"]["m"]
    assert n["keywords"] == {} and n["speech"] is False and n["agent_id"] is None


def test_collect_keeps_digits_and_reads_them_back():
    st = eng.step(FLOW, "ask")
    assert st.then["kind"] == "gather" and st.then["num_digits"] == 4 and st.then["collect"] == "acct"
    done = eng.answer(FLOW, "ask", digits="1234", vars={})
    assert done.say[0] == "You typed 1 2 3 4."


def test_transfer_failure_goes_to_voicemail_and_success_just_ends():
    bad = eng.after_dial(FLOW, "xfer", "no-answer")
    assert bad.say == ["Nobody is free."] and bad.then["kind"] == "record"
    assert eng.after_dial(FLOW, "xfer", "completed").then == {"kind": "hangup"}
    assert eng.after_record(FLOW, "vm").say[0].startswith("Thank you")


def test_menus_with_dead_ends_are_flagged():
    f = eng.clean({"start": "a", "nodes": {"a": {"type": "say", "say": "hi", "next": None}, "b": {"type": "hours"}}})
    msgs = eng.problems(f)
    assert any("never be reached" in m for m in msgs) and any("open and when you are closed" in m for m in msgs)
    assert eng.problems(_starter()) == []


def test_plivo_xml_shapes():
    g = xml_of(eng.step(FLOW, "main"))
    gi = g.find("GetInput")
    assert gi.get("inputType") == "dtmf" and gi.get("numDigits") == "1" and gi.get("action").endswith("tries=0")
    # Plivo waits for our answer to the key press only when `redirect` is left at its default (true); "false" sends the key in the background and runs the next step, which asked again
    assert gi.get("redirect") is None
    assert gi.find("Speak").get("voice") == "Polly.Aditi" and g.find("Redirect") is not None  # asks again if nobody answers
    d = xml_of(eng.step(FLOW, "xfer"), caller_id="+14155550100")
    assert d.find("Dial/Number").text == "+919876543210" and d.find("Dial").get("callerId") == "+14155550100"
    r = xml_of(eng.step(FLOW, "vm"))
    assert r.find("Record").get("maxLength") == "30"
    h = xml_of(eng.step(FLOW, "bye"))
    assert h.find("Hangup") is not None
    # text with XML characters is escaped, not injected
    evil = eng.Step(say=["a </Speak><Hangup/> b"], then={"kind": "hangup"})
    assert len(xml_of(evil).findall("Hangup")) == 1


def test_signatures_cannot_be_forged():
    url = ivr_mod.make_url("https://api.test", "ivr_abc")("input", "main", 1)
    q = dict(p.split("=", 1) for p in url.split("?", 1)[1].split("&"))
    assert ivr_mod.sig_ok("ivr_abc", q["k"], q["node"], int(q["tries"]), q["sig"])
    assert not ivr_mod.sig_ok("ivr_abc", "input", "main", 2, q["sig"])  # another try count
    assert not ivr_mod.sig_ok("ivr_other", "input", "main", 1, q["sig"])  # another menu
    assert not ivr_mod.sig_ok("ivr_abc", "input", "main", 1, "")


def test_billing_every_30_or_60_seconds():
    assert ivr_mod.seconds_billed(0, 60) == 0
    assert ivr_mod.seconds_billed(1, 60) == 1 and ivr_mod.seconds_billed(61, 60) == 2
    assert ivr_mod.seconds_billed(1, 30) == 0.5 and ivr_mod.seconds_billed(31, 30) == 1.0 and ivr_mod.seconds_billed(95, 30) == 2.0
    assert ivr_mod.rate_per_minute(30) == ivr_mod.rate_per_minute(60) == 1.0  # Rs 1 a minute, or Rs 0.50 for each 30 seconds


def test_settings_are_checked():
    cur = ivr_mod.settings_of(type("R", (), {"settings": {}})())
    assert cur["pulse"] == 60 and cur["voice"] == "Polly.Aditi"
    assert ivr_mod.clean_settings({"pulse": 30, "language": "hi-IN"}, cur)["pulse"] == 30
    for bad in ({"pulse": 45}, {"voice": "Robot"}, {"language": "xx"}):
        with pytest.raises(eng.FlowError):
            ivr_mod.clean_settings(bad, cur)
    # a voice that can't speak the language is swapped for one that can
    out = ivr_mod.clean_settings({"voice": "Polly.Joanna", "language": "hi-IN"}, cur)
    assert out["language"] == "hi-IN" and "hi-IN" in next(v["languages"] for v in ivr_mod.VOICES if v["id"] == out["voice"])
    assert ivr_mod.clean_settings({"voice": "Polly.Brian", "language": "en-GB"}, cur)["voice"] == "Polly.Brian"


# ---------- through the API and the phone callbacks ----------
import pytest_asyncio  # noqa: E402
from sqlalchemy import select  # noqa: E402

from api.db import models, product_models  # noqa: E402
from api.product import ivr_router  # noqa: E402
from api.product.ids import encode_id  # noqa: E402
from api.tests.product.support import bearer, make_client, signup  # noqa: E402


@pytest_asyncio.fixture
async def client(monkeypatch):
    async with make_client(monkeypatch) as c:
        app = c._transport.app  # type: ignore[attr-defined]
        app.include_router(ivr_router.router)
        app.include_router(ivr_router.public)
        from api.product import ivr_campaigns_router

        app.include_router(ivr_campaigns_router.router)

        async def base():
            return "https://api.test", "wss://api.test"

        monkeypatch.setattr("api.utils.common.get_backend_endpoints", base)
        c.mp = monkeypatch
        yield c


async def _number(client):
    async with client.session_factory() as s:
        ws = (await s.execute(select(product_models.ProductWorkspaceModel))).scalar_one()
        cfg = models.TelephonyConfigurationModel(organization_id=ws.live_org_id, name="c", provider="plivo", credentials={})
        s.add(cfg)
        await s.flush()
        row = models.TelephonyPhoneNumberModel(organization_id=ws.live_org_id, telephony_configuration_id=cfg.id, address="+14155550100",
                                               address_normalized="+14155550100", address_type="pstn", extra_metadata={})
        s.add(row)
        await s.commit()
        return encode_id("num", row.id), ws.id, ws.live_org_id, row.id, cfg.id


@pytest.mark.asyncio
async def test_build_publish_attach_and_take_a_call(client):
    _, tok = await signup(client, "a@x.com")
    h = bearer(tok)
    made = (await client.post("/product/ivr", json={"name": "Front desk"}, headers=h)).json()
    pid = made["id"]
    assert made["status"] == "draft" and made["problems"] == [] and made["settings"]["pulse"] == 60

    # a broken menu is refused
    bad = await client.patch(f"/product/ivr/{pid}", json={"flow": {"start": "a", "nodes": {"a": {"type": "transfer", "number": "123"}}}}, headers=h)
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "bad_menu"
    assert (await client.patch(f"/product/ivr/{pid}", json={"settings": {"pulse": 45}}, headers=h)).status_code == 400
    ok = await client.patch(f"/product/ivr/{pid}", json={"settings": {"pulse": 30, "language": "hi-IN"}}, headers=h)
    assert ok.json()["settings"]["pulse"] == 30

    # the browser simulator walks the same engine
    sim = (await client.post(f"/product/ivr/{pid}/simulate", json={}, headers=h)).json()
    assert sim["then"]["kind"] == "gather" and "press 1" in sim["then"]["prompt"].lower()
    sim = (await client.post(f"/product/ivr/{pid}/simulate", json={"node": "main", "digits": "3"}, headers=h)).json()
    assert sim["then"]["kind"] == "record"
    # finishing the message carries on, as on a real call
    done = (await client.post(f"/product/ivr/{pid}/simulate", json={"node": sim["then"]["node"], "recorded": True}, headers=h)).json()
    assert any("recorded" in str(x) for x in done["say"]) and done["then"]["kind"] != "record"
    closed = (await client.post(f"/product/ivr/{pid}/simulate", json={"open": False}, headers=h)).json()
    assert closed["say"][0].startswith("We are closed")

    # a number answers with the menu
    nid, ws_id, org_id, num_row_id, cfg_id = await _number(client)
    live = {**h, "X-Environment": "live"}
    n = (await client.post(f"/product/numbers/{nid}/ivr", json={"ivr_id": pid}, headers=live)).json()
    assert n["ivr_id"] == pid
    assert (await client.post(f"/product/numbers/{nid}/ivr", json={"ivr_id": "ivr_nope"}, headers=live)).status_code == 404
    assert (await client.get(f"/product/ivr/{pid}", headers=h)).json()["numbers"] == ["+14155550100"]
    assert (await client.post(f"/product/ivr/{pid}/status?status=live", headers=h)).json()["status"] == "live"

    # the first step, as the number's webhook would run it
    async with client.session_factory() as s:
        ivr = (await s.execute(select(product_models.ProductIvrModel))).scalar_one()
        body = await ivr_mod.begin(s, ivr, org_id=org_id, number_id=num_row_id, config_id=cfg_id, call_uuid="u-1", from_number="+919800000001", to_number="+14155550100", base="https://api.test")
    gi = ET.fromstring(body.split("?>", 1)[1]).find("GetInput")
    assert gi.get("numDigits") == "1" and gi.get("language") == "hi-IN"

    # the caller presses 3 (leave a message); the signed address in the XML is the one Plivo posts to
    path = gi.get("action").replace("https://api.test/api/v1", "")
    r = await client.post(path, data={"CallUUID": "u-1", "Digits": "3"})
    node_xml = ET.fromstring(r.text.split("?>", 1)[-1])
    assert node_xml.find("Record") is not None
    rec = node_xml.find("Record").get("action").replace("https://api.test/api/v1", "")
    r = await client.post(rec, data={"CallUUID": "u-1", "RecordUrl": "https://rec.test/a.mp3"})
    assert ET.fromstring(r.text.split("?>", 1)[-1]).find("Hangup") is not None

    # a forged address does nothing, and neither does an unknown call
    forged = await client.post(path.replace("sig=", "sig=00"), data={"CallUUID": "u-1", "Digits": "1"})
    assert "went wrong" in forged.text
    assert "went wrong" in (await client.post(path, data={"CallUUID": "other", "Digits": "1"})).text

    calls = (await client.get(f"/product/ivr/{pid}/calls", headers=h)).json()
    assert len(calls) == 1 and calls[0]["outcome"] == "voicemail" and calls[0]["voicemail_url"] == "https://rec.test/a.mp3"
    assert calls[0]["from"] == "+919800000001" and calls[0]["path"][:2] == ["hours", "main"]
    assert calls[0]["pressed"] == ["Pressed 3"]

    # it shows as live while the caller leaves the message, and other workspaces don't see it
    live = (await client.get("/product/ivr/live", headers=h)).json()
    assert len(live) == 1 and live[0]["where"] and live[0]["pressed"] == ["Pressed 3"]

    # the full story of one call, filters, and the spreadsheet
    d = (await client.get(f"/product/ivr/calls/{calls[0]['id']}", headers=h)).json()
    assert d["voicemail_url"] == "https://rec.test/a.mp3" and d["steps"][1]["label"] == "Main menu"
    assert any(s["digits"] == "3" and s["event"] == "input" for s in d["steps"])
    assert (await client.get("/product/ivr/calls/99999", headers=h)).status_code == 404
    assert len((await client.get("/product/ivr/calls?outcome=voicemail&search=9800", headers=h)).json()) == 1
    assert (await client.get("/product/ivr/calls?outcome=hangup", headers=h)).json() == []
    assert (await client.get("/product/ivr/calls?start=2999-01-01", headers=h)).json() == []
    assert (await client.get("/product/ivr/calls?start=nope", headers=h)).status_code == 400
    csv_ = await client.get("/product/ivr/calls/export?outcome=voicemail&format=csv", headers=h)
    assert csv_.status_code == 200 and "attachment" in csv_.headers["content-disposition"]
    assert "What the caller did" in csv_.text and "+919800000001" in csv_.text and "https://rec.test/a.mp3" in csv_.text and "Main menu" in csv_.text
    assert "Left a voicemail" in csv_.text  # a readable result, not the internal word

    # billed once, in 30-second blocks, and only after the call has been quiet for a while
    client.wallet.balance = 100.0
    async with client.session_factory() as s:
        assert await ivr_mod.charge_calls(s, client.wallet) == 0  # too soon
        c = (await s.execute(select(product_models.ProductIvrCallModel))).scalar_one()
        c.started_at = datetime.now(UTC) - timedelta(minutes=5)
        c.last_at = c.started_at + timedelta(seconds=44)
        await s.commit()
        assert await ivr_mod.charge_calls(s, client.wallet) == 1
        assert await ivr_mod.charge_calls(s, client.wallet) == 0
        c = (await s.execute(select(product_models.ProductIvrCallModel))).scalar_one()
        assert c.billed and c.minutes == 1.0  # 47 s -> two 30 s blocks
        assert c.amount == round(1.0 * ivr_mod.rate_per_minute(30), 4)

        from api.product import billing as bl

        start, end = bl.month_bounds(bl.current_period())
        seen = await bl.usage_entries(s, c.org_id, start, end)  # the call counts as usage (Usage page, monthly limits, sub-account caps)
        assert [(e["minutes"], e["value"]) for e in seen] == [(1.0, c.amount)]


@pytest.mark.asyncio
async def test_a_draft_menu_does_not_answer_and_other_workspaces_cannot_touch_it(client):
    _, tok = await signup(client, "a@x.com")
    h = bearer(tok)
    pid = (await client.post("/product/ivr", json={"name": "A"}, headers=h)).json()["id"]
    _, ws_id, org_id, num_row_id, cfg_id = await _number(client)
    async with client.session_factory() as s:
        ivr = (await s.execute(select(product_models.ProductIvrModel))).scalar_one()
        paused = await ivr_mod.begin(s, ivr, org_id=org_id, number_id=num_row_id, config_id=cfg_id, call_uuid="u-2", from_number="+1", to_number="+2", base="https://api.test")
    assert ET.fromstring(paused.split("?>", 1)[1]).find("Hangup") is not None
    h2 = bearer((await signup(client, "b@x.com"))[1])
    assert (await client.get("/product/ivr", headers=h2)).json() == []
    assert (await client.get(f"/product/ivr/{pid}", headers=h2)).status_code == 404
    assert (await client.delete(f"/product/ivr/{pid}", headers=h2)).status_code == 404
    assert (await client.delete(f"/product/ivr/{pid}", headers=h)).status_code == 204
    # a menu with a dead end cannot go live
    p2 = (await client.post("/product/ivr", json={"name": "B", "starter": False}, headers=h)).json()["id"]
    await client.patch(f"/product/ivr/{p2}", json={"flow": {"start": "a", "nodes": {"a": {"type": "say", "say": "hi", "next": None}, "z": {"type": "hangup"}}}}, headers=h)
    r = await client.post(f"/product/ivr/{p2}/status?status=live", headers=h)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "not_ready"


def test_time_limit_is_checked_and_caps_transfers_and_voicemail():
    cur = ivr_mod.settings_of(type("R", (), {"settings": {}})())
    assert cur["max_seconds"] is None
    assert ivr_mod.clean_settings({"max_seconds": 120}, cur)["max_seconds"] == 120
    assert ivr_mod.clean_settings({"max_seconds": None}, {**cur, "max_seconds": 120})["max_seconds"] is None
    for bad in (5, 99999, "60"):
        with pytest.raises(eng.FlowError):
            ivr_mod.clean_settings({"max_seconds": bad}, cur)
    s = {**cur, "max_seconds": 100}
    call = type("C", (), {"started_at": datetime.now(UTC) - timedelta(seconds=70)})()
    assert 25 <= ivr_mod.seconds_left(call, s) <= 30 and ivr_mod.seconds_left(call, cur) is None
    # a transfer cannot ring past the limit, and voicemail cannot record past it
    d = xml_of(eng.step(FLOW, "xfer"))
    assert d.find("Dial").get("timeLimit") is None
    url = lambda kind, node, tries: "https://x.test/step"  # noqa: E731
    dial = ET.fromstring(eng.to_xml(eng.step(FLOW, "xfer"), voice="v", language="en-IN", url=url, left=28))
    assert dial.find("Dial").get("timeLimit") == "28"
    rec = ET.fromstring(eng.to_xml(eng.step(FLOW, "vm"), voice="v", language="en-IN", url=url, left=12))
    assert rec.find("Record").get("maxLength") == "12"  # asked for 30 s, only 12 s left


@pytest.mark.asyncio
async def test_a_call_past_its_time_limit_is_ended(client):
    _, tok = await signup(client, "a@x.com")
    h = bearer(tok)
    pid = (await client.post("/product/ivr", json={"name": "Limited"}, headers=h)).json()["id"]
    assert (await client.patch(f"/product/ivr/{pid}", json={"settings": {"max_seconds": 60}}, headers=h)).json()["settings"]["max_seconds"] == 60
    assert (await client.patch(f"/product/ivr/{pid}", json={"settings": {"max_seconds": 3}}, headers=h)).status_code == 400
    _, ws_id, org_id, num_row_id, cfg_id = await _number(client)
    await client.post(f"/product/ivr/{pid}/status?status=live", headers=h)
    async with client.session_factory() as s:
        ivr = (await s.execute(select(product_models.ProductIvrModel))).scalar_one()
        body = await ivr_mod.begin(s, ivr, org_id=org_id, number_id=num_row_id, config_id=cfg_id, call_uuid="u-9", from_number="+91", to_number="+14155550100", base="https://api.test")
    gi = ET.fromstring(body.split("?>", 1)[1]).find("GetInput")
    path = gi.get("action").replace("https://api.test/api/v1", "")
    ok = await client.post(path, data={"CallUUID": "u-9", "Digits": "1"})
    assert "time limit" not in ok.text  # still inside the limit
    async with client.session_factory() as s:
        c = (await s.execute(select(product_models.ProductIvrCallModel))).scalar_one()
        c.started_at = datetime.now(UTC) - timedelta(seconds=90)
        await s.commit()
    late = await client.post(path, data={"CallUUID": "u-9", "Digits": "2"})
    assert "time limit" in late.text and ET.fromstring(late.text.split("?>", 1)[-1]).find("Hangup") is not None
    calls = (await client.get(f"/product/ivr/{pid}/calls", headers=h)).json()
    assert calls[0]["outcome"] == "time_limit"


@pytest.mark.asyncio
async def test_answering_a_call_works_on_the_platforms_database_sessions(client):
    """Production sessions forget loaded values after a commit. Starting a call read the menu's id after saving, which broke every real call
    (Plivo got a 500). The other tests use a forgiving session, so this one uses the strict kind."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    _, tok = await signup(client, "strict@x.com")
    h = bearer(tok)
    pid = (await client.post("/product/ivr", json={"name": "Strict"}, headers=h)).json()["id"]
    await client.post(f"/product/ivr/{pid}/status?status=live", headers=h)
    _, ws_id, org_id, num_row_id, cfg_id = await _number(client)
    strict = async_sessionmaker(client.session_factory.kw["bind"], expire_on_commit=True)
    async with strict() as s:
        ivr = (await s.execute(select(product_models.ProductIvrModel))).scalar_one()
        body = await ivr_mod.begin(s, ivr, org_id=org_id, number_id=num_row_id, config_id=cfg_id, call_uuid="u-strict", from_number="+919800000001", to_number="+14155550100", base="https://api.test")
    gi = ET.fromstring(body.split("?>", 1)[1]).find("GetInput")
    assert gi is not None and f"/ivr/plivo/{pid}/step" in gi.get("action")


@pytest.mark.asyncio
async def test_try_it_rings_the_number_the_person_typed(client):
    _, tok = await signup(client, "tester@x.com")
    h = bearer(tok)
    pid = (await client.post("/product/ivr", json={"name": "Try"}, headers=h)).json()["id"]  # still a draft: a test may try it
    placed = []

    async def fake_dial(config, from_number, to_number, answer_url):
        placed.append((from_number, to_number, answer_url))

    client.mp.setattr(ivr_mod, "dial_out", fake_dial)
    url = f"/product/ivr/{pid}/test-call"
    good = {"number": "+91 98765-43210", "mine": True}
    assert (await client.post(url, json={**good, "mine": False}, headers=h)).json()["detail"]["code"] == "confirm_number"
    assert (await client.post(url, json={**good, "number": "98765"}, headers=h)).json()["detail"]["code"] == "bad_number"
    assert (await client.post(url, json=good, headers=h)).json()["detail"]["code"] == "no_number"  # no phone number of their own yet: nothing to call from

    _, ws_id, org_id, num_row_id, cfg_id = await _number(client)
    ok = (await client.post(url, json=good, headers=h)).json()
    assert ok == {"ok": True, "from": "+14155550100"} and len(placed) == 1
    from_number, to_number, answer_url = placed[0]
    assert to_number == "+919876543210" and "/api/v1/ivr/plivo/" + pid + "/start?" in answer_url

    # when the person answers, Plivo asks that address for the first step; the menu starts for them
    path = answer_url.replace("https://api.test/api/v1", "")
    r = await client.post(path, data={"CallUUID": "t-1", "From": "+14155550100", "To": "+919876543210", "Direction": "outbound"})
    assert ET.fromstring(r.text.split("?>", 1)[1]).find("GetInput") is not None  # a draft menu still plays for a test call
    calls = (await client.get(f"/product/ivr/{pid}/calls", headers=h)).json()
    assert calls[0]["from"] == "+919876543210"  # the person who was rung is the caller
    # a forged or altered address does nothing
    forged = await client.post(path.replace("sig=", "sig=00"), data={"CallUUID": "t-2", "From": "x", "To": "y"})
    assert "went wrong" in forged.text
    other = await client.post(path.replace(f"num={num_row_id}", f"num={num_row_id + 5}"), data={"CallUUID": "t-3", "From": "x", "To": "y"})
    assert "went wrong" in other.text
    # someone else's menu cannot be used
    h2 = bearer((await signup(client, "other@x.com"))[1])
    assert (await client.post(url, json=good, headers=h2)).status_code == 404


@pytest.mark.asyncio
async def test_manual_dialer_follows_a_call_from_ringing_to_the_end_and_explains_failures(client):
    _, tok = await signup(client, "dialer@x.com")
    h = bearer(tok)
    pid = (await client.post("/product/ivr", json={"name": "Dial"}, headers=h)).json()["id"]
    placed = []

    async def fake_dial(config, from_number, to_number, answer_url, extra=None):
        placed.append((to_number, answer_url, extra))

    client.mp.setattr(ivr_mod, "dial_out", fake_dial)
    url = f"/product/ivr/{pid}/dial"
    good = {"number": "+91 98765-43210", "consent": True}
    assert (await client.post(url, json={**good, "consent": False}, headers=h)).json()["detail"]["code"] == "confirm_consent"
    assert (await client.post(url, json=good, headers=h)).json()["detail"]["code"] == "not_live"  # manual calls play the live menu
    await client.post(f"/product/ivr/{pid}/status?status=live", headers=h)
    assert (await client.post(url, json=good, headers=h)).json()["detail"]["code"] == "no_number"
    await _number(client)
    d = (await client.post(url, json=good, headers=h)).json()
    assert d["status"] == "calling" and d["number"] == "+919876543210" and len(placed) == 1
    to_number, answer_url, extra = placed[0]
    assert "ring_url" in extra and "hangup_url" in extra and extra["ring_timeout"] == 45
    status = lambda i: client.get(f"/product/ivr/dials/{i}", headers=h)  # noqa: E731

    ring = extra["ring_url"].replace("https://api.test/api/v1", "")
    assert (await client.post(ring.replace("sig=", "sig=00"), data={})).status_code == 403  # a forged report does nothing
    await client.post(ring, data={"CallStatus": "ringing"})
    assert (await status(d["id"])).json()["status"] == "ringing"
    path = answer_url.replace("https://api.test/api/v1", "")
    await client.post(path, data={"CallUUID": "dial-1", "From": "+14155550100", "To": "+919876543210", "Direction": "outbound"})
    got = (await status(d["id"])).json()
    assert got["status"] == "answered" and got["answered_at"] and not got["done"]
    hang = extra["hangup_url"].replace("https://api.test/api/v1", "")
    await client.post(hang, data={"CallStatus": "completed", "Duration": "42", "HangupCauseName": "Normal Hangup"})
    end = (await status(d["id"])).json()
    assert end["status"] == "ended" and end["done"] and end["seconds"] == 42
    calls = (await client.get(f"/product/ivr/{pid}/calls", headers=h)).json()
    assert calls[0]["manual"] is True and calls[0]["test"] is False

    # a second call nobody picks up says why
    d2 = (await client.post(url, json=good, headers=h)).json()
    hang2 = placed[1][2]["hangup_url"].replace("https://api.test/api/v1", "")
    await client.post(hang2, data={"CallStatus": "busy", "HangupCauseName": "User Busy"})
    b = (await status(d2["id"])).json()
    assert b["status"] == "busy" and "busy" in b["reason"].lower()
    d3 = (await client.post(url, json=good, headers=h)).json()
    hang3 = placed[2][2]["hangup_url"].replace("https://api.test/api/v1", "")
    await client.post(hang3, data={"CallStatus": "failed", "HangupCauseName": "Unallocated Number"})
    assert "doesn't exist" in (await status(d3["id"])).json()["reason"]
    assert len((await client.get("/product/ivr/dials/recent", headers=h)).json()) == 3
    h2 = bearer((await signup(client, "other2@x.com"))[1])
    assert (await client.get(f"/product/ivr/dials/{d['id']}", headers=h2)).status_code == 404


# ---------- the person's own recordings ----------
REC = "rec_abcdefgh12345678"


def _wav(seconds=0.5, rate=8000):
    import io
    import wave

    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return b.getvalue()


def test_a_step_can_play_the_persons_own_recording_instead_of_the_voice():
    f = eng.clean({"start": "m", "nodes": {
        "m": {"type": "menu", "say": "", "audio": REC, "options": {"1": "s"}, "retries": 0},
        "s": {"type": "say", "say": "Typed words.", "audio": REC, "next": None},
        "t": {"type": "say", "say": "Only text.", "audio": "not-an-id", "next": None},
    }})
    assert f["nodes"]["t"]["audio"] is None  # a malformed id is dropped
    addr = lambda rid: f"https://x.test/api/v1/ivr/audio/{rid}.wav"  # noqa: E731
    # the menu's prompt is the recording, inside the key-press gather
    st = eng.step(f, "m")
    assert st.then["audio"] == REC
    gi = ET.fromstring(eng.to_xml(st, voice="v", language="en-IN", url=lambda *a: "u", audio_url=addr)).find("GetInput")
    assert gi.find("Play").text == addr(REC) and gi.find("Speak") is None
    # a say step plays the recording; the typed words are only the fallback if there is no address
    st = eng.step(f, "s")
    assert st.say == [{"audio": REC, "text": "Typed words."}]
    assert ET.fromstring(eng.to_xml(st, voice="v", language="en-IN", url=lambda *a: "u", audio_url=addr)).find("Play").text == addr(REC)
    fallback = ET.fromstring(eng.to_xml(st, voice="v", language="en-IN", url=lambda *a: "u"))
    assert fallback.find("Play") is None and fallback.find("Speak").text == "Typed words."
    # a step needs words or a recording
    with pytest.raises(eng.FlowError):
        eng.clean({"start": "a", "nodes": {"a": {"type": "say", "say": ""}}})
    eng.clean({"start": "a", "nodes": {"a": {"type": "say", "say": "", "audio": REC}}})


@pytest.mark.asyncio
async def test_recordings_are_stored_played_to_the_phone_and_kept_private(client):
    _, tok = await signup(client, "a@x.com")
    h = bearer(tok)
    pid = (await client.post("/product/ivr", json={"name": "Desk"}, headers=h)).json()["id"]
    wav = {**h, "Content-Type": "audio/wav"}

    junk = await client.post("/product/ivr/audio?name=Hello", content=b"this is not audio" * 10, headers=wav)
    assert junk.status_code == 400 and junk.json()["detail"]["code"] == "bad_audio"
    assert (await client.post("/product/ivr/audio?name=Hello", content=_wav(0.1), headers=wav)).status_code == 400  # too short to be a message

    up = await client.post("/product/ivr/audio?name=Greeting", content=_wav(), headers=wav)
    assert up.status_code == 201
    rec = up.json()
    assert rec["seconds"] == 0.5 and rec["url"] == f"https://api.test/api/v1/ivr/audio/{rec['id']}.wav"

    # the phone network fetches it with no login; an unknown id is a 404
    got = await client.get(f"/ivr/audio/{rec['id']}.wav")
    assert got.status_code == 200 and got.headers["content-type"] == "audio/wav" and got.content == _wav()
    assert (await client.get("/ivr/audio/rec_unknownunknown1.wav")).status_code == 404

    # a menu uses it; an id that is not this workspace's is dropped on save
    flow = {"start": "a", "nodes": {"a": {"type": "say", "say": "", "audio": rec["id"], "next": "b"}, "b": {"type": "say", "say": "Bye.", "audio": "rec_notmineabcdef1234", "next": None}}}
    saved = (await client.patch(f"/product/ivr/{pid}", json={"flow": flow}, headers=h)).json()["flow"]["nodes"]
    assert saved["a"]["audio"] == rec["id"] and saved["b"]["audio"] is None
    listed = (await client.get("/product/ivr/audio", headers=h)).json()
    assert [(r["id"], r["used_in"]) for r in listed] == [(rec["id"], ["Desk"])]

    # in use: cannot be deleted; once the menu stops using it, it can
    gone = await client.delete(f"/product/ivr/audio/{rec['id']}", headers=h)
    assert gone.status_code == 409 and gone.json()["detail"]["code"] == "audio_in_use"
    flow["nodes"]["a"].update(audio=None, say="Hello.")
    assert (await client.patch(f"/product/ivr/{pid}", json={"flow": flow}, headers=h)).status_code == 200
    assert (await client.delete(f"/product/ivr/audio/{rec['id']}", headers=h)).status_code == 204
    assert (await client.get("/product/ivr/audio", headers=h)).json() == []

    # another workspace cannot list, use or delete somebody else's recording
    mine = (await client.post("/product/ivr/audio?name=Mine", content=_wav(), headers=wav)).json()
    _, tok2 = await signup(client, "b@x.com")
    h2 = bearer(tok2)
    assert (await client.get("/product/ivr/audio", headers=h2)).json() == []
    assert (await client.delete(f"/product/ivr/audio/{mine['id']}", headers=h2)).status_code == 404
    pid2 = (await client.post("/product/ivr", json={"name": "Theirs"}, headers=h2)).json()["id"]
    other = {"start": "a", "nodes": {"a": {"type": "say", "say": "Hi.", "audio": mine["id"], "next": None}}}
    assert (await client.patch(f"/product/ivr/{pid2}", json={"flow": other}, headers=h2)).json()["flow"]["nodes"]["a"]["audio"] is None


@pytest.mark.asyncio
async def test_simulator_speech_is_made_once_then_replayed_free(client):
    from api.product import ivr_preview

    made = []

    def fake(name, lang, text):
        made.append((name, lang, text))
        return b"ID3" + bytes(2000)

    async with client.session_factory() as s:
        a = await ivr_preview.speech(s, "Polly.Matthew", "en-US", "Press 1 for sales", make=fake)
        b = await ivr_preview.speech(s, "Polly.Matthew", "en-US", "Press 1 for sales", make=fake)
        assert await ivr_preview.speech(s, "Robot", "en-US", "Hi", make=fake) is None
    assert a == b and made == [("Matthew", "en-US", "Press 1 for sales")]  # the second time costs nothing
    # an English (India) menu read by Matthew asks for his own language
    assert ivr_mod.speak_language("Polly.Matthew", "en-IN") == "en-US" and ivr_mod.speak_language("Polly.Aditi", "hi-IN") == "hi-IN"


# ---------- campaigns that play a menu ----------
CAMP_CSV = "phone,name\n9876543210,Asha\n9876543211,Ravi\n"


@pytest.mark.asyncio
async def test_a_menu_campaign_rings_a_list_and_plays_the_menu(client):
    from api.product import ivr_campaigns as svc

    _, tok = await signup(client, "camp@x.com")
    h = bearer(tok)
    live = {**h, "X-Environment": "live"}
    pid = (await client.post("/product/ivr", json={"name": "Reminder"}, headers=h)).json()["id"]
    body = {"name": "Dues", "ivr_id": pid, "csv_text": CAMP_CSV, "timezone": "Asia/Kolkata", "max_retries": 1, "retry_delay_minutes": 10,
            "slots": [{"day_of_week": 1, "start_time": "10:00", "end_time": "17:00"}], "consent_confirmed": True, "dnc_checked": True}
    assert (await client.post("/product/ivr-campaigns", json=body, headers=h)).json()["detail"]["code"] == "live_only"
    assert (await client.post("/product/ivr-campaigns", json=body, headers=live)).json()["detail"]["code"] == "ivr_not_live"
    await client.post(f"/product/ivr/{pid}/status?status=live", headers=h)
    assert (await client.post("/product/ivr-campaigns", json=body, headers=live)).json()["detail"]["code"] == "no_number"
    num_id, *_ = await _number(client)
    assert (await client.post("/product/ivr-campaigns", json={**body, "consent_confirmed": False}, headers=live)).json()["detail"]["code"] == "compliance_blocked"
    assert (await client.post("/product/ivr-campaigns", json={**body, "number_id": "num_nope"}, headers=live)).json()["detail"]["code"] == "bad_number"

    made = (await client.post("/product/ivr-campaigns", json={**body, "number_id": num_id}, headers=live)).json()
    assert made["status"] == "scheduled" and made["total"] == 2 and made["number"] == "+14155550100" and made["ivr_name"] == "Reminder"
    placed = []

    async def fake_dial(config, from_number, to_number, answer_url):
        placed.append((from_number, to_number, answer_url))

    tue = datetime(2026, 12, 8, 6, 0, tzinfo=UTC)  # a Tuesday, 11:30 in India
    async with client.session_factory() as s:
        assert await svc.tick(s, "https://api.test", tue, fake_dial) == 0  # not started yet: nothing rings
    assert (await client.post(f"/product/ivr-campaigns/{made['id']}/start", headers=live)).json()["status"] == "running"
    async with client.session_factory() as s:
        assert await svc.tick(s, "https://api.test", tue - timedelta(days=1), fake_dial) == 0  # Monday: outside the calling window
        assert await svc.tick(s, "https://api.test", tue, fake_dial) == 2
        assert await svc.tick(s, "https://api.test", tue, fake_dial) == 0  # still ringing: nobody is rung twice at once
    assert {p[1] for p in placed} == {"+919876543210", "+919876543211"} and all(p[0] == "+14155550100" for p in placed)

    # the first person picks up: the menu starts for them with their details
    path = placed[0][2].replace("https://api.test/api/v1", "")
    r = await client.post(path, data={"CallUUID": "c-1", "From": "+14155550100", "To": placed[0][1], "Direction": "outbound"})
    assert "GetInput" in r.text or "Speak" in r.text
    assert "went wrong" in (await client.post(path.replace("ct=", "ct=9"), data={"CallUUID": "c-x", "From": "x", "To": "y"})).text  # an altered address does nothing
    calls = (await client.get(f"/product/ivr/{pid}/calls", headers=h)).json()
    assert calls[0]["campaign"] and calls[0]["test"] is False
    detail = (await client.get(f"/product/ivr/calls/{calls[0]['id']}", headers=h)).json()
    assert "_campaign" not in detail["answers"]

    # the other never picks up: tried again later, then given up on
    async with client.session_factory() as s:
        later = tue + timedelta(minutes=3)
        assert await svc.tick(s, "https://api.test", later, fake_dial) == 0  # waits ten minutes before trying again
        assert await svc.tick(s, "https://api.test", later + timedelta(minutes=11), fake_dial) == 1
        assert await svc.tick(s, "https://api.test", later + timedelta(minutes=30), fake_dial) == 0
        await svc.tick(s, "https://api.test", later + timedelta(minutes=60), fake_dial)
    done = (await client.get("/product/ivr-campaigns", headers=live)).json()[0]
    assert done["answered"] == 1 and done["no_answer"] == 1 and done["status"] == "done" and done["dialed"] == 2

    csv_text = (await client.get(f"/product/ivr-campaigns/{made['id']}/results.csv", headers=live)).text
    assert "Phone,name,Call status,Tries" in csv_text and "What the caller did" in csv_text and "Answered" in csv_text and "No answer" in csv_text and "no_answer" not in csv_text
    assert (await client.delete(f"/product/ivr-campaigns/{made['id']}", headers=live)).status_code == 204


@pytest.mark.asyncio
async def test_a_menu_can_ring_out_from_a_chosen_number(client):
    _, tok = await signup(client, "out@x.com")
    h = bearer(tok)
    pid = (await client.post("/product/ivr", json={"name": "Out"}, headers=h)).json()["id"]
    num_id, *_ = await _number(client)
    assert (await client.patch(f"/product/ivr/{pid}", json={"settings": {"outbound_number": "num_nope"}}, headers=h)).json()["detail"]["code"] == "bad_menu"
    assert (await client.patch(f"/product/ivr/{pid}", json={"settings": {"outbound_number": num_id}}, headers=h)).json()["settings"]["outbound_number"] == num_id
    listed = (await client.get("/product/numbers", headers={**h, "X-Environment": "live"})).json()
    assert listed[0]["outbound_menus"] == ["Out"]
    assert (await client.patch(f"/product/ivr/{pid}", json={"settings": {"outbound_number": None}}, headers=h)).json()["settings"]["outbound_number"] is None


@pytest.mark.asyncio
async def test_campaign_cost_estimate_and_start_by_itself_later(client):
    from api.product import ivr_campaigns as svc

    _, tok = await signup(client, "later@x.com")
    h = bearer(tok)
    live = {**h, "X-Environment": "live"}
    pid = (await client.post("/product/ivr", json={"name": "Later"}, headers=h)).json()["id"]
    await client.post(f"/product/ivr/{pid}/status?status=live", headers=h)
    await _number(client)
    est = (await client.post("/product/ivr-campaigns/estimate", json={"ivr_id": pid, "people": 2000}, headers=h)).json()
    assert est["people"] == 2000 and est["avg_seconds"] == 60 and est["pickup_rate"] == 0.5 and est["most"] == 2000.0 and est["expected"] == 1000.0  # no history yet: a typical minute, half pick up
    assert (await client.post("/product/ivr-campaigns/estimate", json={"ivr_id": "ivr_nope", "people": 5}, headers=h)).status_code == 404

    body = {"name": "Later", "ivr_id": pid, "csv_text": CAMP_CSV, "timezone": "Asia/Kolkata", "slots": [{"day_of_week": d, "start_time": "10:00", "end_time": "17:00"} for d in range(7)],
            "consent_confirmed": True, "dnc_checked": True}
    from zoneinfo import ZoneInfo

    local = lambda delta: (datetime.now(ZoneInfo("Asia/Kolkata")) + delta).replace(tzinfo=None).isoformat()  # noqa: E731 - a wall-clock time in the campaign's zone
    past = local(timedelta(days=-1))
    assert (await client.post("/product/ivr-campaigns", json={**body, "start_at": past}, headers=live)).json()["detail"]["code"] == "in_the_past"
    soon = local(timedelta(hours=2))
    made = (await client.post("/product/ivr-campaigns", json={**body, "start_at": soon}, headers=live)).json()
    assert made["status"] == "scheduled" and made["start_at"]
    placed = []

    async def fake_dial(*a):
        placed.append(a)

    async with client.session_factory() as s:
        await svc.tick(s, "https://api.test", datetime.now(UTC), fake_dial)  # too early
        assert (await client.get("/product/ivr-campaigns", headers=live)).json()[0]["status"] == "scheduled"
        await svc.tick(s, "https://api.test", datetime.now(UTC) + timedelta(hours=3), fake_dial)  # its time has come
    assert (await client.get("/product/ivr-campaigns", headers=live)).json()[0]["status"] in ("running", "done")


@pytest.mark.asyncio
async def test_ab_test_splits_calls_and_compares_results(client):
    h = bearer((await signup(client, "ab@x.com"))[1])
    a = (await client.post("/product/ivr", json={"name": "A"}, headers=h)).json()["id"]
    b = (await client.post("/product/ivr", json={"name": "B"}, headers=h)).json()["id"]
    for p in (a, b):
        await client.post(f"/product/ivr/{p}/status?status=live", headers=h)
    for bad in ({"with": a, "percent": 50, "goal": "transferred"}, {"with": b, "percent": 0, "goal": "transferred"}, {"with": b, "percent": 50, "goal": "nope"}, {"with": "ivr_nope", "percent": 50, "goal": "agent"}):
        assert (await client.patch(f"/product/ivr/{a}", json={"settings": {"ab": bad}}, headers=h)).status_code == 400
    ok = (await client.patch(f"/product/ivr/{a}", json={"settings": {"ab": {"with": b, "percent": 100 - 1, "goal": "voicemail"}}}, headers=h)).json()
    assert ok["settings"]["ab"]["with"] == b and ok["settings"]["ab"]["since"]
    ok = (await client.patch(f"/product/ivr/{a}", json={"settings": {"ab": {"with": b, "percent": 50, "goal": "voicemail"}}}, headers=h)).json()
    num_id, ws_id, org_id, num_row, cfg_id = await _number(client)
    async with client.session_factory() as s:
        menus = {m.public_id: m for m in (await s.execute(select(product_models.ProductIvrModel))).scalars()}
        since = datetime.fromisoformat(ok["settings"]["ab"]["since"])
        for i in range(40):  # 40 calls into A: 20 of them end in voicemail, and 40 into B: 36 do
            for ivr, hits in ((menus[a], 20), (menus[b], 36)):
                s.add(product_models.ProductIvrCallModel(ivr_id=ivr.id, workspace_id=ws_id, org_id=org_id, call_uuid=f"{ivr.public_id}-{i}", started_at=since + timedelta(seconds=i + 1),
                                                         outcome="voicemail" if i < hits else "hangup", seconds=30, trail=[], vars={}))
        await s.commit()
    res = (await client.get(f"/product/ivr/{a}/ab", headers=h)).json()
    assert [m["calls"] for m in res["menus"]] == [40, 40] and [m["hits"] for m in res["menus"]] == [20, 36] and res["leader"] == b and res["goal_label"] == "Left a message"
    # with the test on, calls into A are sometimes played B (the call is logged under the menu that was played)
    from api.product import ivr as ivr_mod
    import random

    async with client.session_factory() as s:
        ivr_a = (await s.execute(select(product_models.ProductIvrModel).where(product_models.ProductIvrModel.public_id == a))).scalar_one()
        seen = {(await ivr_mod.ab_pick(s, ivr_a)).public_id for _ in range(60)}
    assert seen == {a, b}
    assert (await client.patch(f"/product/ivr/{a}", json={"settings": {"ab": None}}, headers=h)).json()["settings"]["ab"] is None
    assert (await client.get(f"/product/ivr/{a}/ab", headers=h)).status_code == 404


@pytest.mark.asyncio
async def test_a_call_comes_with_a_transcript(client):
    h = bearer((await signup(client, "tr@x.com"))[1])
    pid = (await client.post("/product/ivr", json={"name": "T"}, headers=h)).json()["id"]
    num_id, ws_id, org_id, num_row, cfg_id = await _number(client)
    async with client.session_factory() as s:
        m = (await s.execute(select(product_models.ProductIvrModel))).scalar_one()
        s.add(product_models.ProductIvrCallModel(ivr_id=m.id, workspace_id=ws_id, org_id=org_id, call_uuid="tr-1", trail=[{"node": "main", "event": "start"}, {"node": "sales", "event": "key", "digits": "1"}], vars={"caller": "9"}))
        await s.commit()
    calls = (await client.get(f"/product/ivr/{pid}/calls", headers=h)).json()
    d = (await client.get(f"/product/ivr/calls/{calls[0]['id']}", headers=h)).json()
    assert d["transcript"].startswith("Menu (Main menu): Thank you") and "Caller pressed: 1" in d["transcript"] and d["steps"][0]["said"]


@pytest.mark.asyncio
async def test_a_menu_can_be_exported_and_imported_from_a_json_file(client):
    h = bearer((await signup(client, "json@x.com"))[1])
    pid = (await client.post("/product/ivr", json={"name": "Front desk"}, headers=h)).json()["id"]
    await client.patch(f"/product/ivr/{pid}", json={"settings": {"language": "hi-IN", "max_seconds": 600, "paused_message": "Back soon."}}, headers=h)
    exported = (await client.get(f"/product/ivr/{pid}/export", headers=h)).json()
    assert exported["name"] == "Front desk" and exported["flow"]["start"] and exported["settings"]["language"] == "hi-IN" and "outbound_number" not in exported["settings"]

    made = (await client.post("/product/ivr/import", json=exported, headers=h)).json()
    assert made["status"] == "draft" and made["name"] == "Front desk" and made["flow"] == exported["flow"] and made["settings"]["max_seconds"] == 600 and made["settings"]["language"] == "hi-IN"
    assert made["id"] != pid and made["problems"] == []
    bare = (await client.post("/product/ivr/import", json={"start": exported["flow"]["start"], "nodes": exported["flow"]["nodes"], "name": "Bare"}, headers=h)).json()
    assert bare["name"] == "Bare" and bare["flow"]["start"] == exported["flow"]["start"]
    # account-specific settings are left out, and a broken file is refused with a reason
    other = (await client.post("/product/ivr/import", json={**exported, "settings": {**exported["settings"], "outbound_number": "num_x", "ab": {"with": pid}}}, headers=h)).json()
    assert other["settings"]["outbound_number"] is None and other["settings"]["ab"] is None
    for bad in ({}, {"flow": {"start": "a", "nodes": {"a": {"type": "transfer", "number": "123"}}}}, {"flow": {"start": "zzz", "nodes": {}}}, {"flow": "nope"}):
        r = await client.post("/product/ivr/import", json=bad, headers=h)
        assert r.status_code in (400, 422), (bad, r.text)
    assert (await client.post("/product/ivr/import", json={"flow": {"start": "a", "nodes": {"a": {"type": "transfer", "number": "123"}}}}, headers=h)).json()["detail"]["code"] == "bad_menu"
    assert (await client.get(f"/product/ivr/{pid}/export", headers=bearer((await signup(client, "n@x.com"))[1]))).status_code == 404


# ---------------- the hard stop: the call is ended at the limit even if the caller says nothing ----------------
import sys  # noqa: E402
import types  # noqa: E402
from urllib.parse import parse_qs, urlparse  # noqa: E402

from api.db import db_client  # noqa: E402
from api.tasks import ivr_tasks  # noqa: E402


class _Phone:
    def __init__(self, fail_redirect=False, fail_all=False):
        self.moved: list[tuple[str, str]] = []
        self.hung: list[str] = []
        self.fail_redirect, self.fail_all = fail_redirect, fail_all

    async def redirect_call(self, uuid, url):
        if self.fail_redirect or self.fail_all:
            raise RuntimeError("provider said no")
        self.moved.append((uuid, url))

    async def hangup_call(self, uuid):
        if self.fail_all:
            raise RuntimeError("call is gone")
        self.hung.append(uuid)


async def _answered_call(client, limit, uuid="hs-1", email="a@x.com"):
    _, tok = await signup(client, email)
    h = bearer(tok)
    pid = (await client.post("/product/ivr", json={"name": "Limited"}, headers=h)).json()["id"]
    if limit:
        await client.patch(f"/product/ivr/{pid}", json={"settings": {"max_seconds": limit}}, headers=h)
    _, ws_id, org_id, num_row_id, cfg_id = await _number(client)
    await client.post(f"/product/ivr/{pid}/status?status=live", headers=h)

    async def answer():
        async with client.session_factory() as s:
            ivr = (await s.execute(select(product_models.ProductIvrModel))).scalar_one()
            return await ivr_mod.begin(s, ivr, org_id=org_id, number_id=num_row_id, config_id=cfg_id, call_uuid=uuid, from_number="+91", to_number="+14155550100", base="https://api.test")

    return pid, h, answer


@pytest.fixture(autouse=True)
def queued(monkeypatch):
    """Answering a menu call queues its hard stop: tests use a pretend queue so they never wait on a real one."""
    queued: list[tuple] = []

    async def enqueue_job(name, *args, defer_by=None):
        queued.append((name, args, defer_by))

    monkeypatch.setitem(sys.modules, "api.tasks.arq", types.SimpleNamespace(enqueue_job=enqueue_job))
    return queued


@pytest.mark.asyncio
async def test_the_hard_stop_is_queued_once_when_the_call_is_answered(client, queued):
    pid, h, answer = await _answered_call(client, 30)
    await answer()
    await answer()  # the provider asking again for the same call must not start a second timer
    assert queued == [("ivr_time_limit", ("hs-1", pid, "https://api.test"), 30)]


@pytest.mark.asyncio
async def test_no_limit_means_no_timer(client, queued):
    _, _, answer = await _answered_call(client, None, uuid="hs-2")
    await answer()
    assert queued == []


@pytest.mark.asyncio
async def test_the_hard_stop_plays_the_goodbye_then_ends_the_call(client, monkeypatch):
    pid, h, answer = await _answered_call(client, 30)
    body = await answer()
    path = ET.fromstring(body.split("?>", 1)[1]).find("GetInput").get("action").replace("https://api.test/api/v1", "")
    monkeypatch.setattr(db_client, "async_session", client.session_factory)
    phone = _Phone()

    async def provider(config_id, org_id):
        return phone

    import api.services.telephony.factory as factory

    monkeypatch.setattr(factory, "get_telephony_provider_by_id", provider)
    await ivr_tasks.ivr_time_limit({}, "hs-1", pid, "https://api.test")
    assert phone.moved == []  # the call is only seconds old: nothing happens
    async with client.session_factory() as s:
        c = (await s.execute(select(product_models.ProductIvrCallModel))).scalar_one()
        c.started_at = datetime.now(UTC) - timedelta(seconds=31)
        await s.commit()
    await ivr_tasks.ivr_time_limit({}, "hs-1", pid, "https://api.test")
    (uuid, url), = phone.moved
    q = parse_qs(urlparse(url).query)
    assert uuid == "hs-1" and url.startswith(f"https://api.test/api/v1/ivr/plivo/{pid}/step?") and ivr_mod.sig_ok(pid, q["k"][0], q["node"][0], int(q["tries"][0]), q["sig"][0])
    late = await client.post(url.replace("https://api.test/api/v1", ""), data={"CallUUID": "hs-1"})  # the provider fetches that address
    assert "time limit" in late.text and ET.fromstring(late.text.split("?>", 1)[-1]).find("Hangup") is not None
    assert (await client.get(f"/product/ivr/{pid}/calls", headers=h)).json()[0]["outcome"] == "time_limit"
    assert path  # the first step carried the normal limit too


@pytest.mark.asyncio
async def test_the_hard_stop_leaves_alone_calls_it_should_not_touch_and_survives_a_provider_failure(client, monkeypatch):
    pid, h, answer = await _answered_call(client, 30)
    await answer()
    monkeypatch.setattr(db_client, "async_session", client.session_factory)
    phone = _Phone()
    box = {"p": phone}

    async def provider(config_id, org_id):
        return box["p"]

    import api.services.telephony.factory as factory

    monkeypatch.setattr(factory, "get_telephony_provider_by_id", provider)

    async def age(outcome=None, limit=None):
        async with client.session_factory() as s:
            c = (await s.execute(select(product_models.ProductIvrCallModel))).scalar_one()
            c.started_at = datetime.now(UTC) - timedelta(seconds=40)
            if outcome:
                c.outcome = outcome
            if limit:
                ivr = (await s.execute(select(product_models.ProductIvrModel))).scalar_one()
                ivr.settings = {**(ivr.settings or {}), "max_seconds": limit}
            await s.commit()

    await age(outcome="agent")  # handed to an AI agent: its own maximum length applies
    await ivr_tasks.ivr_time_limit({}, "hs-1", pid, "https://api.test")
    await age(outcome="hangup")  # already ended
    await ivr_tasks.ivr_time_limit({}, "hs-1", pid, "https://api.test")
    await age(outcome="menu", limit=600)  # the limit was made longer meanwhile
    await ivr_tasks.ivr_time_limit({}, "hs-1", pid, "https://api.test")
    await ivr_tasks.ivr_time_limit({}, "no-such-call", pid, "https://api.test")
    assert phone.moved == [] and phone.hung == []
    await age(limit=30)
    box["p"] = _Phone(fail_redirect=True)  # the goodbye cannot be played: the call is ended anyway
    await ivr_tasks.ivr_time_limit({}, "hs-1", pid, "https://api.test")
    assert box["p"].hung == ["hs-1"]
    box["p"] = _Phone(fail_all=True)  # a call that already ended must not crash the worker
    await ivr_tasks.ivr_time_limit({}, "hs-1", pid, "https://api.test")


@pytest.mark.asyncio
async def test_creating_and_starting_a_campaign_answers_on_the_platforms_database_sessions(client):
    """Production sessions forget loaded values after a commit. Creating a campaign read them back to build the reply, so the campaign was saved
    (and its calls went out) while the screen said 'Something went wrong on our side'. The other tests use a forgiving session."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from api.product import deps

    _, tok = await signup(client, "strictcamp@x.com")
    h = bearer(tok)
    live = {**h, "X-Environment": "live"}
    pid = (await client.post("/product/ivr", json={"name": "Reminder"}, headers=h)).json()["id"]
    await client.post(f"/product/ivr/{pid}/status?status=live", headers=h)
    num_id, *_ = await _number(client)
    strict = async_sessionmaker(client.session_factory.kw["bind"], expire_on_commit=True)

    async def _strict_session():
        async with strict() as s:
            yield s

    app = client._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[deps.get_session] = _strict_session
    body = {"name": "Dues", "ivr_id": pid, "csv_text": CAMP_CSV, "timezone": "Asia/Kolkata", "number_id": num_id, "max_retries": 1, "retry_delay_minutes": 10,
            "slots": [{"day_of_week": 1, "start_time": "10:00", "end_time": "17:00"}], "consent_confirmed": True, "dnc_checked": True}
    made = await client.post("/product/ivr-campaigns", json=body, headers=live)
    assert made.status_code == 201 and made.json()["total"] == 2
    cid = made.json()["id"]
    for action, status in (("start", "running"), ("pause", "paused"), ("resume", "running")):
        r = await client.post(f"/product/ivr-campaigns/{cid}/{action}", headers=live)
        assert r.status_code == 200 and r.json()["status"] == status


# ---------------- hard cut, voicemail kept, real call end, answer wait ----------------
def _xml_root(body):
    return ET.fromstring(body.split("?>", 1)[1])


def test_the_new_settings_are_checked_and_the_wait_reaches_the_phone_network():
    s = ivr_mod.clean_settings({"hard_cut_seconds": 45, "input_wait": 15, "no_retry": True}, dict(ivr_mod.DEFAULT_SETTINGS))
    assert (s["hard_cut_seconds"], s["input_wait"], s["no_retry"]) == (45, 15, True)
    assert ivr_mod.DEFAULT_SETTINGS["input_wait"] == 10 and ivr_mod.DEFAULT_SETTINGS["hard_cut_seconds"] is None and ivr_mod.DEFAULT_SETTINGS["no_retry"] is False
    for bad in ({"hard_cut_seconds": 2}, {"hard_cut_seconds": "x"}, {"input_wait": 1}, {"input_wait": 61}, {"input_wait": True}):
        with pytest.raises(eng.FlowError):
            ivr_mod.clean_settings(bad, dict(ivr_mod.DEFAULT_SETTINGS))
    assert ivr_mod.clean_settings({"hard_cut_seconds": None}, s)["hard_cut_seconds"] is None
    st = eng.step(FLOW, "menu") if "menu" in FLOW["nodes"] else eng.step(FLOW, FLOW["start"])
    gather = next((st for st in [eng.step(FLOW, k) for k in FLOW["nodes"]] if st.then.get("kind") == "gather"), None)
    assert gather is not None
    for wait, want in ((None, "10"), (25, "25")):
        body = ivr_mod.xml(gather, {**ivr_mod.DEFAULT_SETTINGS, **({"input_wait": wait} if wait else {})}, "https://api.test", "pid")
        assert _xml_root(body).find("GetInput").get("executionTimeout") == want
    rec = ivr_mod.xml(eng.Step(then={"kind": "record", "node": "vm", "seconds": 60, "prompt": "Leave a message"}), ivr_mod.DEFAULT_SETTINGS, "https://api.test", "pid")
    r = _xml_root(rec).find("Record")
    assert "/step?k=recorded" in r.get("callbackUrl") or "k=recorded" in r.get("callbackUrl")  # a message cut mid-way still reaches us


@pytest.mark.asyncio
async def test_do_not_retry_ends_the_menu_after_one_silence(client):
    pid, h, answer = await _answered_call(client, None)
    await client.patch(f"/product/ivr/{pid}", json={"settings": {"no_retry": True}}, headers=h)
    body = await answer()
    root = _xml_root(body)
    again = root.find("Redirect").text  # what Plivo asks for when nobody answers
    path = again.replace("https://api.test/api/v1", "")
    r = await client.post(path, data={"CallUUID": "hs-1"})
    assert r.status_code == 200 and _xml_root(r.text).find("GetInput") is None  # no second try
    root2 = _xml_root(r.text)
    assert root2.find("Hangup") is not None or root2.find("Redirect") is not None or root2.find("Dial") is not None or root2.find("Record") is not None


@pytest.mark.asyncio
async def test_a_hard_cut_drops_the_line_with_no_goodbye_and_keeps_the_voicemail(client, monkeypatch):
    pid, h, answer = await _answered_call(client, None)
    await client.patch(f"/product/ivr/{pid}", json={"settings": {"hard_cut_seconds": 30}}, headers=h)
    await answer()
    monkeypatch.setattr(db_client, "async_session", client.session_factory)
    phone = _Phone()

    async def provider(config_id, org_id):
        return phone

    import api.services.telephony.factory as factory

    monkeypatch.setattr(factory, "get_telephony_provider_by_id", provider)
    async with client.session_factory() as s:
        c = (await s.execute(select(product_models.ProductIvrCallModel))).scalar_one()
        c.started_at = datetime.now(UTC) - timedelta(seconds=31)
        c.outcome = "voicemail"  # the caller is leaving a message when the line is cut
        await s.commit()
    await ivr_tasks.ivr_time_limit({}, "hs-1", pid, "https://api.test", True)
    assert phone.hung == ["hs-1"] and phone.moved == []  # dropped at once: no goodbye is played
    await ivr_tasks.ivr_time_limit({}, "hs-1", pid, "https://api.test", True)
    assert phone.hung == ["hs-1"]  # only once
    # the phone network then reports the part of the message that was recorded: it is kept and playable
    path = ivr_mod.make_url("https://api.test", pid)("recorded", "vm", 0).replace("https://api.test/api/v1", "")
    r = await client.post(path, data={"CallUUID": "hs-1", "RecordUrl": "https://rec.test/partial.mp3"})
    assert r.status_code == 200
    detail = (await client.get("/product/ivr/calls", headers=h)).json()[0]
    assert detail["outcome"] == "voicemail" and detail["voicemail_url"] == "https://rec.test/partial.mp3"
    call = (await client.get(f"/product/ivr/calls/{detail['id']}", headers=h)).json()
    assert any(s["event"] == "hard_cut" for s in call["steps"])
    import httpx

    class Reply:
        headers = {"content-type": "audio/mpeg"}
        content = b"ID3audio"

        def raise_for_status(self):
            pass

    class Http:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url): assert url == "https://rec.test/partial.mp3"; return Reply()

    monkeypatch.setattr(httpx, "AsyncClient", Http)
    played = await client.get(f"/product/ivr/calls/{detail['id']}/voicemail", headers=h)
    assert played.status_code == 200 and played.headers["content-type"].startswith("audio/") and played.content == b"ID3audio"


@pytest.mark.asyncio
async def test_a_hard_cut_that_is_due_when_the_phone_asks_for_the_next_step_hangs_up_silently(client):
    pid, h, answer = await _answered_call(client, None)
    await client.patch(f"/product/ivr/{pid}", json={"settings": {"hard_cut_seconds": 30, "max_seconds": 600}}, headers=h)
    body = await answer()
    async with client.session_factory() as s:
        c = (await s.execute(select(product_models.ProductIvrCallModel))).scalar_one()
        c.started_at = datetime.now(UTC) - timedelta(seconds=40)
        await s.commit()
    gi = _xml_root(body).find("GetInput")
    r = await client.post(gi.get("action").replace("https://api.test/api/v1", ""), data={"CallUUID": "hs-1", "Digits": "1"})
    root = _xml_root(r.text)
    assert root.find("Hangup") is not None and root.find("Speak") is None and root.find("Play") is None
    assert (await client.get("/product/ivr/calls", headers=h)).json()[0]["outcome"] == "hard_cut"


class _Line:
    """A pretend phone provider: which calls are on the line, and its own record of how long a finished call lasted."""

    def __init__(self, live, seconds):
        self.live, self.seconds, self.asked = live, seconds, 0

    async def live_call_ids(self):
        self.asked += 1
        return list(self.live)

    async def call_record(self, uuid):
        return {"seconds": self.seconds, "ended_at": None} if self.seconds is not None else None

    async def recording_for(self, uuid):
        return "https://rec.test/found.mp3"


@pytest.mark.asyncio
async def test_a_call_leaves_live_calls_the_moment_the_phone_provider_says_it_ended_and_is_billed_for_its_real_length(client, monkeypatch):
    pid, h, answer = await _answered_call(client, None)
    await answer()
    line = _Line(live=["hs-1"], seconds=None)

    async def provider_for(config_id, org_id):
        return line

    monkeypatch.setattr(ivr_mod, "provider_for", provider_for)
    ivr_mod._live_cache.clear()
    assert [c["id"] for c in (await client.get("/product/ivr/live", headers=h)).json()] != []  # still on the line
    line.live = []
    ivr_mod._live_cache.clear()
    assert (await client.get("/product/ivr/live", headers=h)).json() == []  # cut: gone at once, not after 90 seconds
    # not ready yet: nothing is billed
    client.wallet.balance = 100.0
    async with client.session_factory() as s:
        c = (await s.execute(select(product_models.ProductIvrCallModel))).scalar_one()
        c.started_at = datetime.now(UTC) - timedelta(minutes=2)
        c.last_at = datetime.now(UTC) - timedelta(seconds=10)  # quiet for 10 s: far inside the old 90 s wait
        await s.commit()
        assert await ivr_mod.charge_calls(s, client.wallet) == 0
        line.seconds = 28  # what the phone log shows for the call
        ivr_mod._live_cache.clear()
        assert await ivr_mod.charge_calls(s, client.wallet) == 1
        c = (await s.execute(select(product_models.ProductIvrCallModel))).scalar_one()
        assert c.ended_at is not None and c.seconds == 28 and c.billed and ivr_mod.duration_seconds(c) == 28
    # when the provider can't be asked the old rule still applies
    async def broken(config_id, org_id):
        raise RuntimeError("down")

    monkeypatch.setattr(ivr_mod, "provider_for", broken)
    ivr_mod._live_cache.clear()
    assert await ivr_mod.live_ids(1, 1) is None


@pytest.mark.asyncio
async def test_a_voicemail_that_never_arrived_is_fetched_from_the_phone_provider(client, monkeypatch):
    pid, h, answer = await _answered_call(client, None)
    await answer()
    line = _Line(live=[], seconds=20)

    async def provider_for(config_id, org_id):
        return line

    monkeypatch.setattr(ivr_mod, "provider_for", provider_for)
    ivr_mod._live_cache.clear()
    async with client.session_factory() as s:
        c = (await s.execute(select(product_models.ProductIvrCallModel))).scalar_one()
        c.outcome, c.last_at = "voicemail", datetime.now(UTC) - timedelta(seconds=10)
        await s.commit()
        assert await ivr_mod.reconcile(s, [c]) == 1
        assert c.voicemail_url == "https://rec.test/found.mp3" and c.seconds == 20


@pytest.mark.asyncio
async def test_the_export_is_a_tidy_spreadsheet_that_counts_silences_once(client):
    from io import BytesIO

    from openpyxl import load_workbook

    pid, h, answer = await _answered_call(client, None)
    await answer()
    async with client.session_factory() as s:
        c = (await s.execute(select(product_models.ProductIvrCallModel))).scalar_one()
        c.trail = [*c.trail, *({"at": "2026-12-14T10:00:00+00:00", "node": c.trail[0]["node"], "event": "no_input"} for _ in range(3))]
        c.outcome, c.voicemail_url, c.seconds = "menu", "https://rec.test/x.mp3", 75
        await s.commit()
    r = await client.get("/product/ivr/calls/export", headers=h)
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    wb = load_workbook(BytesIO(r.content))
    ws = wb["Calls"]
    head = [c.value for c in ws[1]]
    row = dict(zip(head, [c.value for c in ws[2]]))
    assert row["What the caller did"] == "No response x3" and row["What happened"] == "Hung up in the menu" and row["Length (min:sec)"] == "1:15" and row["Seconds"] == 75
    assert row["Voicemail"] == "Listen" and ws.cell(row=2, column=head.index("Voicemail") + 1).hyperlink.target == "https://rec.test/x.mp3"
    assert "(no answer)" not in str([c.value for c in ws[2]]) and wb["Summary"]["B2"].value == 1


def test_an_empty_end_the_call_step_hangs_up_without_saying_anything():
    flow = eng.clean({"start": "bye", "nodes": {"bye": {"type": "hangup", "say": ""}}})
    st = eng.step(flow, "bye")
    assert st.say == [] and st.then == {"kind": "hangup"}


@pytest.mark.parametrize("no_retry,silent", [(True, True), (False, False)])
async def test_dont_ask_again_cuts_the_call_without_reading_anything(no_retry, silent):
    from types import SimpleNamespace

    class _S:
        async def commit(self):
            pass

    flow = eng.clean({"start": "m", "nodes": {"m": {"type": "menu", "say": "Press 1", "retries": 0, "options": {"1": "b"}}, "b": {"type": "hangup"}}})
    ivr = SimpleNamespace(flow=flow, public_id="ivr_x", settings={"no_retry": no_retry})
    call = SimpleNamespace(to_number="+1", trail=[], vars={}, outcome="menu", started_at=datetime.now(UTC), last_at=None)
    st, body = await ivr_mod.carry_on(_S(), ivr, call, "noinput", "m", 0, {}, "https://api.test")
    assert st.then["kind"] == "hangup" and ("<Speak" not in body) is silent


@pytest.mark.asyncio
async def test_the_end_of_an_outgoing_call_does_not_start_the_menu_again(client, monkeypatch):
    """Plivo reports the hang-up to the answer address. That must end the call, and an unanswered call must not become a call at all."""
    from sqlalchemy import select

    from api.db import product_models as pm

    _, tok = await signup(client, "hangup@x.com")
    h = bearer(tok)
    pid = (await client.post("/product/ivr", json={"name": "Ends"}, headers=h)).json()["id"]
    async with client.session_factory() as s:
        row = await s.scalar(select(pm.ProductIvrModel).where(pm.ProductIvrModel.public_id == pid))
        row.status = "live"
        await s.commit()
    path = ivr_mod.start_url("", pid, 1, 1).removeprefix("/api/v1")
    Call = pm.ProductIvrCallModel

    r = await client.post(path, data={"CallUUID": "never", "Event": "Hangup", "CallStatus": "no-answer"})
    assert r.status_code == 200 and "<Speak" not in r.text
    async with client.session_factory() as s:
        assert await s.scalar(select(Call).where(Call.call_uuid == "never")) is None
        ivr = await s.scalar(select(pm.ProductIvrModel).where(pm.ProductIvrModel.public_id == pid))
        s.add(Call(ivr_id=ivr.id, workspace_id=ivr.workspace_id, org_id=1, call_uuid="done", from_number="+919800000001", to_number="+911", trail=[], vars={}, outcome="hangup"))
        await s.commit()

    r = await client.post(path, data={"CallUUID": "done", "Event": "Hangup", "CallStatus": "completed", "Duration": "23"})
    assert r.status_code == 200 and "<Speak" not in r.text
    async with client.session_factory() as s:
        c = await s.scalar(select(Call).where(Call.call_uuid == "done"))
        assert c.ended_at is not None and c.seconds == 23 and c.outcome == "hangup" and c.trail == []


def test_kajal_menus_are_spoken_by_aditi_on_the_phone():
    body = ivr_mod.xml(eng.Step(say=["Hello"]), {**ivr_mod.DEFAULT_SETTINGS, "voice": "Polly.Kajal"}, "https://api.test", "ivr_x")
    assert "Polly.Aditi" in body and "Kajal" not in body


@pytest.mark.asyncio
async def test_inbound_and_outbound_menus_start_differently(client):
    _, tok = await signup(client, "kinds@x.com")
    h = bearer(tok)
    a = (await client.post("/product/ivr", json={"name": "In"}, headers=h)).json()
    b = (await client.post("/product/ivr", json={"name": "Out", "kind": "outbound"}, headers=h)).json()
    assert a["flow"]["start"] == "hours" and a["settings"]["kind"] == "inbound"
    assert b["flow"]["start"] == "main" and b["settings"]["kind"] == "outbound" and b["problems"] == []
    assert (await client.post("/product/ivr", json={"name": "Bad", "kind": "sideways"}, headers=h)).status_code == 422


DEEP = {"start": "main", "nodes": {
    "main": {"type": "menu", "label": "Main", "say": "Pick one", "retries": 1, "invalid": "Wrong key.", "on_fail": "fail", "options": {"1": "info", "2": "ask", "3": "vm", "4": "desk"}},
    "info": {"type": "say", "label": "Info", "say": "Here is the info.", "next": "bye"},
    "ask": {"type": "collect", "label": "Ask", "say": "Type your code", "digits": 4, "var": "code", "next": "echo"},
    "echo": {"type": "say", "label": "Echo", "say": "You typed {{code}}", "next": "quiet"},
    "quiet": {"type": "hangup", "label": "Quiet", "say": ""},
    "vm": {"type": "voicemail", "label": "VM", "say": "Speak now", "seconds": 20, "next": "bye"},
    "desk": {"type": "transfer", "label": "Desk", "number": "+919876543210", "fail_say": "Nobody is free.", "on_fail": "bye"},
    "fail": {"type": "say", "label": "Fail", "say": "We could not reach you.", "next": "bye"},
    "bye": {"type": "hangup", "label": "Bye", "say": "See you."},
}}


@pytest.mark.asyncio
@pytest.mark.parametrize("name,steps,expect", [
    ("press 1", [("input", {"Digits": "1"})], ["Here is the info.", "See you.", "<Hangup/>"]),
    ("press 2 and type", [("input", {"Digits": "2"}), ("input", {"Digits": "4821"})], ["You typed 4 8 2 1", "<Hangup/>"]),
    ("press 3 voicemail", [("input", {"Digits": "3"}), ("record", {"RecordUrl": "https://rec.test/a.mp3"})], ["message has been recorded", "See you.", "<Hangup/>"]),
    ("press 4 transfer", [("input", {"Digits": "4"})], ["<Dial", "919876543210"]),
    ("wrong key asks again", [("input", {"Digits": "7"})], ["<GetInput", "Pick one"]),
    ("wrong twice", [("input", {"Digits": "7"}), ("input", {"Digits": "7"})], ["We could not reach you.", "<Hangup/>"]),
    ("silent asks again", [("noinput", {})], ["<GetInput"]),
    ("silent twice", [("noinput", {}), ("noinput", {})], ["We could not reach you.", "<Hangup/>"]),
])
async def test_deep_every_path_through_a_real_menu_over_the_phone_callbacks(client, name, steps, expect):
    import re
    from html import unescape
    from urllib.parse import urlsplit

    from sqlalchemy import select

    from api.db import product_models as pm

    _, tok = await signup(client, "deep@x.com")
    h = bearer(tok)
    pid = (await client.post("/product/ivr", json={"name": "Deep"}, headers=h)).json()["id"]
    assert (await client.patch(f"/product/ivr/{pid}", json={"flow": DEEP}, headers=h)).status_code == 200
    async with client.session_factory() as s:
        row = await s.scalar(select(pm.ProductIvrModel).where(pm.ProductIvrModel.public_id == pid))
        row.status = "live"
        await s.commit()
    r = await client.post(ivr_mod.start_url("", pid, 1, 1).removeprefix("/api/v1"), data={"CallUUID": "deep", "Event": "StartApp", "From": "911", "To": "919800000001"})
    assert r.status_code == 200 and "Pick one" in r.text
    for kind, form in steps:
        urls = [unescape(u) for u in re.findall(r'action="([^"]+)"', r.text) + re.findall(r"<Redirect[^>]*>([^<]+)</Redirect>", r.text)]
        url = urlsplit(next(u for u in urls if f"k={kind}&" in u or u.endswith(f"k={kind}")))
        r = await client.post(f"{url.path.removeprefix('/api/v1')}?{url.query}", data={"CallUUID": "deep", **form})
        assert r.status_code == 200, (name, kind)
    for part in expect:
        assert part in r.text, (name, part, r.text)
