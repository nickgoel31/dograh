"""Reseller accounts: a company runs its own AI voice business under its own name, colours and web address. Not a sub-account."""

from types import SimpleNamespace

import contextlib

import pytest
from fastapi import Depends
import pytest_asyncio
from sqlalchemy import select

from api.db import db_client, models, product_models
from api.db.models import UserModel
from api.product import config, manual_pay_router, public_info_router, reseller_router, resellers, subaccounts, subaccounts_router
from api.services.billing import wallet_service
from api.tests.product.support import bearer, make_client, signup

PW = product_models.ProductWorkspaceModel
SITE = {"x-forwarded-host": "ai.acme.com"}


@pytest_asyncio.fixture
async def client(monkeypatch):
    async with make_client(monkeypatch) as c:
        app = c._transport.app  # type: ignore[attr-defined]
        app.include_router(reseller_router.router)
        app.include_router(subaccounts_router.router)
        app.include_router(manual_pay_router.router)
        app.include_router(public_info_router.router)

        @contextlib.asynccontextmanager
        async def _sess():
            async with c.session_factory() as s:
                yield s

        async def _prepare(session, org_id, now):
            return await wallet_service._lock_org(session, org_id)

        monkeypatch.setattr(wallet_service, "_session", _sess)
        monkeypatch.setattr(wallet_service, "_prepare", _prepare)
        monkeypatch.setattr(db_client, "async_session", c.session_factory)
        c.mp = monkeypatch
        yield c


def _as(h, public_id):
    return {**h, config.WORKSPACE_HEADER: public_id, config.ENVIRONMENT_HEADER: "live"}


async def _admin(client):
    h = bearer((await signup(client, "owner@twjlabs.com"))[1])
    client.mp.setenv("PRODUCT_ADMIN_EMAILS", "owner@twjlabs.com")
    async with client.session_factory() as s:
        u = (await s.execute(select(UserModel).where(UserModel.email == "owner@twjlabs.com"))).scalar_one()
        u.is_superuser = True
        await s.commit()
    return h


async def _workspace(client, email):
    _, tok = await signup(client, email)
    h = bearer(tok)
    async with client.session_factory() as s:
        u = (await s.execute(select(UserModel).where(UserModel.email == email))).scalar_one()
        ws = (await s.execute(select(PW).where(PW.owner_user_id == u.id))).scalars().first()
        return h, ws.public_id, ws.id, ws.live_org_id


APPLY = {"slug": "acme", "brand_name": "Acme Voice", "primary_color": "#112233", "accent_color": "#ff8800", "support_email": "help@acme.com",
         "support_phone": "+911234567890", "tagline": "Calls that sound like you", "default_rate": 6, "custom_domain": "ai.acme.com"}


async def _live_reseller(client):
    h, pub, pid, org = await _workspace(client, "boss@acme.com")
    assert (await client.post("/product/reseller", json=APPLY, headers=_as(h, pub))).status_code == 201
    admin = await _admin(client)
    out = await client.put(f"/product/admin/resellers/{pub}", json={"status": "active", "wholesale_rate": 4, "domain_ok": True}, headers=admin)
    assert out.status_code == 200, out.text
    return h, pub, pid, org, admin


@pytest.mark.asyncio
async def test_a_reseller_applies_and_stays_hidden_until_the_owner_switches_it_on(client):
    h, pub, _, _ = await _workspace(client, "boss@acme.com")
    out = (await client.post("/product/reseller", json=APPLY, headers=_as(h, pub))).json()
    assert out["status"] == "pending" and out["address"] == "ai.acme.com" and out["brand_name"] == "Acme Voice"
    assert (await client.get("/product/me", headers=_as(h, pub))).json()["reseller"] == "pending"
    assert (await client.get("/product/brand", params={"host": "ai.acme.com"})).json()["reseller"] is False  # not live yet
    admin = await _admin(client)
    no_price = await client.put(f"/product/admin/resellers/{pub}", json={"status": "active"}, headers=admin)
    assert no_price.status_code == 400 and no_price.json()["detail"]["code"] == "needs_wholesale"
    too_low = await client.put(f"/product/admin/resellers/{pub}", json={"status": "active", "wholesale_rate": 7}, headers=admin)
    assert too_low.json()["detail"]["code"] == "needs_price"  # its own price (6) is below what it would pay (7)
    assert (await client.put(f"/product/admin/resellers/{pub}", json={"status": "active", "wholesale_rate": 4}, headers=admin)).json()["status"] == "active"
    assert (await client.get("/product/brand", params={"host": "ai.acme.com"})).json()["reseller"] is False  # the domain isn't switched on yet
    await client.put(f"/product/admin/resellers/{pub}", json={"status": "active", "domain_ok": True}, headers=admin)
    assert (await client.get("/product/brand", params={"host": "acme.swarvoai.com"})).json()["reseller"] is False  # never on a subdomain of ours
    brand = (await client.get("/product/brand", params={"host": "ai.acme.com"})).json()
    assert brand["reseller"] and brand["name"] == "Acme Voice" and brand["primary"] == "#112233" and brand["support_email"] == "help@acme.com"
    assert (await client.get("/product/brand", params={"host": "app.swarvoai.com"})).json()["name"] == config.PRODUCT_NAME


@pytest.mark.asyncio
async def test_setup_is_checked_and_sub_accounts_cannot_be_resellers(client):
    h, pub, _, _ = await _workspace(client, "boss@acme.com")
    for bad, code in (({"slug": "app"}, "bad_slug"), ({"slug": "Ac me!"}, "bad_slug"), ({"primary_color": "red"}, "bad_color"), ({"logo_url": "http://x/y.png"}, "bad_logo"),
                      ({"custom_domain": "x.swarvoai.com"}, "bad_domain"), ({"support_email": "nope"}, "bad_email"), ({"custom_domain": ""}, "domain_required")):
        r = await client.post("/product/reseller", json={**APPLY, **bad}, headers=_as(h, pub))
        assert r.status_code == 400 and r.json()["detail"]["code"] == code, (bad, r.text)
    assert (await client.get("/product/reseller/check", params={"slug": "acme"}, headers=_as(h, pub))).json()["ok"] is True
    assert (await client.get("/product/reseller/check", params={"slug": "app"}, headers=_as(h, pub))).json()["ok"] is False
    sub = (await client.post("/product/subaccounts", json={"name": "Branch"}, headers=_as(h, pub))).json()["id"]
    assert (await client.post("/product/reseller", json=APPLY, headers=_as(h, sub))).json()["detail"]["code"] == "not_main_account"
    assert (await client.post("/product/reseller", json=APPLY, headers=_as(h, pub))).status_code == 201
    h2, pub2, _, _ = await _workspace(client, "other@x.com")
    assert (await client.post("/product/reseller", json=APPLY, headers=_as(h2, pub2))).json()["detail"]["code"] == "slug_taken"
    taken = (await client.get("/product/reseller/check", params={"slug": "acme"}, headers=_as(h2, pub2))).json()
    assert taken["ok"] is False and taken["reason"] == "That name is already taken."


@pytest.mark.asyncio
async def test_customers_who_sign_up_on_the_site_belong_to_the_reseller_and_see_its_brand(client):
    h, pub, pid, org, admin = await _live_reseller(client)
    r = await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)
    me = r.json()
    assert me["branding"]["name"] == "Acme Voice" and me["branding"]["color"] == "#112233" and me["branding"]["reseller"] is True
    assert me["branding"]["support_email"] == "help@acme.com"
    async with client.session_factory() as s:
        cust = (await s.execute(select(PW).where(PW.public_id == me["current_workspace"]["id"]))).scalar_one()
        assert cust.reseller_workspace_id == pid and cust.parent_workspace_id is None  # a customer, not a sub-account
        corg = await s.get(models.OrganizationModel, cust.live_org_id)
        assert corg.parent_org_id == org and corg.hide_model_details is True  # the wallet engine bills the reseller the wholesale price
        assert (await s.get(product_models.ProductBillingSettingsModel, cust.id)).voice_rate == 6
        from api.product import phone_verify

        assert phone_verify.is_new(cust) is False  # a company's customers are never asked for a WhatsApp number (and get no signup bonus)
    plain = (await client.post("/product/auth/signup", json={"email": "direct@shop.com", "password": "password123", "name": "Di"})).json()
    assert plain["branding"]["reseller"] is False and plain["branding"]["name"] is None  # signing up on the main site is unaffected
    sheet = (await client.get("/product/reseller/customers", headers=_as(h, pub))).json()
    assert [c["name"] for c in sheet["customers"]] == ["Cy's workspace"] and sheet["wholesale_rate"] == 4 and sheet["customers"][0]["rate"] == 6


@pytest.mark.asyncio
async def test_the_reseller_prices_its_customers_but_never_below_what_it_pays(client):
    h, pub, _, _, _ = await _live_reseller(client)
    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    cust = me["current_workspace"]["id"]
    low = await client.put(f"/product/reseller/customers/{cust}/rate", json={"rate": 3}, headers=_as(h, pub))
    assert low.status_code == 400 and low.json()["detail"]["code"] == "rate_too_low"
    assert (await client.put(f"/product/reseller/customers/{cust}/rate", json={"rate": 5.5}, headers=_as(h, pub))).json()["rate"] == 5.5
    async with client.session_factory() as s:
        ws = (await s.execute(select(PW).where(PW.public_id == cust))).scalar_one()
        assert (await s.get(models.OrganizationModel, ws.live_org_id)).billing_rate == 5.5
    assert (await client.put(f"/product/reseller", json={"default_rate": 3}, headers=_as(h, pub))).json()["detail"]["code"] == "rate_too_low"
    other = await client.put("/product/reseller/customers/ws_nobody/rate", json={"rate": 9}, headers=_as(h, pub))
    assert other.status_code == 404
    h2, pub2, _, _ = await _workspace(client, "stranger@x.com")
    assert (await client.get("/product/reseller/customers", headers=_as(h2, pub2))).status_code == 404  # an ordinary account has no reseller area
    assert (await client.get("/product/admin/resellers", headers=_as(h, pub))).status_code == 403


@pytest.mark.asyncio
async def test_a_reseller_can_change_its_domain_and_the_new_one_is_checked_again(client):
    h, pub, _, _, admin = await _live_reseller(client)
    assert (await client.put("/product/reseller", json={"custom_domain": ""}, headers=_as(h, pub))).json()["detail"]["code"] == "domain_required"
    changed = (await client.put("/product/reseller", json={"custom_domain": "https://voice.acme.com/"}, headers=_as(h, pub))).json()
    assert changed["custom_domain"] == "voice.acme.com" and changed["domain_ok"] is False  # a new domain has to be checked again
    await client.put(f"/product/admin/resellers/{pub}", json={"status": "suspended"}, headers=admin)
    assert (await client.get("/product/brand", params={"host": "voice.acme.com"})).json()["reseller"] is False


@pytest.mark.asyncio
async def test_an_account_only_opens_on_its_own_site(client):
    h, pub, pid, org, admin = await _live_reseller(client)  # boss@acme.com owns the reseller
    login = lambda email, **hdr: client.post("/product/auth/login", json={"email": email, "password": "password123"}, headers=hdr)
    await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)  # a customer of the reseller
    await client.post("/product/auth/signup", json={"email": "plain@x.com", "password": "password123", "name": "Pl"})  # an ordinary platform account
    assert (await login("cust@shop.com", **SITE)).status_code == 200
    assert (await login("cust@shop.com")).json()["detail"]["code"] == "bad_credentials"  # the reseller's customer cannot use the platform's own site
    assert (await login("plain@x.com", **SITE)).json()["detail"]["code"] == "bad_credentials"  # a platform account does not open on a reseller's site
    assert (await login("plain@x.com")).status_code == 200
    assert (await login("boss@acme.com")).status_code == 200 and (await login("boss@acme.com", **SITE)).status_code == 200  # the reseller itself works on both
    other = {"x-forwarded-host": "other.swarvoai.com"}  # not a live reseller site: treated like the platform's own
    assert (await login("cust@shop.com", **other)).json()["detail"]["code"] == "bad_credentials"


@pytest.mark.asyncio
async def test_the_web_server_gets_certificates_only_for_switched_on_company_domains(client):
    h, pub, *_ = await _workspace(client, "boss@acme.com")
    assert (await client.post("/product/reseller", json=APPLY, headers=_as(h, pub))).status_code == 201
    assert (await client.get("/product/public/domain-check?domain=ai.acme.com")).status_code == 404  # not switched on yet
    admin = await _admin(client)
    await client.put(f"/product/admin/resellers/{pub}", json={"status": "active", "wholesale_rate": 4, "domain_ok": True}, headers=admin)
    assert (await client.get("/product/public/domain-check?domain=AI.acme.com")).json() == {"ok": True}
    assert (await client.get("/product/public/domain-check?domain=evil.example.com")).status_code == 404


@pytest.mark.asyncio
async def test_a_company_sets_price_steps_for_voice_and_ivr_and_its_customers_pay_by_wallet_balance(client):
    from api.product import ivr as ivr_mod
    from api.product import rates

    h, pub, pid, org, admin = await _live_reseller(client)  # wholesale 4 for voice, the standard 1 for IVR
    mine = lambda body: client.put("/product/reseller", json=body, headers=_as(h, pub))  # noqa: E731
    bad = [({"voice_slabs": [{"from": 100, "rate": 6}]}, "bad_slabs"), ({"voice_slabs": [{"from": 0, "rate": 6}, {"from": 0, "rate": 5}]}, "bad_slabs"),
           ({"voice_slabs": [{"from": 0, "rate": 5}, {"from": 100, "rate": 6}]}, "bad_slabs"), ({"voice_slabs": [{"from": 0, "rate": 6}, {"from": 100, "rate": 3}]}, "rate_too_low"),
           ({"ivr_slabs": [{"from": 0, "rate": 0.5}]}, "rate_too_low")]
    for body, code in bad:
        assert (await mine(body)).json()["detail"]["code"] == code, body
    ok = (await mine({"voice_slabs": [{"from": 0, "rate": 7}, {"from": 5000, "rate": 6}], "ivr_slabs": [{"from": 0, "rate": 2}, {"from": 1000, "rate": 1.5}]})).json()
    assert ok["voice_slabs"][1] == {"from": 5000.0, "rate": 6.0} and ok["ivr_slabs"][0]["rate"] == 2.0 and ok["default_rate"] == 7.0 and ok["ivr_wholesale_rate"] == 1.0

    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    async with client.session_factory() as s:
        cust = (await s.execute(select(PW).where(PW.public_id == me["current_workspace"]["id"]))).scalar_one()
        corg = await s.get(models.OrganizationModel, cust.live_org_id)
        from api.product import billing as bl

        assert (await bl.get_settings(s, cust)).voice_rate is None  # the price comes from the steps
        corg.balance = 100.0
        assert await rates.workspace_rate(s, cust) == 7.0 and await ivr_mod.rate_for(s, cust, 60) == 2.0
        corg.balance = 6500.0  # reaches the second step
        assert await rates.workspace_rate(s, cust) == 6.0 and await ivr_mod.rate_for(s, cust, 60) == 1.5
        await rates.sync_org_rate(s, cust)  # remembers the step reached
        corg.balance = 50.0  # the cheapest step reached is kept
        assert await rates.workspace_rate(s, cust) == 6.0 and await ivr_mod.rate_for(s, cust, 60) == 1.5
        # saving new prices lets every customer start again from the new steps
    assert (await mine({"voice_slabs": [], "ivr_slabs": []})).json()["voice_slabs"] == []


@pytest.mark.asyncio
async def test_a_customers_ivr_call_is_billed_at_the_companys_price_and_the_company_pays_the_standard_price(client):
    from datetime import UTC, datetime, timedelta

    from api.product import ivr as ivr_mod

    h, pub, pid, org, admin = await _live_reseller(client)
    await client.put("/product/reseller", json={"ivr_slabs": [{"from": 0, "rate": 3}]}, headers=_as(h, pub))
    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    async with client.session_factory() as s:
        cust = (await s.execute(select(PW).where(PW.public_id == me["current_workspace"]["id"]))).scalar_one()
        menu = product_models.ProductIvrModel(workspace_id=cust.id, public_id="ivr_t1", name="Menu", status="live", flow={}, settings={})
        s.add(menu)
        await s.flush()
        now = datetime.now(UTC)
        s.add(product_models.ProductIvrCallModel(ivr_id=menu.id, workspace_id=cust.id, org_id=cust.live_org_id, call_uuid="u-1", started_at=now - timedelta(minutes=5),
                                                  last_at=now - timedelta(minutes=4), ended_at=now - timedelta(minutes=4), seconds=60))
        await s.commit()
        client.wallet.balance = 100.0
        assert await ivr_mod.charge_calls(s, client.wallet) == 1
        call = (await s.execute(select(product_models.ProductIvrCallModel))).scalar_one()
        assert call.minutes == 1.0 and call.amount == 3.0  # the customer pays the company's 3 a minute
    assert "ivrw:%d" % call.id in client.wallet.keys  # and the company is debited the standard IVR price


@pytest.mark.asyncio
async def test_a_company_adds_and_removes_money_and_minutes_for_its_own_customers_only(client):
    h, pub, pid, org, admin = await _live_reseller(client)
    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    cid = me["current_workspace"]["id"]
    url = f"/product/reseller/customers/{cid}/wallet"
    out = await client.post(url, json={"money": 50, "minutes": 10, "note": "welcome gift"}, headers=_as(h, pub))
    assert out.status_code == 200, out.text
    assert out.json()["balance"] == 50.0 and out.json()["minutes"] == 10.0
    out = (await client.post(url, json={"money": -20, "minutes": -4, "note": "correction"}, headers=_as(h, pub))).json()
    assert out.get("balance") == 30.0 and out.get("minutes") == 6.0, out
    assert (await client.post(url, json={"money": -500, "note": "too much"}, headers=_as(h, pub))).json()["detail"]["code"] == "not_enough_money"
    assert (await client.post(url, json={"minutes": -99, "note": "too many"}, headers=_as(h, pub))).json()["detail"]["code"] == "not_enough_minutes"
    assert (await client.post(url, json={"note": "nothing"}, headers=_as(h, pub))).json()["detail"]["code"] == "zero_amount"
    # someone else's account is not theirs to touch
    h2, pub2, *_ = await _workspace(client, "other@acme.com")
    assert (await client.post(f"/product/reseller/customers/{pub2}/wallet", json={"money": 5, "note": "sneaky"}, headers=_as(h, pub))).status_code == 404


@pytest.mark.asyncio
async def test_a_companys_customers_get_no_email_and_no_whatsapp_code_from_us(client):
    from api.product import quiet

    h, pub, pid, org, admin = await _live_reseller(client)
    client.mailer.sent.clear()
    r = await client.post("/product/auth/signup", json={"email": "cust2@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)
    assert r.status_code == 200 and client.mailer.sent == []  # no verification, no welcome
    assert r.json()["branding"]["support_email"] == "help@acme.com"
    async with client.session_factory() as s:
        uid = (await s.execute(select(UserModel.id).where(UserModel.email == "cust2@shop.com"))).scalar_one()
        assert await quiet.is_quiet_user(s, uid) is True  # the real mailer refuses every other email to them too (reset, receipts, alerts)
        owner = (await s.execute(select(UserModel.id).where(UserModel.email == "owner@twjlabs.com"))).scalar_one()
        assert await quiet.is_quiet_user(s, owner) is False  # a self-serve account still hears from us
    plain = await client.post("/product/auth/signup", json={"email": "direct2@shop.com", "password": "password123", "name": "Di"})
    assert plain.status_code == 200 and client.mailer.sent  # the main site is unchanged
    cust_h = {"Authorization": "Bearer " + (await client.post("/product/auth/login", json={"email": "cust2@shop.com", "password": "password123"}, headers=SITE)).json().get("token", "")}
    started = await client.post("/product/verify/start", json={"phone": "+919800000009"}, headers={**cust_h, **SITE})
    assert started.status_code in (400, 401, 403)  # never a WhatsApp code


@pytest.mark.asyncio
async def test_a_companys_customer_writes_to_the_company_and_the_admin_list_shows_where_they_came_from(client):
    h, pub, pid, org, admin = await _live_reseller(client)
    r = await client.post("/product/auth/signup", json={"email": "cust3@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)
    ch = {"Authorization": "Bearer " + (await client.post("/product/auth/login", json={"email": "cust3@shop.com", "password": "password123"}, headers=SITE)).json().get("token", "")}
    from api.product import emailer

    sent = []

    async def fake_send(self, to, subject, text, html=None):
        sent.append((to, subject, text))
        return True

    client.mailer.enabled = True
    client.mailer.sent.clear()
    cookies = r.cookies
    res = await client.post("/product/help/contact", json={"subject": "Help me", "body": "My agent will not answer"}, cookies=cookies, headers=SITE)
    assert res.status_code == 200 and "Acme Voice" in res.json()["message"] and "swarvo" not in res.json()["message"].lower()
    assert client.mailer.sent and client.mailer.sent[-1][0] == "help@acme.com"  # to the company, not to the platform
    lst = (await client.get("/product/admin/workspaces?q=cust3", headers=admin)).json()["workspaces"][0]
    assert lst["company_customer"] is True and "Acme" in lst["origin"]["label"]


@pytest.mark.asyncio
async def test_a_customer_pays_the_company_by_upi_and_the_company_credits_the_wallet(client):
    h, pub, pid, org, admin = await _live_reseller(client)
    co = _as(h, pub)
    assert (await client.get("/product/manual-pay/mine", headers=co)).json()["upi_id"] is None
    assert (await client.put("/product/manual-pay/mine", json={"upi_id": "not a upi"}, headers=co)).status_code == 400
    ok = await client.put("/product/manual-pay/mine", json={"upi_id": "acme@paytm", "payee_name": "Acme Voice", "note": "Send a screenshot after paying"}, headers=co)
    assert ok.status_code == 200 and ok.json()["upi_id"] == "acme@paytm"

    r = await client.post("/product/auth/signup", json={"email": "payer@shop.com", "password": "password123", "name": "Pay"}, headers=SITE)
    cookies = r.cookies
    who = await client.get("/product/manual-pay/payee", cookies=cookies, headers=SITE)
    assert who.json()["available"] is True and who.json()["upi_id"] == "acme@paytm" and who.json()["to"] == "Acme Voice"
    assert (await client.post("/product/manual-pay/claims", json={"amount": 500}, cookies=cookies, headers=SITE)).status_code == 400  # needs proof
    sent = await client.post("/product/manual-pay/claims", json={"amount": 500, "reference": "UTR123456"}, cookies=cookies, headers=SITE)
    assert sent.status_code == 201
    cid = sent.json()["id"]

    box = (await client.get("/product/manual-pay/inbox", headers=co)).json()["claims"]
    assert [c["id"] for c in box] == [cid] and box[0]["status"] == "pending"
    done = await client.post(f"/product/manual-pay/inbox/{cid}/credit", json={}, headers=co)
    assert done.status_code == 200 and done.json()["status"] == "credited" and done.json()["credited"] == 500
    assert (await client.post(f"/product/manual-pay/inbox/{cid}/credit", json={}, headers=co)).status_code == 409  # never twice
    mine = (await client.get("/product/manual-pay/claims", cookies=cookies, headers=SITE)).json()["claims"]
    assert mine[0]["status"] == "credited"
    plain = bearer((await signup(client, "alone@shop.com"))[1])
    assert (await client.get("/product/manual-pay/payee", headers=plain)).json()["available"] is False  # a normal account has no one to pay by hand


@pytest.mark.asyncio
async def test_a_companys_customers_are_invoiced_in_the_companys_name_and_the_company_for_wholesale(client):
    from datetime import UTC, datetime

    from api.db.models import WalletLedgerModel
    from api.product import billing as bl

    h, pub, pid, org, admin = await _live_reseller(client)
    co = _as(h, pub)
    await client.post("/product/auth/signup", json={"email": "inv@shop.com", "password": "password123", "name": "Iv"}, headers=SITE)
    then = datetime(2026, 10, 10, tzinfo=UTC)
    async with client.session_factory() as s:
        cust = (await s.execute(select(PW).where(PW.reseller_workspace_id == pid))).scalar_one()
        common = dict(created_at=then, billed_seconds=600, minutes_balance_after=0, money_balance_after=0)
        s.add(WalletLedgerModel(organization_id=cust.live_org_id, entry_type="usage", money_delta=-60, rate_snapshot=6, **common))
        s.add(WalletLedgerModel(organization_id=org, entry_type="wholesale", money_delta=-40, rate_snapshot=4, **common))
        await s.commit()
        assert await bl.issue_missing_invoices(s, cust) == []  # no company details yet: never an invoice in our name
    assert (await client.put("/product/reseller/invoice-details", json={"name": "Acme Pvt Ltd"}, headers=co)).status_code == 400
    ok = await client.put("/product/reseller/invoice-details", json={"name": "Acme Pvt Ltd", "address": "Delhi"}, headers=co)
    assert ok.status_code == 200
    async with client.session_factory() as s:
        cust = (await s.execute(select(PW).where(PW.reseller_workspace_id == pid))).scalar_one()
        mine = await bl.issue_missing_invoices(s, cust)
        assert [i.seller["name"] for i in mine] == ["Acme Pvt Ltd"] and mine[0].total == 60  # no GSTIN, no GST
        company = await bl.issue_missing_invoices(s, await s.get(PW, pid))
        assert company[0].taxable == 40 and company[0].seller["name"] != "Acme Pvt Ltd"  # the platform bills the company its wholesale


async def test_owner_adds_and_edits_a_reseller_for_an_existing_account(client, monkeypatch):
    from api.product.admin_router import require_admin
    from api.product.deps import get_session

    _, tok = await signup(client, "partner@x.com")
    app = client._transport.app

    async def admin(session=Depends(get_session)):
        return session, SimpleNamespace(id=None, email="owner@x.com")

    app.dependency_overrides[require_admin] = admin
    body = {"email": "Partner@x.com", "slug": "acme", "brand_name": "Acme", "custom_domain": "ai.acme.com", "wholesale_rate": 4, "default_rate": 6, "domain_ok": True}
    r = await client.post("/product/admin/resellers", json={**body, "email": "nobody@x.com"})
    assert r.status_code == 404
    r = await client.post("/product/admin/resellers", json=body)
    assert r.status_code == 201, r.text
    mine = (await client.get("/product/reseller", headers=bearer(tok))).json()
    assert mine["status"] == "active" and mine["brand_name"] == "Acme"
    r2 = await client.put(f"/product/admin/resellers/{r.json()['id']}/details", json={"support_phone": "+911234567890"})
    assert r2.status_code == 200, r2.text
    row = (await client.get("/product/admin/resellers")).json()[0]
    assert row["support_phone"] == "+911234567890" and row["domain_ok"] and row["wholesale_rate"] == 4
    steps = [{"from": 0, "rate": 3.8}, {"from": 5000, "rate": 3.2}]
    r3 = await client.put(f"/product/admin/resellers/{r.json()['id']}/details", json={"wholesale_slabs": steps, "wholesale_ivr_slabs": [{"from": 0, "rate": 0.8}]})
    assert r3.status_code == 200, r3.text
    mine = (await client.get("/product/reseller", headers=bearer(tok))).json()
    assert mine["wholesale_rate"] == 3.8 and mine["ivr_wholesale_rate"] == 0.8 and mine["wholesale_slabs"] == steps


async def test_the_owner_sets_price_steps_for_what_a_reseller_pays(client, monkeypatch):
    from api.db.models import OrganizationModel
    from api.db.product_models import ProductResellerModel, ProductWorkspaceModel
    from api.product import resellers as rs
    from api.services.billing.wallet_service import wholesale_price

    org = OrganizationModel(balance=0.0, wholesale_rate=4.0, wholesale_slabs=[{"from": 0, "rate": 4}, {"from": 5000, "rate": 3.5}])
    assert wholesale_price(org) == 4
    org.balance = 6000.0
    assert wholesale_price(org) == 3.5
    org.wholesale_rate, org.balance = 3.5, 10.0
    assert wholesale_price(org) == 3.5  # the cheapest step reached is kept
    assert wholesale_price(org, "ivr") is None
    org.wholesale_ivr_slabs = [{"from": 0, "rate": 0.8}]
    assert wholesale_price(org, "ivr") == 0.8


@pytest.mark.asyncio
async def test_thirty_second_billing_takes_the_right_money_from_the_customer_and_the_company(client):
    h, pub, pid, org, admin = await _live_reseller(client)
    r = await client.put(f"/product/admin/resellers/{pub}/details", headers=admin,
                         json={"wholesale_pulse": 30, "wholesale_slabs": [{"from": 0, "rate": 4, "rate_30": 2.2}]})
    assert r.status_code == 200, r.text
    r = await client.put("/product/reseller", headers=_as(h, pub), json={"voice_pulse": 30, "voice_slabs": [{"from": 0, "rate": 6, "rate_30": 3.5}]})
    assert r.status_code == 200, r.text
    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    from api.product import billing as bl

    async with client.session_factory() as s:
        cust = (await s.execute(select(PW).where(PW.public_id == me["current_workspace"]["id"]))).scalar_one()
        corg = await s.get(models.OrganizationModel, cust.live_org_id)
        boss = await s.get(models.OrganizationModel, org)
        corg.balance, boss.balance = 100.0, 100.0
        cust_org = corg.id
        await s.commit()
        await bl.ensure_billing(s, client.wallet, cust)  # what opening the app does
        await s.commit()
    used = await wallet_service.record_usage(cust_org, 999, 70)  # 70 seconds is three 30-second steps
    assert used.billed_seconds == 90 and used.money_charged == pytest.approx(10.5)
    async with client.session_factory() as s:
        assert (await s.get(models.OrganizationModel, cust_org)).balance == pytest.approx(89.5)
        assert (await s.get(models.OrganizationModel, org)).balance == pytest.approx(100 - 6.6)


@pytest.mark.asyncio
async def test_a_company_customers_sub_account_is_charged_to_the_company_too(client):
    from api.product import billing as bl

    h, pub, pid, org, admin = await _live_reseller(client)  # wholesale 4, customers pay 6
    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    cid = me["current_workspace"]["id"]
    async with client.session_factory() as s:
        cust = (await s.execute(select(PW).where(PW.public_id == cid))).scalar_one()
        await bl.ensure_billing(s, client.wallet, cust)
        corg = await s.get(models.OrganizationModel, cust.live_org_id)
        boss = await s.get(models.OrganizationModel, org)
        corg.balance, boss.balance = 100.0, 100.0
        cust_org, cust_id = corg.id, cust.id
        user = await s.get(UserModel, cust.owner_user_id)
        branch = await subaccounts.create(s, cust, user, "Branch")
        await s.commit()
        assert branch.reseller_workspace_id == pid
        branch_org = branch.live_org_id
    used = await wallet_service.record_usage(branch_org, 998, 60)
    assert used.money_charged == pytest.approx(6)
    async with client.session_factory() as s:
        assert (await s.get(models.OrganizationModel, cust_org)).balance == pytest.approx(94)  # the shared wallet pays the company's price
        assert (await s.get(models.OrganizationModel, org)).balance == pytest.approx(96)  # and the company pays wholesale
    rows = (await client.get("/product/reseller", headers=_as(h, pub))).json()
    assert rows["customers"] == 1  # a sub-account is not a second customer


@pytest.mark.asyncio
async def test_nothing_runs_for_a_companys_customers_once_the_company_has_no_money(client):
    from api.product import billing as bl

    h, pub, pid, org, admin = await _live_reseller(client)
    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    async with client.session_factory() as s:
        cust = (await s.execute(select(PW).where(PW.public_id == me["current_workspace"]["id"]))).scalar_one()
        await bl.ensure_billing(s, client.wallet, cust)
        corg = await s.get(models.OrganizationModel, cust.live_org_id)
        boss = await s.get(models.OrganizationModel, org)
        corg.balance, boss.balance, boss.allow_overdraft = 500.0, 50.0, False
        await s.commit()
        assert not await bl.limit_reached(s, cust.live_org_id)
        boss.balance = 0.0
        await s.commit()
        assert await bl.company_dry(s, cust) and await bl.limit_reached(s, cust.live_org_id)  # the customer's own 500 doesn't help
        live = corg.id
    assert not (await wallet_service.check_can_start_call(live)).allowed


@pytest.mark.asyncio
async def test_the_company_is_told_to_recharge_when_its_customer_pays_more_than_it_covers(client):
    from api.product import billing as bl

    h, pub, pid, org, admin = await _live_reseller(client)  # wholesale 4, customers pay 6
    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    async with client.session_factory() as s:
        cust = (await s.execute(select(PW).where(PW.public_id == me["current_workspace"]["id"]))).scalar_one()
        await bl.ensure_billing(s, client.wallet, cust)
        corg = await s.get(models.OrganizationModel, cust.live_org_id)
        boss = await s.get(models.OrganizationModel, org)
        corg.balance, boss.balance = 1000.0, 100.0
        await s.commit()
        assert await resellers.warn_if_short(s, cust)
        assert not await resellers.warn_if_short(s, cust)  # said once for the same amounts
        note = (await s.execute(select(product_models.ProductNotificationModel).where(product_models.ProductNotificationModel.kind == "company_low_balance"))).scalar_one()
        assert note.workspace_id == pid and "Add at least ₹567" in note.body  # 1000/6 minutes at 4 is 667, less the 100 it has


async def test_the_company_page_shows_prices_costs_and_what_the_company_kept(client):
    h, pub, _, _, _ = await _live_reseller(client)
    h = _as(h, pub)
    o = (await client.get("/product/reseller/overview?days=7", headers=h)).json()
    assert len(o["by_day"]) == 7 and o["customers"]["total"] == 0 and o["totals"]["revenue"] == 0
    assert o["pay"]["voice"]["rate"] > 0 and o["charge"]["voice"]["rate"] >= o["pay"]["voice"]["rate"]
    assert o["pay"]["ivr"]["rate"] == 1.0 and o["charge"]["ivr"]["rate"] == 1.0
    assert {p["product"] for p in o["by_product"]} == {"voice", "ivr"} and o["money_in"] == {"amount": 0, "count": 0, "waiting": 0}
    assert (await client.get("/product/reseller/overview?days=400", headers=h)).status_code == 422


async def test_profit_counts_voice_and_ivr_revenue_against_what_the_company_really_paid(client):
    from datetime import UTC, datetime

    h, pub, _, org, _ = await _live_reseller(client)
    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    async with client.session_factory() as s:
        cust = (await s.execute(select(PW).where(PW.public_id == me["current_workspace"]["id"]))).scalar_one()
        now = datetime.now(UTC)
        menu = product_models.ProductIvrModel(workspace_id=cust.id, public_id="ivr_t2", name="Menu", status="live", flow={}, settings={})
        s.add(menu)
        await s.flush()
        call = product_models.ProductIvrCallModel(ivr_id=menu.id, workspace_id=cust.id, org_id=cust.live_org_id, call_uuid="u-2", started_at=now, last_at=now,
                                                  seconds=60, minutes=1.0, amount=3.0, billed=True)
        s.add(call)
        await s.flush()
        s.add(models.WalletLedgerModel(organization_id=cust.live_org_id, entry_type="usage", billed_seconds=120, rate_snapshot=6.0, money_delta=-12.0, created_at=now))
        s.add(models.WalletLedgerModel(organization_id=org, entry_type="wholesale", source_org_id=cust.live_org_id, billed_seconds=120, money_delta=-8.0, created_at=now))
        s.add(models.WalletLedgerModel(organization_id=org, entry_type="adjustment", idempotency_key=f"ivrw:{call.id}", money_delta=-1.0, created_at=now))
        await s.commit()
    o = (await client.get("/product/reseller/overview?days=7", headers=_as(h, pub))).json()
    assert o["totals"] == {"calls": 2, "minutes": 3.0, "revenue": 15.0, "cost": 9.0, "margin": 6.0}
    assert [(p["product"], p["revenue"], p["cost"]) for p in o["by_product"]] == [("voice", 12.0, 8.0), ("ivr", 3.0, 1.0)]
    assert o["by_day"][-1]["margin"] == 6.0 and o["top"][0]["margin"] == 6.0 and o["customers"]["active"] == 1
    sheet = (await client.get("/product/reseller/customers", headers=_as(h, pub))).json()
    assert sheet["totals"]["revenue"] == 15.0 and sheet["totals"]["cost"] == 9.0 and sheet["totals"]["margin"] == 6.0


async def test_a_company_gives_its_customer_a_temporary_password_that_must_be_changed(client):
    h, pub, _, _, _ = await _live_reseller(client)
    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    cust = me["current_workspace"]["id"]
    out = await client.post(f"/product/reseller/customers/{cust}/reset-password", headers=_as(h, pub))
    assert out.status_code == 200, out.text
    temp = out.json()["password"]
    client.cookies.clear()
    login = lambda **kw: client.post("/product/auth/login", json={"email": "cust@shop.com", **kw}, headers=SITE)
    assert (await login(password="password123")).status_code == 401  # the old one is gone
    first = await login(password=temp)
    assert first.status_code == 403 and first.json()["detail"]["code"] == "password_change_required" and not client.cookies
    assert (await login(password=temp, new_password=temp)).json()["detail"]["code"] == "same_password"
    assert (await login(password=temp, new_password="my-own-pass-9")).status_code == 200
    client.cookies.clear()
    assert (await login(password="my-own-pass-9")).status_code == 200
    assert (await login(password=temp)).status_code == 401

    async with client.session_factory() as s:  # nowhere is the temporary password kept
        kept = (await s.execute(select(product_models.ProductAuthTokenModel))).scalars().all()
        assert all(temp not in (k.token_hash or "") for k in kept)


async def test_an_old_temporary_password_stops_working_and_others_cannot_be_reset(client):
    from datetime import UTC, datetime, timedelta

    h, pub, _, _, _ = await _live_reseller(client)
    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    cust = me["current_workspace"]["id"]
    temp = (await client.post(f"/product/reseller/customers/{cust}/reset-password", headers=_as(h, pub))).json()["password"]
    async with client.session_factory() as s:
        row = (await s.execute(select(product_models.ProductAuthTokenModel).where(product_models.ProductAuthTokenModel.kind == "temppw"))).scalar_one()
        row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        await s.commit()
    client.cookies.clear()
    r = await client.post("/product/auth/login", json={"email": "cust@shop.com", "password": temp, "new_password": "my-own-pass-9"}, headers=SITE)
    assert r.status_code == 401 and r.json()["detail"]["code"] == "temp_expired"
    # someone who isn't this company's customer can't be touched
    h2, pub2, _, _ = await _workspace(client, "stranger@x.com")
    assert (await client.post(f"/product/reseller/customers/{pub2}/reset-password", headers=_as(h, pub))).status_code == 404
    assert (await client.post(f"/product/reseller/customers/{cust}/reset-password", headers=_as(h2, pub2))).status_code == 404



async def test_reset_is_only_for_a_customers_own_main_account(client):
    h, pub, _, _, _ = await _live_reseller(client)
    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    cust = me["current_workspace"]["id"]
    made = await client.post("/product/subaccounts", json={"name": "Branch"}, headers={"X-Workspace-Id": cust, **SITE})
    client.cookies.clear()
    assert made.status_code == 201, made.text
    reset = lambda ws: client.post(f"/product/reseller/customers/{ws}/reset-password", headers=_as(h, pub))
    assert (await reset(made.json()["id"])).json()["detail"]["code"] == "sub_account"
    assert (await reset(cust)).status_code == 200  # having sub-accounts of their own doesn't stop the main account
    rows = (await client.get("/product/reseller/customers", headers=_as(h, pub))).json()["customers"]
    assert {r["id"]: r["email"] for r in rows} == {cust: "cust@shop.com", made.json()["id"]: None}  # the company sees what they sign in with

    async with client.session_factory() as s:  # the same person also belongs to an account that isn't this company's
        user = (await s.execute(select(models.UserModel).where(models.UserModel.email == "cust@shop.com"))).scalar_one()
        other = (await s.execute(select(product_models.ProductWorkspaceModel).where(product_models.ProductWorkspaceModel.reseller_workspace_id.is_(None)))).scalars().first()
        s.add(product_models.ProductMembershipModel(workspace_id=other.id, user_id=user.id, role="member"))
        await s.commit()
    assert (await reset(cust)).json()["detail"]["code"] == "shared_account"
