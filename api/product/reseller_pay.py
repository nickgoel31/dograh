"""Payments through a reseller's own payment account.

A reseller connects their own Razorpay, Cashfree, Stripe, PayU or Paytm account. Their customers pay on the gateway's own page and the money goes
straight to the reseller's bank: we never hold it. We only credit the customer's wallet once the gateway itself confirms the payment.

How we know a payment is real: we never trust the browser coming back. We ask the gateway (with the reseller's keys) whether the order was paid,
and for how much. Anything it does not confirm stays unpaid.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import string
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from api.db.product_models import ProductPaymentModel, ProductResellerGatewayModel, ProductWorkspaceModel
from api.product import config
from api.product.payments import PaymentError
from api.utils.encryption import decrypt_json, encrypt_json

log = logging.getLogger(__name__)


def http_client() -> httpx.AsyncClient:
    """One place to open connections, so tests can swap in a fake gateway."""
    return httpx.AsyncClient(timeout=15)


@dataclass
class Start:
    provider_ref: str
    redirect_url: str | None = None  # a hosted page to send the customer to ...
    form: dict | None = None  # ... or a form to post them there: {"action": url, "fields": {...}}


# provider -> label and the keys the reseller must give. A field marked secret is never shown again once saved.
PROVIDERS: dict[str, dict] = {
    "razorpay": {"label": "Razorpay", "fields": [("key_id", "Key ID", False), ("key_secret", "Key secret", True)], "link": "https://dashboard.razorpay.com/app/keys"},
    "cashfree": {"label": "Cashfree", "fields": [("client_id", "App ID", False), ("client_secret", "Secret key", True)], "link": "https://merchant.cashfree.com/merchants/pg/developers/api-keys"},
    "stripe": {"label": "Stripe", "fields": [("secret_key", "Secret key", True)], "link": "https://dashboard.stripe.com/apikeys"},
    "payu": {"label": "PayU", "fields": [("merchant_key", "Merchant key", False), ("salt", "Salt", True)], "link": "https://payu.in"},
    "paytm": {"label": "Paytm", "fields": [("merchant_id", "Merchant ID", False), ("merchant_key", "Merchant key", True), ("website", "Website name (optional)", False)], "link": "https://dashboard.paytmpayments.com"},
}
OPTIONAL = {"website"}
SAFE_REF = string.ascii_lowercase + string.digits


def new_reference() -> str:
    return "rs" + uuid.uuid4().hex[:22]  # 24 letters and digits: accepted by every gateway (PayU allows 25)


def _paise(amount: float) -> int:
    return int(round(amount * 100))


def _enough(paid: float | int | str | None, want: float) -> bool:
    try:
        return float(paid or 0) + 0.005 >= want
    except (TypeError, ValueError):
        return False


async def _json(r: httpx.Response) -> dict:
    try:
        d = r.json()
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


class Gateway:
    name = ""

    def __init__(self, creds: dict, sandbox: bool = False):
        self.c, self.sandbox = creds, sandbox

    async def start(self, amount: float, ref: str, customer: dict, return_url: str) -> Start:
        raise NotImplementedError

    async def status(self, ref: str, provider_ref: str | None, amount: float) -> str:
        """'paid', 'failed' or 'pending', as the gateway itself reports it."""
        raise NotImplementedError

    async def check(self) -> str | None:
        """A problem with the keys (safe to show), or None when they look fine or cannot be checked cheaply."""
        return None

    def _bad_keys(self) -> PaymentError:
        return PaymentError(f"{PROVIDERS[self.name]['label']} did not accept these keys. Check them and try again.")


class Razorpay(Gateway):
    name = "razorpay"

    def _auth(self):
        return (self.c["key_id"], self.c["key_secret"])

    async def start(self, amount, ref, customer, return_url):
        body = {"amount": _paise(amount), "currency": config.CURRENCY, "reference_id": ref, "description": "Add money to your balance", "notify": {"email": False, "sms": False},
                "callback_url": return_url, "callback_method": "get"}
        if customer.get("email"):
            body["customer"] = {"email": customer["email"]}
        async with http_client() as c:
            r = await c.post("https://api.razorpay.com/v1/payment_links", auth=self._auth(), json=body)
        if r.status_code in (401, 403):
            raise self._bad_keys()
        if r.status_code >= 400:
            raise PaymentError("We couldn't start the payment. Please try again in a moment.")
        d = await _json(r)
        return Start(provider_ref=d["id"], redirect_url=d["short_url"])

    async def status(self, ref, provider_ref, amount):
        async with http_client() as c:
            r = await c.get(f"https://api.razorpay.com/v1/payment_links/{provider_ref}", auth=self._auth())
        d = await _json(r)
        if d.get("status") == "paid" and _enough(float(d.get("amount_paid") or 0) / 100, amount):
            return "paid"
        return "failed" if d.get("status") in ("expired", "cancelled") else "pending"

    async def check(self):
        async with http_client() as c:
            r = await c.get("https://api.razorpay.com/v1/payments", params={"count": 1}, auth=self._auth())
        return str(self._bad_keys()) if r.status_code in (401, 403) else None


class Cashfree(Gateway):
    name = "cashfree"

    @property
    def _base(self):
        return "https://sandbox.cashfree.com/pg" if self.sandbox else "https://api.cashfree.com/pg"

    def _headers(self):
        return {"x-client-id": self.c["client_id"], "x-client-secret": self.c["client_secret"], "x-api-version": "2023-08-01"}

    async def start(self, amount, ref, customer, return_url):
        body = {"link_id": ref, "link_amount": round(amount, 2), "link_currency": config.CURRENCY, "link_purpose": "Add money to your balance",
                "customer_details": {"customer_phone": customer.get("phone") or "9999999999", "customer_email": customer.get("email") or "", "customer_name": customer.get("name") or "Customer"},
                "link_notify": {"send_sms": False, "send_email": False}, "link_auto_reminders": False, "link_meta": {"return_url": return_url}}
        async with http_client() as c:
            r = await c.post(f"{self._base}/links", headers=self._headers(), json=body)
        if r.status_code in (401, 403):
            raise self._bad_keys()
        if r.status_code >= 400:
            raise PaymentError("We couldn't start the payment. Please try again in a moment.")
        d = await _json(r)
        return Start(provider_ref=ref, redirect_url=d["link_url"])  # the link id is the reference we chose

    async def status(self, ref, provider_ref, amount):
        async with http_client() as c:
            r = await c.get(f"{self._base}/links/{ref}", headers=self._headers())
        d = await _json(r)
        if d.get("link_status") == "PAID" and _enough(d.get("link_amount_paid"), amount):
            return "paid"
        return "failed" if d.get("link_status") in ("EXPIRED", "CANCELLED") else "pending"

    async def check(self):
        async with http_client() as c:
            r = await c.get(f"{self._base}/links/keycheck", headers=self._headers())
        return str(self._bad_keys()) if r.status_code in (401, 403) else None


class Stripe(Gateway):
    name = "stripe"

    async def start(self, amount, ref, customer, return_url):
        data = {"mode": "payment", "success_url": return_url, "cancel_url": return_url, "client_reference_id": ref, "line_items[0][quantity]": "1",
                "line_items[0][price_data][currency]": config.CURRENCY.lower(), "line_items[0][price_data][unit_amount]": str(_paise(amount)),
                "line_items[0][price_data][product_data][name]": "Add money to your balance"}
        if customer.get("email"):
            data["customer_email"] = customer["email"]
        async with http_client() as c:
            r = await c.post("https://api.stripe.com/v1/checkout/sessions", auth=(self.c["secret_key"], ""), data=data)
        if r.status_code in (401, 403):
            raise self._bad_keys()
        if r.status_code >= 400:
            raise PaymentError("We couldn't start the payment. Please try again in a moment.")
        d = await _json(r)
        return Start(provider_ref=d["id"], redirect_url=d["url"])

    async def status(self, ref, provider_ref, amount):
        async with http_client() as c:
            r = await c.get(f"https://api.stripe.com/v1/checkout/sessions/{provider_ref}", auth=(self.c["secret_key"], ""))
        d = await _json(r)
        if d.get("payment_status") == "paid" and _enough(float(d.get("amount_total") or 0) / 100, amount):
            return "paid"
        return "failed" if d.get("status") == "expired" else "pending"

    async def check(self):
        async with http_client() as c:
            r = await c.get("https://api.stripe.com/v1/balance", auth=(self.c["secret_key"], ""))
        return str(self._bad_keys()) if r.status_code in (401, 403) else None


class PayU(Gateway):
    name = "payu"

    @property
    def _pay(self):
        return "https://test.payu.in/_payment" if self.sandbox else "https://secure.payu.in/_payment"

    @property
    def _api(self):
        return "https://test.payu.in/merchant/postservice.php?form=2" if self.sandbox else "https://info.payu.in/merchant/postservice.php?form=2"

    @staticmethod
    def _sha(*parts: str) -> str:
        return hashlib.sha512("|".join(parts).encode()).hexdigest()

    async def start(self, amount, ref, customer, return_url):
        name = "".join(ch for ch in (customer.get("name") or "Customer") if ch.isalnum() or ch == " ").strip()[:40] or "Customer"
        amt, info, email = f"{amount:.2f}", "Wallet top-up", customer.get("email") or ""
        fields = {"key": self.c["merchant_key"], "txnid": ref, "amount": amt, "productinfo": info, "firstname": name, "email": email, "phone": customer.get("phone") or "",
                  "surl": return_url, "furl": return_url}
        # key|txnid|amount|productinfo|firstname|email|udf1..udf5|(five reserved, empty)|salt
        fields["hash"] = self._sha(self.c["merchant_key"], ref, amt, info, name, email, *([""] * 10), self.c["salt"])
        return Start(provider_ref=ref, form={"action": self._pay, "fields": fields})

    async def status(self, ref, provider_ref, amount):
        h = self._sha(self.c["merchant_key"], "verify_payment", ref, self.c["salt"])
        async with http_client() as c:
            r = await c.post(self._api, data={"key": self.c["merchant_key"], "command": "verify_payment", "var1": ref, "hash": h})
        d = await _json(r)
        t = (d.get("transaction_details") or {}).get(ref) or {}
        if str(t.get("status", "")).lower() == "success" and _enough(t.get("amt"), amount):
            return "paid"
        return "failed" if str(t.get("status", "")).lower() in ("failure", "failed") else "pending"


def paytm_signature(text: str, key: str) -> str:
    """Paytm's request signature: a SHA-256 of the text plus a 4-character salt, encrypted with the merchant key (AES-CBC)."""
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    salt = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(4))
    plain = (hashlib.sha256(f"{text}|{salt}".encode()).hexdigest() + salt).encode()
    padder = padding.PKCS7(128).padder()
    data = padder.update(plain) + padder.finalize()
    enc = Cipher(algorithms.AES(key.encode()), modes.CBC(b"@@@@&&&&####$$$$")).encryptor()
    return base64.b64encode(enc.update(data) + enc.finalize()).decode()


class Paytm(Gateway):
    name = "paytm"

    @property
    def _host(self):
        return "https://securegw-stage.paytm.in" if self.sandbox else "https://securegw.paytm.in"

    def _signed(self, body: dict) -> str:
        # The signature covers the exact text of "body", so it is serialised once, the same way it is signed.
        return json.dumps({"body": body, "head": {"signature": paytm_signature(json.dumps(body), self.c["merchant_key"])}})

    async def start(self, amount, ref, customer, return_url):
        mid, site = self.c["merchant_id"], self.c.get("website") or ("WEBSTAGING" if self.sandbox else "DEFAULT")
        body = {"requestType": "Payment", "mid": mid, "websiteName": site, "orderId": ref, "callbackUrl": return_url,
                "txnAmount": {"value": f"{amount:.2f}", "currency": config.CURRENCY}, "userInfo": {"custId": customer.get("id") or ref}}
        async with http_client() as c:
            r = await c.post(f"{self._host}/theia/api/v1/initiateTransaction", params={"mid": mid, "orderId": ref}, content=self._signed(body), headers={"Content-Type": "application/json"})
        d = (await _json(r)).get("body") or {}
        if (d.get("resultInfo") or {}).get("resultStatus") != "S" or not d.get("txnToken"):
            log.warning("Paytm refused to start an order: %s", (d.get("resultInfo") or {}).get("resultMsg"))
            raise PaymentError("Paytm didn't accept this payment. Check the Paytm details in your payment settings.")
        return Start(provider_ref=ref, form={"action": f"{self._host}/theia/api/v1/showPaymentPage?mid={mid}&orderId={ref}", "fields": {"mid": mid, "orderId": ref, "txnToken": d["txnToken"]}})

    async def status(self, ref, provider_ref, amount):
        body = {"mid": self.c["merchant_id"], "orderId": ref}
        async with http_client() as c:
            r = await c.post(f"{self._host}/v3/order/status", content=self._signed(body), headers={"Content-Type": "application/json"})
        d = (await _json(r)).get("body") or {}
        res = (d.get("resultInfo") or {}).get("resultStatus")
        if res == "TXN_SUCCESS" and _enough(d.get("txnAmount"), amount):
            return "paid"
        return "failed" if res == "TXN_FAILURE" else "pending"


GATEWAYS: dict[str, type[Gateway]] = {"razorpay": Razorpay, "cashfree": Cashfree, "stripe": Stripe, "payu": PayU, "paytm": Paytm}


# ---- keys: saved encrypted, never shown again -------------------------------------------------------------------------------------------------

def clean_credentials(provider: str, given: dict, existing: dict | None = None) -> dict:
    spec = PROVIDERS.get(provider)
    if spec is None:
        raise PaymentError("That payment service isn't supported.")
    out: dict = {}
    for key, label, secret in spec["fields"]:
        v = str((given or {}).get(key) or "").strip()
        if not v and existing and existing.get(key):
            v = existing[key]  # left blank: keep what was saved
        if not v and key not in OPTIONAL:
            raise PaymentError(f"Enter the {label}.")
        if len(v) > 200 or any(ch.isspace() for ch in v):
            raise PaymentError(f"The {label} doesn't look right.")
        if v:
            out[key] = v
    if provider == "paytm" and len(out["merchant_key"]) not in (16, 24, 32):
        raise PaymentError("The Paytm merchant key should be 16 characters long.")
    return out


def describe(row: ProductResellerGatewayModel) -> dict:
    spec, creds = PROVIDERS[row.provider], decrypt_json(row.secrets)
    shown = {k: ("•" * 6 + v[-4:] if secret else v) for k, _l, secret in spec["fields"] if (v := creds.get(k))}
    return {"provider": row.provider, "label": spec["label"], "sandbox": row.sandbox, "active": row.active, "keys": shown}


def catalog() -> list[dict]:
    return [{"provider": p, "label": s["label"], "link": s["link"], "fields": [{"key": k, "label": lb, "secret": sec, "optional": k in OPTIONAL} for k, lb, sec in s["fields"]]} for p, s in PROVIDERS.items()]


def _gateway(row: ProductResellerGatewayModel) -> Gateway:
    return GATEWAYS[row.provider](decrypt_json(row.secrets), row.sandbox)


async def save_gateway(session, reseller_ws_id: int, provider: str, given: dict, sandbox: bool) -> ProductResellerGatewayModel:
    row = await session.scalar(select(ProductResellerGatewayModel).where(ProductResellerGatewayModel.workspace_id == reseller_ws_id, ProductResellerGatewayModel.provider == provider))
    creds = clean_credentials(provider, given, decrypt_json(row.secrets) if row else None)
    try:
        problem = await GATEWAYS[provider](creds, sandbox).check()
    except httpx.HTTPError:
        raise PaymentError("We couldn't reach the payment service to check these keys. Please try again.")
    if problem:
        raise PaymentError(problem)
    if row is None:
        row = ProductResellerGatewayModel(workspace_id=reseller_ws_id, provider=provider, secrets="", sandbox=sandbox, active=False)
        session.add(row)
    row.secrets, row.sandbox = encrypt_json(creds), sandbox
    await session.commit()
    return row


async def active_gateway(session, reseller_ws_id: int | None) -> ProductResellerGatewayModel | None:
    if not reseller_ws_id:
        return None
    return await session.scalar(select(ProductResellerGatewayModel).where(ProductResellerGatewayModel.workspace_id == reseller_ws_id, ProductResellerGatewayModel.active.is_(True)))


async def has_gateway(session, ws: ProductWorkspaceModel) -> bool:
    return await active_gateway(session, ws.reseller_workspace_id) is not None


# ---- a customer's top-up -----------------------------------------------------------------------------------------------------------------------

async def begin(session, ws: ProductWorkspaceModel, customer: dict, amount: float, base_url: str) -> dict:
    """Start a top-up on the reseller's gateway. Returns what the browser needs to send the customer there."""
    row = await active_gateway(session, ws.reseller_workspace_id)
    if row is None:
        raise PaymentError("Your provider hasn't switched on online payments yet. Please contact them to add money.")
    from api.product import billing as bl

    tax, total = await bl.with_gst(session, ws, amount)
    ref = new_reference()
    try:
        started = await _gateway(row).start(total, ref, customer, f"{base_url.rstrip('/')}/api/v1/product/pay/return/{ref}")
    except (httpx.HTTPError, KeyError) as e:
        log.warning("Could not start a %s payment: %s", row.provider, e)
        raise PaymentError("We couldn't start the payment. Please try again in a moment.") from e
    session.add(ProductPaymentModel(workspace_id=ws.id, provider=row.provider, order_id=ref, amount=amount, tax=tax, currency=config.CURRENCY, kind="reseller",
                                    via_workspace_id=row.workspace_id, provider_ref=started.provider_ref))
    await session.commit()
    return {"order_id": ref, "redirect_url": started.redirect_url, "form": started.form, "total": total}


async def refresh(session, wallet, pay: ProductPaymentModel) -> str:
    """Ask the gateway if this order was paid and, if so, add the money (once). Returns 'paid', 'failed' or 'pending'."""
    if pay.status == "paid":
        return "paid"
    row = await session.scalar(select(ProductResellerGatewayModel).where(ProductResellerGatewayModel.workspace_id == pay.via_workspace_id, ProductResellerGatewayModel.provider == pay.provider))
    if row is None:
        return "pending"
    try:
        state = await _gateway(row).status(pay.order_id, pay.provider_ref, round(pay.amount + (pay.tax or 0), 2))
    except Exception as e:  # noqa: BLE001  a gateway hiccup must never lose or invent a payment: it just stays pending
        log.warning("Could not check %s order %s: %s", pay.provider, pay.order_id, e)
        return "pending"
    if state == "paid":
        from api.product.billing_router import _settle  # the same exactly-once credit the platform's own payments use

        await _settle(session, wallet, pay, pay.provider_ref)
    elif state == "failed" and pay.status == "created":
        pay.status = "canceled"
        await session.commit()
    return state


async def sync_recent(session, wallet, ws: ProductWorkspaceModel) -> int:
    """Settle payments the customer paid but never came back from (closed the tab). Run when they open Billing."""
    since = datetime.now(UTC) - timedelta(days=2)
    rows = (await session.scalars(select(ProductPaymentModel).where(ProductPaymentModel.workspace_id == ws.id, ProductPaymentModel.kind == "reseller",
                                                                   ProductPaymentModel.status == "created", ProductPaymentModel.created_at >= since))).all()
    done = 0
    for p in rows:
        if await refresh(session, wallet, p) == "paid":
            done += 1
    return done
