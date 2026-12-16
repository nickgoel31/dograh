"""What the platform owner controls per account: what a sub-account sees (prices, wallet), the main account's numbers lent for outbound calls,
calls at once, hand-set prices per minute, sub-accounts and member roles."""

import contextlib
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from sqlalchemy import select

from api.db import db_client, models, product_models
from api.db.models import UserModel
from api.product import config, ivr as ivr_mod, ivr_router, rates, subaccounts, subaccounts_router
from api.services.billing import wallet_service
from api.tests.product.support import bearer, make_client, signup

PW = product_models.ProductWorkspaceModel


@pytest_asyncio.fixture
async def client(monkeypatch):
    async with make_client(monkeypatch) as c:
        app = c._transport.app  # type: ignore[attr-defined]
        app.include_router(subaccounts_router.router)
        app.include_router(ivr_router.router)

        @contextlib.asynccontextmanager
        async def _sess():
            async with c.session_factory() as s:
                yield s

        async def _prepare(session, org_id, now):
            return await wallet_service._lock_org(session, org_id)

        monkeypatch.setattr(wallet_service, "_session", _sess)
        monkeypatch.setattr(wallet_service, "_prepare", _prepare)
        monkeypatch.setattr(db_client, "async_session", c.session_factory)  # the dialing lookups read the same test database
        c.mp = monkeypatch
        yield c


def _as(h, public_id):
    return {**h, config.WORKSPACE_HEADER: public_id, config.ENVIRONMENT_HEADER: "live"}


async def _main(client, email="boss@x.com"):
    _, tok = await signup(client, email)
    h = bearer(tok)
    async with client.session_factory() as s:
        ws = (await s.execute(select(PW).where(PW.parent_workspace_id.is_(None)))).scalars().first()
        return h, ws.public_id, ws.id, ws.live_org_id


async def _admin(client):
    h = bearer((await signup(client, "owner@twjlabs.com"))[1])
    client.mp.setenv("PRODUCT_ADMIN_EMAILS", "owner@twjlabs.com")
    async with client.session_factory() as s:
        u = (await s.execute(select(UserModel).where(UserModel.email == "owner@twjlabs.com"))).scalar_one()
        u.is_superuser = True
        await s.commit()
    return h


async def _world(client):
    """A main account with one sub-account, and the platform owner."""
    h, pub, pid, porg = await _main(client)
    sub = (await client.post("/product/subaccounts", json={"name": "Branch"}, headers=_as(h, pub))).json()
    return h, pub, pid, porg, sub["id"], await _admin(client)


@pytest.mark.asyncio
async def test_a_sub_account_starts_without_prices_or_wallet_and_the_owner_can_switch_them_on(client):
    h, pub, _, _, sub, admin = await _world(client)
    me = (await client.get("/product/me", headers=_as(h, sub))).json()["current_workspace"]
    assert me["sub_account"] and me["sees_wallet"] is False and me["sees_pricing"] is False
    main = (await client.get("/product/me", headers=_as(h, pub))).json()["current_workspace"]
    assert main["sees_wallet"] is True and main["sees_pricing"] is True

    # the wallet, billing pages and price list are closed to the sub-account and open to the main account
    for path in ("/product/billing/wallet", "/product/billing/summary", "/product/billing/usage", "/product/billing/payments", "/product/billing/invoices"):
        r = await client.get(path, headers=_as(h, sub))
        assert r.status_code == 403 and r.json()["detail"]["code"] == "wallet_hidden", path
    assert (await client.post("/product/billing/topups", json={"amount": 500}, headers=_as(h, sub))).json()["detail"]["code"] == "wallet_hidden"
    assert (await client.get("/product/billing/pricing", headers=_as(h, sub))).json()["detail"]["code"] == "pricing_hidden"
    assert (await client.get("/product/billing/wallet", headers=_as(h, pub))).status_code == 200
    assert (await client.get("/product/billing/pricing", headers=_as(h, pub))).status_code == 200

    # the platform owner switches each one on; a main account has nothing to switch
    assert (await client.put(f"/product/admin/workspaces/{sub}/access", json={"show_wallet": True}, headers=admin)).json() == {"show_pricing": False, "show_wallet": True, "use_parent_numbers": True, "products": ["voice", "chat", "ivr", "api"]}
    assert (await client.get("/product/billing/wallet", headers=_as(h, sub))).status_code == 200
    assert (await client.get("/product/billing/pricing", headers=_as(h, sub))).status_code == 403
    assert (await client.put(f"/product/admin/workspaces/{pub}/access", json={"show_wallet": False}, headers=admin)).json()["detail"]["code"] == "not_a_sub_account"
    assert (await client.put(f"/product/admin/workspaces/{sub}/access", json={"show_wallet": True}, headers=h)).status_code == 403  # only the platform owner


@pytest.mark.asyncio
async def test_calls_carry_no_prices_for_a_sub_account(client):
    h, pub, pid, _, sub, _ = await _world(client)
    async with client.session_factory() as s:
        child = (await s.execute(select(PW).where(PW.public_id == sub))).scalar_one()
        ivr = product_models.ProductIvrModel(public_id="ivr_t1", workspace_id=child.id, name="Front", status="live", flow={"start": "a", "nodes": {"a": {"type": "hangup", "say": "Bye"}}}, settings={})
        s.add(ivr)
        await s.flush()
        s.add(product_models.ProductIvrCallModel(ivr_id=ivr.id, workspace_id=child.id, org_id=child.live_org_id, call_uuid="c1", from_number="+919800000001", to_number="+911", trail=[], vars={},
                                                 started_at=datetime.now(UTC), last_at=datetime.now(UTC), billed=True, minutes=1.0, amount=1.0))
        await s.commit()
    rows = (await client.get("/product/ivr/calls", headers=_as(h, sub))).json()
    assert len(rows) == 1 and rows[0]["cost"] is None and rows[0]["billed"] is None
    detail = (await client.get(f"/product/ivr/calls/{rows[0]['id']}", headers=_as(h, sub))).json()
    assert detail["cost"] is None and detail["minutes"] is None
    csv_ = (await client.get("/product/ivr/calls/export?format=csv", headers=_as(h, sub))).text
    assert "Cost" not in csv_ and "Billed" not in csv_ and "+919800000001" in csv_
    assert (await client.get("/product/ivr/options", headers=_as(h, sub))).json()["pricing"] == []
    assert (await client.get("/product/ivr/options", headers=_as(h, pub))).json()["pricing"] != []

    # home and analytics keep every call figure and leave the money ones empty
    assert (await client.get("/product/home/summary", headers=_as(h, sub))).json()["kpis"]["spend"] is None
    assert (await client.get("/product/home/summary", headers=_as(h, pub))).json()["kpis"]["spend"] is not None
    cur = (await client.get("/product/analytics", headers=_as(h, sub))).json()["current"]
    assert cur["total_cost"] is None and cur["per_minute"] is None and cur["per_call"] is None and "calls" in cur
    assert (await client.get("/product/analytics", headers=_as(h, pub))).json()["current"]["total_cost"] is not None
    assert (await client.get("/product/conversations/export/csv", headers=_as(h, sub))).text.splitlines()[0].endswith("Outcome")
    assert (await client.get("/product/conversations/export/csv", headers=_as(h, pub))).text.splitlines()[0].endswith("Cost")


@pytest.mark.asyncio
async def test_a_sub_account_dials_from_the_main_accounts_numbers_and_cannot_answer_or_change_them(client):
    h, pub, pid, porg, sub, admin = await _world(client)
    async with client.session_factory() as s:
        child = (await s.execute(select(PW).where(PW.public_id == sub))).scalar_one()
        cfg = models.TelephonyConfigurationModel(organization_id=porg, name="Main line", provider="plivo", credentials={}, is_default_outbound=True)
        s.add(cfg)
        await s.flush()
        num = models.TelephonyPhoneNumberModel(organization_id=porg, telephony_configuration_id=cfg.id, address="+912269985461", address_normalized="+912269985461", address_type="pstn",
                                               inbound_workflow_id=None, extra_metadata={"monthly": 99})
        s.add(num)
        await s.commit()
        cfg_id, child_org = cfg.id, child.live_org_id

    shown = (await client.get("/product/numbers", headers=_as(h, sub))).json()
    assert [(n["number"], n["shared"], n["agent_id"], n["monthly"]) for n in shown] == [("+912269985461", True, None, 0.0)]
    mine = (await client.get("/product/numbers", headers=_as(h, pub))).json()
    assert [(n["number"], n["shared"]) for n in mine] == [("+912269985461", False)]
    # it is the main account's number: the sub-account cannot point, edit or release it
    nid = shown[0]["id"]
    assert (await client.post(f"/product/numbers/{nid}/assign", json={"agent_id": None}, headers=_as(h, sub))).status_code == 404
    assert (await client.patch(f"/product/numbers/{nid}", json={"label": "mine now"}, headers=_as(h, sub))).status_code == 404
    assert (await client.delete(f"/product/numbers/{nid}", headers=_as(h, sub))).status_code == 404

    # the dialing lookups see the main account's settings for the sub-account, and nobody else's
    assert (await db_client.get_outbound_default_configuration(child_org)).id == cfg_id
    assert (await db_client.get_outbound_configuration(cfg_id, child_org)).id == cfg_id
    assert await db_client.get_default_telephony_configuration(child_org) is None  # the settings pages still see nothing of the main account's
    assert await db_client.get_telephony_configuration_for_org(cfg_id, child_org) is None
    _, other_tok = await signup(client, "stranger@x.com")
    async with client.session_factory() as s:
        stranger = (await s.execute(select(PW).where(PW.owner_user_id != 0, PW.public_id.notin_([pub, sub])))).scalars().first()
        stranger_org = stranger.live_org_id
    assert await db_client.get_outbound_default_configuration(stranger_org) is None

    # switched off, the sub-account is on its own again
    await client.put(f"/product/admin/workspaces/{sub}/access", json={"use_parent_numbers": False}, headers=admin)
    assert (await client.get("/product/numbers", headers=_as(h, sub))).json() == []
    assert await db_client.get_outbound_default_configuration(child_org) is None


@pytest.mark.asyncio
async def test_the_owner_sets_calls_at_once_for_a_main_account_and_its_sub_accounts_stay_under_it(client):
    h, pub, pid, porg, sub, admin = await _world(client)
    got = (await client.put(f"/product/admin/workspaces/{pub}/concurrency", json={"limit": 5}, headers=admin)).json()
    assert got["concurrency"] == 5 and got["sub_accounts_lowered"] == 1  # the sub-account had no limit of its own: it now has the main account's
    detail = (await client.get(f"/product/admin/workspaces/{pub}", headers=admin)).json()["account"]
    assert detail["concurrency"] == 5 and detail["subaccounts"][0]["concurrency"] == 5

    # a sub-account cannot be given more than the main account has, by the owner or by the main account itself
    assert (await client.put(f"/product/admin/workspaces/{sub}/concurrency", json={"limit": 9}, headers=admin)).json()["detail"]["code"] == "over_parent_limit"
    assert (await client.patch(f"/product/subaccounts/{sub}", json={"max_concurrent": 9}, headers=_as(h, pub))).json()["detail"]["code"] == "over_parent_limit"
    assert (await client.put(f"/product/admin/workspaces/{sub}/concurrency", json={"limit": 2}, headers=admin)).json()["concurrency"] == 2

    # lowering the main account's limit pulls the sub-accounts down with it; a new sub-account starts at the main account's limit
    assert (await client.put(f"/product/admin/workspaces/{pub}/concurrency", json={"limit": 1}, headers=admin)).json()["sub_accounts_lowered"] == 1
    made = (await client.post("/product/subaccounts", json={"name": "Branch 2"}, headers=_as(h, pub))).json()
    assert made["max_concurrent"] == 1
    # main accounts decide for themselves only through the owner
    assert (await client.put(f"/product/admin/workspaces/{pub}/concurrency", json={"limit": 3}, headers=h)).status_code == 403
    assert (await client.put(f"/product/admin/workspaces/{pub}/concurrency", json={"limit": 0}, headers=admin)).status_code == 422


@pytest.mark.asyncio
async def test_the_owner_sets_a_price_per_minute_for_one_account(client):
    h, pub, pid, porg, sub, admin = await _world(client)
    async with client.session_factory() as s:
        org = await s.get(models.OrganizationModel, porg)
        org.wallet_enabled, org.billing_rate = True, 2.0
        await s.commit()
        ws = await s.get(PW, pid)
        standard = await rates.workspace_rate(s, ws)
    out = (await client.put(f"/product/admin/workspaces/{pub}/rates", json={"voice_rate": 3.25, "set_voice": True, "ivr_rate": 0.4, "set_ivr": True}, headers=admin)).json()
    assert out["voice_rate"] == 3.25 and out["ivr_rate"] == 0.4 and out["standard_voice_rate"] == config.PRICE_PER_MIN
    async with client.session_factory() as s:
        ws, child = await s.get(PW, pid), (await s.execute(select(PW).where(PW.public_id == sub))).scalar_one()
        assert await rates.workspace_rate(s, ws) == 3.25
        assert (await s.get(models.OrganizationModel, porg)).billing_rate == 3.25  # the wallet bills at it
        assert await rates.workspace_rate(s, child) == 3.25  # a sub-account on the shared wallet pays the main account's price
        assert await ivr_mod.rate_for(s, ws, 60) == 0.4 and await ivr_mod.rate_for(s, child, 60) == 0.4
        assert await ivr_mod.rate_for(s, ws, 30) == ivr_mod.rate_per_minute(30)  # the 30-second price is its own setting
    out30 = (await client.put(f"/product/admin/workspaces/{pub}/rates", json={"ivr_rate_30": 0.7, "set_ivr_30": True}, headers=admin)).json()
    assert out30["ivr_rate_30"] == 0.7 and out30["ivr_rate"] == 0.4
    async with client.session_factory() as s:
        ws, child = await s.get(PW, pid), (await s.execute(select(PW).where(PW.public_id == sub))).scalar_one()
        assert await ivr_mod.rate_for(s, ws, 30) == 0.7 and await ivr_mod.rate_for(s, child, 30) == 0.7 and await ivr_mod.rate_for(s, ws, 60) == 0.4
    summary = (await client.get("/product/billing/summary", headers=_as(h, pub))).json()
    assert summary["price_per_min"] == 3.25

    # the sub-account is not priced on its own while it shares the wallet; on its own wallet it can be
    assert (await client.put(f"/product/admin/workspaces/{sub}/rates", json={"voice_rate": 9, "set_voice": True}, headers=admin)).json()["detail"]["code"] == "shared_wallet"
    await client.patch(f"/product/admin/workspaces/{sub}/sub-account", json={"billing": "own"}, headers=admin)
    assert (await client.put(f"/product/admin/workspaces/{sub}/rates", json={"voice_rate": 1.5, "set_voice": True}, headers=admin)).json()["voice_rate"] == 1.5

    # clearing goes back to the standard price; nonsense is refused
    await client.put(f"/product/admin/workspaces/{pub}/rates", json={"set_voice": True, "set_ivr": True}, headers=admin)
    async with client.session_factory() as s:
        ws = await s.get(PW, pid)
        assert await rates.workspace_rate(s, ws) == standard and await ivr_mod.rate_for(s, ws, 60) == ivr_mod.rate_per_minute(60)
    assert (await client.put(f"/product/admin/workspaces/{pub}/rates", json={"voice_rate": -1, "set_voice": True}, headers=admin)).status_code == 422
    assert (await client.put(f"/product/admin/workspaces/{pub}/rates", json={}, headers=admin)).json()["detail"]["code"] == "nothing_to_change"
    assert (await client.put(f"/product/admin/workspaces/{pub}/rates", json={"voice_rate": 1, "set_voice": True}, headers=h)).status_code == 403


@pytest.mark.asyncio
async def test_the_owner_can_add_and_run_sub_accounts_and_change_roles(client):
    h, pub, pid, porg, sub, admin = await _world(client)
    made = (await client.post(f"/product/admin/workspaces/{pub}/sub-accounts", json={"name": "Added by owner", "max_concurrent": 2}, headers=admin)).json()
    listed = (await client.get(f"/product/admin/workspaces/{pub}", headers=admin)).json()["account"]["subaccounts"]
    assert {s["name"] for s in listed} == {"Branch", "Added by owner"}
    new = next(s for s in listed if s["id"] == made["id"])
    assert new["show_pricing"] is False and new["show_wallet"] is False and new["use_parent_numbers"] is True and new["concurrency"] == 2 and new["billing"] == "shared"
    assert (await client.post(f"/product/admin/workspaces/{made['id']}/sub-accounts", json={"name": "Nested"}, headers=admin)).json()["detail"]["code"] == "not_a_parent"
    assert (await client.post(f"/product/admin/workspaces/{pub}/sub-accounts", json={"name": "x"}, headers=h)).status_code == 403

    paused = (await client.patch(f"/product/admin/workspaces/{made['id']}/sub-account", json={"paused": True, "cap_minutes": 100}, headers=admin)).json()
    assert paused["suspended"] is True
    after = next(s for s in (await client.get(f"/product/admin/workspaces/{pub}", headers=admin)).json()["account"]["subaccounts"] if s["id"] == made["id"])
    assert after["suspended"] is True and after["cap_minutes"] == 100
    assert (await client.patch(f"/product/admin/workspaces/{pub}/sub-account", json={"paused": True}, headers=admin)).json()["detail"]["code"] == "not_a_sub_account"
    sub_detail = (await client.get(f"/product/admin/workspaces/{sub}", headers=admin)).json()["account"]
    assert sub_detail["is_sub"] and sub_detail["parent"]["id"] == pub

    # roles: change one, and an account cannot lose its last owner
    _, other_tok = await signup(client, "ops@x.com")
    async with client.session_factory() as s:
        parent_ws = await s.get(PW, pid)
        other = (await s.execute(select(UserModel).where(UserModel.email == "ops@x.com"))).scalar_one()
        s.add(product_models.ProductMembershipModel(workspace_id=parent_ws.id, user_id=other.id, role="developer"))
        await s.commit()
    assert (await client.put(f"/product/admin/workspaces/{pub}/members", json={"email": "ops@x.com", "role": "viewer"}, headers=admin)).json()["role"] == "viewer"
    assert (await client.put(f"/product/admin/workspaces/{pub}/members", json={"email": "boss@x.com", "role": "admin"}, headers=admin)).json()["detail"]["code"] == "last_owner"
    assert (await client.put(f"/product/admin/workspaces/{pub}/members", json={"email": "boss@x.com", "role": "wizard"}, headers=admin)).json()["detail"]["code"] == "bad_role"
    assert (await client.put(f"/product/admin/workspaces/{pub}/members", json={"email": "nobody@x.com", "role": "viewer"}, headers=admin)).status_code == 404
    assert (await client.put(f"/product/admin/workspaces/{pub}/members", json={"email": "ops@x.com", "role": "owner"}, headers=h)).status_code == 403


@pytest.mark.asyncio
async def test_a_sub_account_passes_every_number_check_with_the_main_accounts_number(client):
    """Campaigns, "Call me" and IVR test calls each look for a number to call from before dialing."""
    from api.utils import rate_limit

    h, pub, pid, porg, sub, admin = await _world(client)
    placed = []

    async def dial(config, from_number, to_number, answer_url):
        placed.append((config.organization_id, from_number, to_number))

    async def no_limit(*a, **k):
        return None

    client.mp.setattr(ivr_mod, "dial_out", dial)
    client.mp.setattr(rate_limit, "enforce", no_limit)
    async with client.session_factory() as s:
        cfg = models.TelephonyConfigurationModel(organization_id=porg, name="Main line", provider="plivo", credentials={}, is_default_outbound=True)
        s.add(cfg)
        await s.flush()
        s.add(models.TelephonyPhoneNumberModel(organization_id=porg, telephony_configuration_id=cfg.id, address="+912269985461", address_normalized="+912269985461", address_type="pstn", extra_metadata={}))
        await s.commit()
        child = (await s.execute(select(PW).where(PW.public_id == sub))).scalar_one()
        child_org = child.live_org_id
        assert await subaccounts.dialing_orgs(s, child) == [child_org, porg]  # what the agent campaign and "Call me" checks count

    made = await client.post("/product/ivr", json={"name": "Branch menu"}, headers=_as(h, sub))
    assert made.status_code == 201, made.text
    url = f"/product/ivr/{made.json()['id']}/test-call"
    body = {"number": "+919876543210", "mine": True}
    r = await client.post(url, json=body, headers=_as(h, sub))
    assert r.status_code == 200, r.text
    assert placed == [(porg, "+912269985461", "+919876543210")]

    await client.put(f"/product/admin/workspaces/{sub}/access", json={"use_parent_numbers": False}, headers=admin)
    async with client.session_factory() as s:
        child = (await s.execute(select(PW).where(PW.public_id == sub))).scalar_one()
        assert await subaccounts.dialing_orgs(s, child) == [child_org]
    assert (await client.post(url, json=body, headers=_as(h, sub))).json()["detail"]["code"] == "no_number"
    assert len(placed) == 1
