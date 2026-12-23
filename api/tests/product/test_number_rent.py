"""Rent for Indian numbers, and individuals approved under the platform's own verification (PRODUCT_KYC_SHARED_ID)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from api.db import models, product_models
from api.product import number_providers, number_rent, numbers_router
from api.tests.product.support import bearer, signup
from api.tests.product.test_phase_e import PDF, client, workspace  # noqa: F401 - the shared fixture and helpers


class Carrier(number_providers.SandboxNumbers):
    name = "plivo"

    def __init__(self):
        self.applications = []

    async def purchase(self, number, webhook_url, compliance_id=None):
        self.applications.append(compliance_id)
        return f"ref-{number}"


def _setup(monkeypatch, shared="cmp-owner"):
    carrier = Carrier()
    monkeypatch.setattr(numbers_router.providers, "provider_for", lambda env: carrier)
    monkeypatch.setenv("PRODUCT_KYC_SHARED_ID", shared)
    monkeypatch.setenv("PRODUCT_KYC_AUTO", "0")
    return carrier


def _form(kind="individual"):
    return {"business_name": "Asha Rao", "business_type": kind, "contact_name": "Asha Rao", "contact_email": "asha@x.in", "contact_phone": "+919999999999",
            "address": "12 MG Road", "city": "Pune", "state": "Maharashtra", "postal_code": "411001", "pan": "ABCDE1234F",
            "documents": [{"kind": "pan", "name": "pan.pdf", "mime": "application/pdf", "data_b64": PDF}]}


async def _live(client, email="a@x.com"):
    _, tok = await signup(client, email)
    return {**bearer(tok), "X-Environment": "live"}


async def _offers(client, h):
    return (await client.get("/product/numbers/available?country=IN", headers=h)).json()


async def test_an_individual_is_approved_at_once_and_pays_400_every_month(client, monkeypatch):
    carrier = _setup(monkeypatch)
    live = await _live(client)
    before = (await client.get("/product/kyc", headers=live)).json()
    assert (before["rent_own"], before["rent_individual"]) == (300, 400)
    need = (await client.get("/product/kyc/requirements?business_type=individual", headers=live)).json()
    assert need["instant"] and need["rent"] == 400 and [d["kind"] for d in need["documents"]] == ["pan"]
    sent = (await client.put("/product/kyc", json=_form(), headers=live)).json()
    assert sent["status"] == "approved" and sent["shared"]

    offers = await _offers(client, live)
    assert offers[0]["monthly"] == 400
    toll = await client.post("/product/numbers", json={"number": "+911800123456", "kind": "toll_free"}, headers=live)
    assert toll.json()["detail"]["code"] == "local_only"
    client.wallet.balance = 399
    r = await client.post("/product/numbers", json={"number": offers[0]["number"]}, headers=live)
    assert r.status_code == 402 and r.json()["detail"]["code"] == "low_balance" and not carrier.applications  # nothing bought, nothing taken

    client.wallet.balance = 500
    r = await client.post("/product/numbers", json={"number": offers[0]["number"]}, headers=live)
    assert r.status_code == 201 and r.json()["monthly"] == 400
    assert client.wallet.balance == 100 and carrier.applications == ["cmp-owner"]
    assert (await client.post("/product/numbers", json={"number": offers[1]["number"]}, headers=live)).json()["detail"]["code"] == "one_number"

    async with client.session_factory() as s:
        assert await number_rent.renew_all(s, client.wallet) == 0  # not due yet
        row = (await s.execute(select(models.TelephonyPhoneNumberModel))).scalar_one()
        row.extra_metadata = {**row.extra_metadata, "rent_next": (datetime.now(UTC) - timedelta(days=1)).isoformat()}
        await s.commit()
        assert await number_rent.renew_all(s, client.wallet) == 1
        assert await number_rent.renew_all(s, client.wallet) == 0  # once a month
    assert client.wallet.balance == -300  # still charged: calls pause until they add money


async def test_a_business_keeps_its_own_verification_and_pays_300(client, monkeypatch):
    carrier = _setup(monkeypatch)
    monkeypatch.setenv("PRODUCT_OPS_SECRET", "ops-secret")
    live = await _live(client)
    form = _form("company")
    form["documents"].append({"kind": "address_proof", "name": "bill.pdf", "mime": "application/pdf", "data_b64": PDF})
    assert (await client.put("/product/kyc", json=form, headers=live)).json()["status"] == "submitted"
    ws = (await workspace(client)).id
    await client.post(f"/product/ops/kyc/{ws}", json={"status": "approved"}, headers={"X-Ops-Secret": "ops-secret"})
    client.wallet.balance = 1000
    offers = await _offers(client, live)
    assert offers[0]["monthly"] == 300
    assert (await client.post("/product/numbers", json={"number": offers[0]["number"]}, headers=live)).status_code == 201
    assert client.wallet.balance == 700 and carrier.applications == [None]


async def test_a_rejected_individual_cannot_approve_themselves_again(client, monkeypatch):
    _setup(monkeypatch)
    monkeypatch.setenv("PRODUCT_OPS_SECRET", "ops-secret")
    live = await _live(client)
    assert (await client.put("/product/kyc", json=_form(), headers=live)).json()["status"] == "approved"
    ws = (await workspace(client)).id
    ops = {"X-Ops-Secret": "ops-secret"}
    await client.post(f"/product/ops/kyc/{ws}", json={"status": "rejected", "note": "complaints"}, headers=ops)
    assert (await client.get("/product/kyc/requirements?business_type=individual", headers=live)).json()["instant"] is False
    form = _form()
    form["documents"].append({"kind": "address_proof", "name": "bill.pdf", "mime": "application/pdf", "data_b64": PDF})
    assert (await client.put("/product/kyc", json=form, headers=live)).json()["status"] == "submitted"
    await client.post(f"/product/ops/kyc/{ws}", json={"status": "approved"}, headers=ops)  # by you: it goes on your verification
    assert (await client.get("/product/kyc", headers=live)).json()["shared"] is True


async def test_without_the_switch_individuals_are_checked_as_before(client, monkeypatch):
    _setup(monkeypatch, shared="")
    live = await _live(client)
    assert (await client.get("/product/kyc", headers=live)).json()["rent_individual"] is None
    form = _form()
    form["documents"].append({"kind": "address_proof", "name": "bill.pdf", "mime": "application/pdf", "data_b64": PDF})
    assert (await client.put("/product/kyc", json=form, headers=live)).json()["status"] == "submitted"


async def test_a_companys_customer_and_the_company_both_pay_the_rent(client, monkeypatch):
    _setup(monkeypatch)
    await _live(client, "company@x.com")
    company = await workspace(client)
    client.cookies.clear()
    live = await _live(client, "customer@x.com")
    async with client.session_factory() as s:
        rows = (await s.execute(select(product_models.ProductWorkspaceModel).order_by(product_models.ProductWorkspaceModel.id))).scalars().all()
        rows[-1].reseller_workspace_id = company.id
        await s.commit()
    await client.put("/product/kyc", json=_form(), headers=live)
    offers = await _offers(client, live)
    client.wallet.balance = 1000
    r = await client.post("/product/numbers", json={"number": offers[0]["number"]}, headers=live)
    assert r.json()["detail"]["code"] == "seller_unavailable"  # the company's own wallet is empty
    async with client.session_factory() as s:
        org = await s.get(models.OrganizationModel, company.live_org_id)
        org.balance = 900
        await s.commit()
    assert (await client.post("/product/numbers", json={"number": offers[0]["number"]}, headers=live)).status_code == 201
    assert sorted(a for _, a in client.wallet.debits) == [400, 400] and company.live_org_id in [o for o, _ in client.wallet.debits]
