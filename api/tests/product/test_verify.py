"""The WhatsApp number check before the sign-up bonus, and who may use Google voices."""

import pytest_asyncio

from api.product import phone_verify as pv
from api.product import voices
from api.tests.product.support import bearer, make_client, signup


@pytest_asyncio.fixture
async def client(monkeypatch):
    async with make_client(monkeypatch) as c:
        yield c


class Sender:
    def __init__(self):
        self.sent = []
        self.fail = False

    async def send(self, phone, code):
        if self.fail:
            raise RuntimeError("down")
        self.sent.append((phone, code))


def use_sender(client):
    s = Sender()
    client._transport.app.dependency_overrides[pv.get_sender] = lambda: s
    return s


async def test_without_a_whatsapp_sender_nobody_is_asked_and_the_bonus_is_given(client):
    h = bearer((await signup(client, "a@x.com"))[1])
    st = (await client.get("/product/verify", headers=h)).json()
    assert st["required"] is False
    await client.get("/product/billing/summary", headers=h)
    assert client.wallet.balance == 100.0


async def test_the_bonus_waits_for_a_verified_whatsapp_number_and_a_number_works_once(client, monkeypatch):
    monkeypatch.setenv("PRODUCT_REQUIRE_PHONE_VERIFY", "1")
    sender = use_sender(client)
    h = bearer((await signup(client, "a@x.com"))[1])
    st = (await client.get("/product/verify", headers=h)).json()
    assert st["required"] and not st["verified"] and st["bonus"] == 100.0
    await client.get("/product/billing/summary", headers=h)
    assert client.wallet.balance == 0.0  # no free money yet

    assert (await client.post("/product/verify/start", headers=h, json={"phone": "12345678"})).status_code == 400
    assert (await client.post("/product/verify/check", headers=h, json={"code": "123456"})).json()["detail"]["code"] == "no_code"
    started = (await client.post("/product/verify/start", headers=h, json={"phone": "+91 98111-12222"})).json()
    assert sender.sent[0][0] == "919811112222" and started["pending_phone"] and "98111" not in started["pending_phone"]
    assert (await client.post("/product/verify/start", headers=h, json={"phone": "9811112222"})).status_code == 429  # asked again too soon
    code = sender.sent[0][1]
    wrong = "000000" if code != "000000" else "111111"
    assert (await client.post("/product/verify/check", headers=h, json={"code": wrong})).json()["detail"]["code"] == "wrong_code"
    ok = (await client.post("/product/verify/check", headers=h, json={"code": code})).json()
    assert ok["verified"] and not ok["required"] and ok["phone"].endswith("2222")
    assert client.wallet.balance == 100.0  # the bonus arrives as soon as the number is verified
    await client.get("/product/billing/summary", headers=h)
    assert client.wallet.balance == 100.0  # and only once

    # the same number cannot collect a second bonus on another account
    h2 = bearer((await signup(client, "b@x.com"))[1])
    clash = await client.post("/product/verify/start", headers=h2, json={"phone": "+919811112222"})
    assert clash.status_code == 409 and clash.json()["detail"]["code"] == "phone_in_use"


async def test_five_wrong_codes_lock_the_code_and_a_failed_send_is_explained(client, monkeypatch):
    monkeypatch.setenv("PRODUCT_REQUIRE_PHONE_VERIFY", "1")
    sender = use_sender(client)
    h = bearer((await signup(client, "a@x.com"))[1])
    sender.fail = True
    bad = await client.post("/product/verify/start", headers=h, json={"phone": "9811112222"})
    assert bad.status_code == 502 and bad.json()["detail"]["code"] == "send_failed"
    sender.fail = False
    await client.post("/product/verify/start", headers=h, json={"phone": "9811112222"})
    code = sender.sent[-1][1]
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        await client.post("/product/verify/check", headers=h, json={"code": wrong})
    locked = await client.post("/product/verify/check", headers=h, json={"code": code})
    assert locked.status_code == 429 and locked.json()["detail"]["code"] == "too_many_tries"


async def test_older_workspaces_are_never_asked(client, monkeypatch):
    monkeypatch.setenv("PRODUCT_REQUIRE_PHONE_VERIFY", "1")
    monkeypatch.setenv("PRODUCT_PHONE_VERIFY_FROM", "2099-01-01")
    h = bearer((await signup(client, "a@x.com"))[1])
    assert (await client.get("/product/verify", headers=h)).json()["required"] is False


async def test_google_voices_are_only_for_the_allowed_accounts(client, monkeypatch):
    monkeypatch.setenv("PRODUCT_VOICE_ENGINES", "inworld,google")
    mine = bearer((await signup(client, "thewalkingjumbo@gmail.com"))[1])
    team = bearer((await signup(client, "ana@twjlabs.com"))[1])
    other = bearer((await signup(client, "b@x.com"))[1])
    allv = (await client.get("/product/voices", headers=mine)).json()
    gid = next(v["id"] for v in allv if voices.find(v["id"]).engine == "google")
    assert any(voices.find(v["id"]).engine == "google" for v in (await client.get("/product/voices", headers=team)).json())
    assert not any(voices.find(v["id"]).engine == "google" for v in (await client.get("/product/voices", headers=other)).json())
    assert any(voices.find(v["id"]).engine == "inworld" for v in (await client.get("/product/voices", headers=other)).json())  # everyone else keeps the other voices
    assert (await client.put(f"/product/voices/{gid}/favorite", headers=other)).status_code == 404
    assert (await client.put(f"/product/voices/{gid}/favorite", headers=team)).status_code == 200
    assert voices.can_use(voices.find(gid), "THEWALKINGJUMBO@gmail.com") and not voices.can_use(voices.find(gid), "x@evil-twjlabs.com")


async def test_only_the_platform_owner_sees_the_admin_area_and_can_adjust_balances(client):
    from sqlalchemy import select

    from api.db.models import UserModel

    # nobody can claim the admin address by signing up
    r = await client.post("/product/auth/signup", json={"email": "admin@twjlabs.com", "password": "Secret-pass-1", "name": "X"})
    assert r.status_code == 400

    cust = bearer((await signup(client, "cust@x.com"))[1])
    assert (await client.get("/product/admin/overview", headers=cust)).status_code == 403
    assert (await client.get("/product/me", headers=cust)).json()["is_admin"] is False

    # an account that only has the right email, without superuser rights, is still refused
    owner = bearer((await signup(client, "boss@twjlabs.com"))[1])
    import os
    os.environ["PRODUCT_ADMIN_EMAILS"] = "boss@twjlabs.com"
    try:
        assert (await client.get("/product/admin/overview", headers=owner)).status_code == 403
        async with client.session_factory() as s:
            u = (await s.execute(select(UserModel).where(UserModel.email == "boss@twjlabs.com"))).scalar_one()
            u.is_superuser = True
            await s.commit()
        assert (await client.get("/product/me", headers=owner)).json()["is_admin"] is True
        ov = (await client.get("/product/admin/overview", headers=owner)).json()
        assert ov["workspaces"] >= 2 and ov["users"] >= 2
        lst = (await client.get("/product/admin/workspaces?q=cust@x.com", headers=owner)).json()
        assert lst["total"] == 1 and lst["workspaces"][0]["owner"] == "cust@x.com"
        wid = lst["workspaces"][0]["id"]
        det = (await client.get(f"/product/admin/workspaces/{wid}", headers=owner)).json()
        assert det["members"][0]["email"] == "cust@x.com"
        before = client.wallet.balance
        out = (await client.post(f"/product/admin/workspaces/{wid}/balance", headers=owner, json={"amount": 50, "note": "goodwill"})).json()
        assert out["balance"] == before + 50
        assert (await client.post(f"/product/admin/workspaces/{wid}/balance", headers=owner, json={"amount": 0, "note": "nothing"})).status_code == 400
        assert (await client.post(f"/product/admin/workspaces/{wid}/balance", headers=cust, json={"amount": 5, "note": "sneaky"})).status_code == 403
        # the owner picks how this customer is billed: voice every 30 or 60 seconds, IVR 30, 60 or "customer chooses"
        assert det["voice_pulse"] == 60 and det["ivr_pulse"] is None
        c = (await client.put(f"/product/admin/workspaces/{wid}/billing-cycle", headers=owner, json={"voice": 30, "ivr": 30, "set_ivr": True})).json()
        assert c == {"voice_pulse": 30, "ivr_pulse": 30}
        assert (await client.get(f"/product/admin/workspaces/{wid}", headers=owner)).json()["voice_pulse"] == 30
        assert (await client.put(f"/product/admin/workspaces/{wid}/billing-cycle", headers=owner, json={"ivr": None, "set_ivr": True})).json()["ivr_pulse"] is None
        assert (await client.put(f"/product/admin/workspaces/{wid}/billing-cycle", headers=owner, json={"voice": 45})).status_code == 400
        assert (await client.put(f"/product/admin/workspaces/{wid}/billing-cycle", headers=cust, json={"voice": 30})).status_code == 403
    finally:
        os.environ.pop("PRODUCT_ADMIN_EMAILS", None)


async def test_the_code_goes_by_sms_when_whatsapp_fails(monkeypatch):
    import httpx

    from api.product import phone_verify as pv

    seen = []

    def handler(req):
        seen.append(req)
        if "facebook" in str(req.url):
            return httpx.Response(400, json={"error": "not a WhatsApp number"})
        return httpx.Response(200, json={"id": "m1"})

    monkeypatch.setenv("PRODUCT_WA_OTP_PHONE_ID", "1")
    monkeypatch.setenv("PRODUCT_WA_OTP_TOKEN", "t")
    sender = pv.OtpSender(transport=httpx.MockTransport(handler))
    monkeypatch.delenv("PRODUCT_SMS_OTP_KEY", raising=False)
    try:
        await sender.send("919811112222", "123456")
        raise AssertionError("should fail without an SMS key")
    except RuntimeError:
        pass
    monkeypatch.setenv("PRODUCT_SMS_OTP_KEY", "sm_test")
    assert await sender.send("919811112222", "123456") == "sms"
    sms = seen[-1]
    assert str(sms.url) == "https://api.startmessaging.com/otp/send" and sms.headers["X-API-Key"] == "sm_test"
    import json

    assert json.loads(sms.content) == {"phoneNumber": "+919811112222", "variables": {"otp": "123456"}}


async def test_the_platform_owner_can_give_a_customer_a_testing_number_and_take_it_back(client, monkeypatch):
    import os

    from sqlalchemy import select

    from api.db import models
    from api.db.models import UserModel
    from api.product import number_providers as providers

    linked = []

    class Carrier:
        name = "plivo"

        async def link_existing(self, number, url):
            linked.append((number, url))

    monkeypatch.setattr(providers, "live_config", lambda: ("plivo", {"auth_id": "x", "auth_token": "y", "from_numbers": []}))
    monkeypatch.setattr(providers, "provider_for", lambda env: Carrier())
    cust = bearer((await signup(client, "client@x.com"))[1])
    owner = bearer((await signup(client, "boss@twjlabs.com"))[1])
    os.environ["PRODUCT_ADMIN_EMAILS"] = "boss@twjlabs.com"
    try:
        async with client.session_factory() as s:
            (await s.execute(select(UserModel).where(UserModel.email == "boss@twjlabs.com"))).scalar_one().is_superuser = True
            await s.commit()
        wid = (await client.get("/product/admin/workspaces?q=client@x.com", headers=owner)).json()["workspaces"][0]["id"]
        url = f"/product/admin/workspaces/{wid}/numbers"
        assert (await client.post(url, json={"number": "98765"}, headers=cust)).status_code in (403, 422)  # a customer cannot give numbers, and a bad number is refused
        assert (await client.post(url, json={"number": "+14155550199"}, headers=cust)).status_code == 403
        made = (await client.post(url, json={"number": "+14155550199"}, headers=owner)).json()
        assert made["number"] == "+14155550199" and linked and linked[0][0] == "+14155550199"
        assert (await client.post(url, json={"number": "+14155550199"}, headers=owner)).json()["detail"]["code"] == "number_taken"  # one number, one account
        got = (await client.get(url, headers=owner)).json()
        assert [n["number"] for n in got["numbers"]] == ["+14155550199"] and got["numbers"][0]["granted"] and "Nothing answers this number yet." in got["numbers"][0]["issues"]
        mine = (await client.get("/product/numbers", headers={**cust, "X-Environment": "live"})).json()  # the customer sees it, with no rent
        assert [n["number"] for n in mine] == ["+14155550199"] and mine[0]["monthly"] == 0
        assert (await client.delete(f"{url}/{made['id']}", headers=owner)).status_code == 204
        assert (await client.get(url, headers=owner)).json()["numbers"] == []
        assert (await client.delete(f"{url}/{made['id']}", headers=owner)).status_code == 404
    finally:
        os.environ.pop("PRODUCT_ADMIN_EMAILS", None)


async def test_the_platform_owner_can_see_and_fix_a_customers_numbers_for_support(client, monkeypatch):
    import os

    from sqlalchemy import select

    from api.db import models
    from api.db.models import UserModel

    from api.product import ivr_router

    client._transport.app.include_router(ivr_router.router)
    cust = bearer((await signup(client, "help@x.com"))[1])
    owner = bearer((await signup(client, "boss2@twjlabs.com"))[1])
    os.environ["PRODUCT_ADMIN_EMAILS"] = "boss2@twjlabs.com"
    try:
        async with client.session_factory() as s:
            (await s.execute(select(UserModel).where(UserModel.email == "boss2@twjlabs.com"))).scalar_one().is_superuser = True
            from api.db import product_models

            await s.commit()
        wid = (await client.get("/product/admin/workspaces?q=help@x.com", headers=owner)).json()["workspaces"][0]["id"]
        async with client.session_factory() as s:
            w = (await s.execute(select(product_models.ProductWorkspaceModel).where(product_models.ProductWorkspaceModel.public_id == wid))).scalar_one()
            cfg = models.TelephonyConfigurationModel(organization_id=w.live_org_id, name="c", provider="plivo", credentials={})
            s.add(cfg)
            await s.flush()
            row = models.TelephonyPhoneNumberModel(organization_id=w.live_org_id, telephony_configuration_id=cfg.id, address="+14155550177", address_normalized="+14155550177", address_type="pstn",
                                                   is_active=False, extra_metadata={"kind": "local", "carrier": "plivo", "fallback": "+919800000001", "hours": {"enabled": True}})
            s.add(row)
            await s.commit()
            nid = row.id
        h = {**cust, "X-Environment": "live"}
        menu = (await client.post("/product/ivr", json={"name": "Front"}, headers=h)).json()["id"]
        url = f"/product/admin/workspaces/{wid}/numbers"
        got = (await client.get(url, headers=owner)).json()
        n = got["numbers"][0]
        assert n["carrier"] == "plivo" and n["fallback"] == "+919800000001" and n["hours"] is True and any("switched off" in i for i in n["issues"]) and got["menus"][0]["id"] == menu
        assert (await client.patch(f"{url}/{nid}", json={"active": True}, headers=cust)).status_code == 403
        assert (await client.patch(f"{url}/{nid}", json={"answer": "ivr:ivr_nope"}, headers=owner)).json()["detail"]["code"] == "ivr_not_found"
        fixed = (await client.patch(f"{url}/{nid}", json={"active": True, "answer": f"ivr:{menu}", "clear_fallback": True, "clear_hours": True}, headers=owner)).json()
        assert fixed["active"] and fixed["ivr_id"] == menu and fixed["fallback"] is None and fixed["hours"] is False
        assert (await client.get("/product/numbers", headers=h)).json()[0]["ivr_id"] == menu  # the customer sees the same fix
        gone = (await client.patch(f"{url}/{nid}", json={"answer": ""}, headers=owner)).json()
        assert gone["ivr_id"] is None and "Nothing answers this number yet." in gone["issues"]
    finally:
        os.environ.pop("PRODUCT_ADMIN_EMAILS", None)


async def test_the_platform_owner_can_email_customers_and_resend_is_a_mail_option(client, monkeypatch):
    import os

    from sqlalchemy import select

    from api.db.models import UserModel
    from api.product import emailer

    # Resend: only when a key and a sender are set, and a failure never raises
    monkeypatch.setenv("PRODUCT_RESEND_API_KEY", "re_test")
    monkeypatch.setenv("PRODUCT_EMAIL_FROM", "Swarvo <hello@x.com>")
    r = emailer.ResendMailer()
    posted = []

    async def post(payload):
        posted.append(payload)
        return 200

    monkeypatch.setattr(r, "_post", post)
    assert r.enabled and await r.send("a@b.com", "Hi", "text", "<p>html</p>") and posted[0]["to"] == ["a@b.com"] and posted[0]["from"] == "Swarvo <hello@x.com>"

    async def boom(payload):
        raise RuntimeError("down")

    monkeypatch.setattr(r, "_post", boom)
    assert await r.send("a@b.com", "Hi", "t") is False
    monkeypatch.delenv("PRODUCT_RESEND_API_KEY")
    assert emailer.ResendMailer().enabled is False

    cust = bearer((await signup(client, "reader@x.com"))[1])
    owner = bearer((await signup(client, "boss3@twjlabs.com"))[1])
    os.environ["PRODUCT_ADMIN_EMAILS"] = "boss3@twjlabs.com"
    try:
        async with client.session_factory() as s:
            (await s.execute(select(UserModel).where(UserModel.email == "boss3@twjlabs.com"))).scalar_one().is_superuser = True
            await s.commit()
        body = {"audience": "all", "subject": "Maintenance tonight", "message": "We will restart at 2 am.\nCalls may drop for a minute."}
        assert (await client.post("/product/admin/email", json=body, headers=cust)).status_code == 403
        assert (await client.post("/product/admin/email", json={**body, "subject": "x"}, headers=owner)).status_code == 422
        test = (await client.post("/product/admin/email", json={**body, "test": True}, headers=owner)).json()
        assert test == {"queued": 1, "test": True}
        real = (await client.post("/product/admin/email", json=body, headers=owner)).json()
        assert real["queued"] >= 2 and real["test"] is False
        subjects = [(to, subj) for to, subj, _ in client.mailer.sent if "Maintenance" in subj]
        assert ("boss3@twjlabs.com", "[Test] Maintenance tonight") in subjects and ("reader@x.com", "Maintenance tonight") in subjects
        assert (await client.post("/product/admin/email", json={"audience": "list", "emails": ["nope"], "subject": "Hello there", "message": "Hello"}, headers=owner)).json()["detail"]["code"] == "nobody"
    finally:
        os.environ.pop("PRODUCT_ADMIN_EMAILS", None)


async def test_customers_can_be_found_by_a_phone_number(client):
    import os

    from sqlalchemy import select

    from api.db import models, product_models
    from api.db.models import UserModel

    await signup(client, "lookup@x.com")
    await signup(client, "other@x.com")
    owner = bearer((await signup(client, "boss4@twjlabs.com"))[1])
    os.environ["PRODUCT_ADMIN_EMAILS"] = "boss4@twjlabs.com"
    try:
        async with client.session_factory() as s:
            (await s.execute(select(UserModel).where(UserModel.email == "boss4@twjlabs.com"))).scalar_one().is_superuser = True
            u = (await s.execute(select(UserModel).where(UserModel.email == "lookup@x.com"))).scalar_one()
            w = (await s.execute(select(product_models.ProductWorkspaceModel).where(product_models.ProductWorkspaceModel.owner_user_id == u.id))).scalar_one()
            cfg = models.TelephonyConfigurationModel(organization_id=w.live_org_id, name="c", provider="plivo", credentials={})
            s.add(cfg)
            await s.flush()
            s.add(models.TelephonyPhoneNumberModel(organization_id=w.live_org_id, telephony_configuration_id=cfg.id, address="+918065493136", address_normalized="+918065493136", address_type="pstn"))
            await s.commit()
        for q in ("+91 80654 93136", "8065493136", "493136"):
            got = (await client.get("/product/admin/workspaces", params={"q": q}, headers=owner)).json()
            assert got["total"] == 1 and got["workspaces"][0]["owner"] == "lookup@x.com" and got["workspaces"][0]["numbers"] == ["+918065493136"], q
        assert (await client.get("/product/admin/workspaces", params={"q": "9999999"}, headers=owner)).json()["total"] == 0
    finally:
        os.environ.pop("PRODUCT_ADMIN_EMAILS", None)
