"""A reseller's customers pay the reseller's own payment account. We credit the wallet only after the gateway itself says the order was paid."""

import base64
import contextlib
import hashlib
import json
from urllib.parse import parse_qs

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from api.db import db_client, product_models
from api.product import config, reseller_pay, reseller_pay_router, reseller_router, subaccounts_router
from api.services.billing import wallet_service
from api.tests.product.support import make_client

SITE = {"x-forwarded-host": "acme.swarvoai.com"}
PW = product_models.ProductWorkspaceModel


@pytest_asyncio.fixture
async def client(monkeypatch):
    async with make_client(monkeypatch) as c:
        app = c._transport.app  # type: ignore[attr-defined]
        for r in (reseller_router, reseller_pay_router, subaccounts_router):
            app.include_router(r.router)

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


class Gate:
    """A pretend payment gateway: answers by web address, and remembers what it was asked."""

    def __init__(self, monkeypatch):
        self.calls: list[httpx.Request] = []
        self.routes: dict[str, callable] = {}
        monkeypatch.setattr(reseller_pay, "http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(self._handle), timeout=5))

    def _handle(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        hits = [part for part in self.routes if part in str(req.url)]
        return self.routes[max(hits, key=len)](req) if hits else httpx.Response(404, json={})  # the most specific address wins

    def on(self, part, code=200, **body):
        self.routes[part] = lambda req: httpx.Response(code, json=body)


import api.tests.product.test_resellers as base  # noqa: E402  (shared helpers for a live reseller)


async def _setup(client, provider="razorpay", creds=None, sandbox=False):
    gate = Gate(client.mp)
    h, pub, pid, org, admin = await base._live_reseller(client)
    gate.on("razorpay.com/v1/payments", 200, items=[])
    gate.on("/v1/balance", 200, object="balance")
    gate.on("/pg/links/keycheck", 404, message="not found")
    creds = creds or {"key_id": "rzp_live_abc", "key_secret": "secretvalue1234"}
    r = await client.put(f"/product/reseller/payments/{provider}", json={"credentials": creds, "sandbox": sandbox}, headers=base._as(h, pub))
    assert r.status_code == 200, r.text
    assert (await client.post(f"/product/reseller/payments/{provider}/activate", headers=base._as(h, pub))).status_code == 200
    me = (await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)).json()
    tok = None
    r = await client.post("/product/auth/login", json={"email": "cust@shop.com", "password": "password123"}, headers=SITE)
    tok = r.cookies.get(config.SESSION_COOKIE_NAME)
    live = {"Authorization": f"Bearer {tok}", **SITE, config.ENVIRONMENT_HEADER: "live"}
    return gate, h, pub, live, me


@pytest.mark.asyncio
async def test_keys_are_checked_saved_hidden_and_one_account_is_used_at_a_time(client):
    gate = Gate(client.mp)
    h, pub, *_ = await base._live_reseller(client)
    me = base._as(h, pub)
    cat = (await client.get("/product/reseller/payments", headers=me)).json()
    assert {p["provider"] for p in cat["providers"]} == {"razorpay", "cashfree", "stripe", "payu", "paytm"} and cat["saved"] == []
    gate.on("razorpay.com/v1/payments", 401, error={})
    bad = await client.put("/product/reseller/payments/razorpay", json={"credentials": {"key_id": "k", "key_secret": "s"}}, headers=me)
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "bad_payment_keys"
    assert (await client.put("/product/reseller/payments/razorpay", json={"credentials": {"key_id": "k"}}, headers=me)).status_code == 400  # a key is missing
    assert (await client.put("/product/reseller/payments/nope", json={"credentials": {}}, headers=me)).status_code == 404
    gate.on("razorpay.com/v1/payments", 200, items=[])
    ok = (await client.put("/product/reseller/payments/razorpay", json={"credentials": {"key_id": "rzp_live_abc", "key_secret": "secretvalue1234"}}, headers=me)).json()
    saved = ok["saved"][0]
    assert saved["active"] is False and saved["keys"]["key_secret"] == "••••••1234" and "secretvalue" not in json.dumps(ok)  # the secret is never sent back
    async with client.session_factory() as s:
        row = (await s.execute(select(product_models.ProductResellerGatewayModel))).scalar_one()
        assert "secretvalue" not in row.secrets  # stored encrypted
    gate.on("/v1/balance", 200, object="balance")
    assert (await client.put("/product/reseller/payments/stripe", json={"credentials": {"secret_key": "sk_live_xyz"}}, headers=me)).status_code == 200
    await client.post("/product/reseller/payments/razorpay/activate", headers=me)
    out = (await client.post("/product/reseller/payments/stripe/activate", headers=me)).json()
    assert {s["provider"]: s["active"] for s in out["saved"]} == {"razorpay": False, "stripe": True}
    # leaving a secret blank on edit keeps the saved one
    again = await client.put("/product/reseller/payments/razorpay", json={"credentials": {"key_id": "rzp_live_new", "key_secret": ""}}, headers=me)
    assert again.status_code == 200
    assert (await client.delete("/product/reseller/payments/stripe", headers=me)).json()["saved"][0]["provider"] == "razorpay"
    other = (await client.post("/product/auth/signup", json={"email": "plain@x.com", "password": "password123", "name": "Pl"})).json()
    tok = (await client.post("/product/auth/login", json={"email": "plain@x.com", "password": "password123"})).cookies.get(config.SESSION_COOKIE_NAME)
    assert (await client.get("/product/reseller/payments", headers={"Authorization": f"Bearer {tok}"})).json()["detail"]["code"] == "not_reseller"
    assert other


@pytest.mark.asyncio
async def test_a_customer_pays_the_resellers_gateway_and_is_credited_once_only_when_it_confirms(client):
    gate, h, pub, live, me = await _setup(client)
    gate.on("/v1/payment_links", 200, id="plink_1", short_url="https://rzp.io/i/abc")
    t = (await client.post("/product/billing/topups", json={"amount": 500}, headers=live)).json()
    assert t["redirect_url"] == "https://rzp.io/i/abc" and t["key"] == "" and t["order_id"].startswith("rs")
    sent = json.loads([c for c in gate.calls if str(c.url).endswith("/payment_links")][0].content)
    assert sent["amount"] == 50000 and sent["reference_id"] == t["order_id"] and sent["callback_url"].endswith(f"/api/v1/product/pay/return/{t['order_id']}")
    assert (await client.get("/product/billing/summary", headers=live)).json()["payments_enabled"] is True
    back = f"/product/pay/return/{t['order_id']}"
    # the customer comes back but the gateway says it is not paid: nothing is added
    gate.on("/payment_links/plink_1", 200, status="created", amount_paid=0)
    r = await client.get(back)
    assert r.status_code == 303 and r.headers["location"] == "/billing?topup=pending" and client.wallet.balance == 0
    # a forged or short payment does not count
    gate.on("/payment_links/plink_1", 200, status="paid", amount_paid=100)
    await client.get(back)
    assert client.wallet.balance == 0
    gate.on("/payment_links/plink_1", 200, status="paid", amount_paid=50000)
    r = await client.get(back)
    assert r.headers["location"] == "/billing?topup=paid" and client.wallet.balance == 500
    await client.get(back)
    await client.post(back)
    assert client.wallet.balance == 500  # however many times they come back, once
    assert (await client.get("/product/pay/return/rs_unknown_order")).headers["location"] == "/billing?topup=failed"
    pays = (await client.get("/product/billing/payments", headers=live)).json()
    assert [p["status"] for p in pays] == ["paid"]


@pytest.mark.asyncio
async def test_a_payment_made_after_closing_the_tab_is_found_when_billing_opens(client):
    gate, h, pub, live, _ = await _setup(client)
    gate.on("/v1/payment_links", 200, id="plink_2", short_url="https://rzp.io/i/def")
    await client.post("/product/billing/topups", json={"amount": 300}, headers=live)
    gate.on("/payment_links/plink_2", 200, status="paid", amount_paid=30000)
    assert client.wallet.balance == 0
    assert (await client.post("/product/billing/topups/sync", headers=live)).json() == {"added": 1}
    assert client.wallet.balance == 300
    assert (await client.post("/product/billing/topups/sync", headers=live)).json() == {"added": 0}


@pytest.mark.asyncio
async def test_without_a_connected_account_customers_cannot_pay_and_never_pay_the_platform(client):
    gate = Gate(client.mp)
    await base._live_reseller(client)
    await client.post("/product/auth/signup", json={"email": "cust@shop.com", "password": "password123", "name": "Cy"}, headers=SITE)
    tok = (await client.post("/product/auth/login", json={"email": "cust@shop.com", "password": "password123"}, headers=SITE)).cookies.get(config.SESSION_COOKIE_NAME)
    live = {"Authorization": f"Bearer {tok}", **SITE, config.ENVIRONMENT_HEADER: "live"}
    client.mp.setenv("RAZORPAY_KEY_ID", "platform_key")  # the platform has its own gateway; a reseller's customer must not use it
    client.mp.setenv("RAZORPAY_KEY_SECRET", "platform_secret")
    r = await client.post("/product/billing/topups", json={"amount": 500}, headers=live)
    assert r.status_code == 502 and "provider hasn't switched on online payments" in r.json()["detail"]["message"]
    assert (await client.get("/product/billing/summary", headers=live)).json()["payments_enabled"] is False
    assert gate.calls == []


@pytest.mark.asyncio
async def test_cashfree_and_stripe_start_a_hosted_page_and_confirm_with_the_gateway(client):
    gate, h, pub, live, _ = await _setup(client, "cashfree", {"client_id": "cf_id", "client_secret": "cf_secret"}, sandbox=True)
    gate.on("/pg/links", 200, link_id="x", link_url="https://payments-test.cashfree.com/links/abc", link_status="ACTIVE")
    t = (await client.post("/product/billing/topups", json={"amount": 250}, headers=live)).json()
    assert t["redirect_url"].startswith("https://payments-test.cashfree.com/")
    req = [c for c in gate.calls if str(c.url).endswith("/pg/links") and c.method == "POST"][0]
    assert "sandbox.cashfree.com" in str(req.url) and req.headers["x-client-id"] == "cf_id" and json.loads(req.content)["link_amount"] == 250
    gate.routes.pop("/pg/links")
    gate.on(f"/pg/links/{t['order_id']}", 200, link_status="PAID", link_amount_paid=250.0)
    assert (await client.get(f"/product/pay/return/{t['order_id']}")).headers["location"] == "/billing?topup=paid" and client.wallet.balance == 250


@pytest.mark.asyncio
async def test_stripe_checks_the_session_amount(client):
    gate, h, pub, live, _ = await _setup(client, "stripe", {"secret_key": "sk_live_zzz"})
    gate.on("/v1/checkout/sessions/cs_1", 200, payment_status="paid", amount_total=40000)
    gate.on("/v1/checkout/sessions", 200, id="cs_1", url="https://checkout.stripe.com/c/pay/cs_1")
    t = (await client.post("/product/billing/topups", json={"amount": 400}, headers=live)).json()
    form = parse_qs(gate.calls[-1].content.decode())
    assert form["line_items[0][price_data][unit_amount]"] == ["40000"] and form["line_items[0][price_data][currency]"] == ["inr"]
    gate.on("/v1/checkout/sessions/cs_1", 200, payment_status="paid", amount_total=1000)  # paid less than asked
    await client.get(f"/product/pay/return/{t['order_id']}")
    assert client.wallet.balance == 0
    gate.on("/v1/checkout/sessions/cs_1", 200, payment_status="paid", amount_total=40000)
    await client.get(f"/product/pay/return/{t['order_id']}")
    assert client.wallet.balance == 400


@pytest.mark.asyncio
async def test_payu_posts_a_signed_form_and_is_confirmed_by_its_own_api(client):
    gate, h, pub, live, _ = await _setup(client, "payu", {"merchant_key": "mk", "salt": "salty"})
    t = (await client.post("/product/billing/topups", json={"amount": 120}, headers=live)).json()
    f = t["form"]["fields"]
    assert t["redirect_url"] is None and t["form"]["action"] == "https://secure.payu.in/_payment" and f["amount"] == "120.00" and f["txnid"] == t["order_id"]
    want = hashlib.sha512(f"mk|{f['txnid']}|120.00|Wallet top-up|{f['firstname']}|{f['email']}|||||||||||salty".encode()).hexdigest()
    assert f["hash"] == want  # PayU's own hash order, with the five user fields and five reserved fields empty
    gate.on("postservice.php", 200, status=1, transaction_details={t["order_id"]: {"status": "success", "amt": "120.00"}})
    r = await client.post(f"/product/pay/return/{t['order_id']}", data={"status": "success"})
    assert r.headers["location"] == "/billing?topup=paid" and client.wallet.balance == 120
    verify = parse_qs(gate.calls[-1].content.decode())
    assert verify["hash"] == [hashlib.sha512(f"mk|verify_payment|{t['order_id']}|salty".encode()).hexdigest()]


def _paytm_open(signature: str, key: str) -> str:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    dec = Cipher(algorithms.AES(key.encode()), modes.CBC(b"@@@@&&&&####$$$$")).decryptor()
    raw = dec.update(base64.b64decode(signature)) + dec.finalize()
    unp = padding.PKCS7(128).unpadder()
    return (unp.update(raw) + unp.finalize()).decode()


@pytest.mark.asyncio
async def test_paytm_signs_requests_and_is_confirmed_by_its_status_api(client):
    key = "0123456789abcdef"
    gate, h, pub, live, _ = await _setup(client, "paytm", {"merchant_id": "MID123", "merchant_key": key})
    gate.on("/v3/order/status", 200, body={"resultInfo": {"resultStatus": "TXN_SUCCESS"}, "txnAmount": "180.00"})
    gate.on("/theia/api/v1/initiateTransaction", 200, body={"resultInfo": {"resultStatus": "S"}, "txnToken": "tok-1"})
    t = (await client.post("/product/billing/topups", json={"amount": 180}, headers=live)).json()
    assert t["form"]["fields"] == {"mid": "MID123", "orderId": t["order_id"], "txnToken": "tok-1"} and "showPaymentPage" in t["form"]["action"]
    sent = json.loads(gate.calls[-1].content)
    plain = _paytm_open(sent["head"]["signature"], key)
    salt = plain[64:]
    assert plain[:64] == hashlib.sha256(f"{json.dumps(sent['body'])}|{salt}".encode()).hexdigest()  # signed over exactly the body that was sent
    assert sent["body"]["txnAmount"] == {"value": "180.00", "currency": "INR"} and sent["body"]["orderId"] == t["order_id"]
    await client.post(f"/product/pay/return/{t['order_id']}", data={"STATUS": "TXN_SUCCESS"})
    assert client.wallet.balance == 180
    gate.on("/theia/api/v1/initiateTransaction", 200, body={"resultInfo": {"resultStatus": "F", "resultMsg": "bad mid"}})
    r = await client.post("/product/billing/topups", json={"amount": 180}, headers=live)
    assert r.status_code == 502 and "Paytm didn't accept" in r.json()["detail"]["message"]


@pytest.mark.asyncio
async def test_a_gateway_outage_leaves_the_payment_pending_not_lost_or_invented(client):
    gate, h, pub, live, _ = await _setup(client)
    gate.on("/v1/payment_links", 200, id="plink_3", short_url="https://rzp.io/i/ghi")
    t = (await client.post("/product/billing/topups", json={"amount": 200}, headers=live)).json()

    def boom(req):
        raise httpx.ConnectError("down")

    gate.routes["/payment_links/plink_3"] = boom
    assert (await client.get(f"/product/pay/return/{t['order_id']}")).headers["location"] == "/billing?topup=pending" and client.wallet.balance == 0
    gate.on("/payment_links/plink_3", 200, status="paid", amount_paid=20000)
    await client.post("/product/billing/topups/sync", headers=live)
    assert client.wallet.balance == 200


@pytest.mark.asyncio
async def test_low_balance_links_for_a_resellers_customer_use_the_resellers_gateway_never_the_platforms(client):
    from api.product import autotopup
    from api.tests.product.support import FakeMailer

    gate, h, pub, live, _ = await _setup(client)
    gate.on("/v1/payment_links", 200, id="plink_auto", short_url="https://rzp.io/i/auto")
    assert (await client.patch("/product/billing/settings", json={"auto_topup_enabled": True, "auto_topup_threshold": 100, "auto_topup_amount": 700}, headers=live)).status_code == 200

    class Platform:  # the platform's own gateway must not be touched for a reseller's customer
        name = "razorpay"

        async def create_link(self, *a, **k):
            raise AssertionError("the platform gateway was used")

    mailer = FakeMailer()
    async with client.session_factory() as s:
        assert await autotopup.send_links(s, client.wallet, mailer, provider=Platform()) == 1
    assert "https://rzp.io/i/auto" in mailer.sent[0][2]
    sent = json.loads([c for c in gate.calls if str(c.url).endswith("/payment_links")][-1].content)
    assert sent["amount"] == 70000
