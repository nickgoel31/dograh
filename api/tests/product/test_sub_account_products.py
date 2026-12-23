"""A sub-account's products (voice agents, chat agents, IVR, the Swarvo API) and its own sign-ins (email and password)."""

import pytest

from api.product import config
from api.tests.product.test_account_controls import _as, _world, client  # noqa: F401 - the shared fixture


@pytest.mark.asyncio
async def test_a_sub_account_only_gets_the_products_it_was_given(client):  # noqa: F811
    h, pub, _, _, sub, admin = await _world(client)
    me = (await client.get("/product/me", headers=_as(h, sub))).json()["current_workspace"]
    assert me["products"] == ["voice", "chat", "ivr", "api"]  # nothing chosen yet: everything
    assert (await client.get("/product/ivr", headers=_as(h, sub))).status_code == 200

    # the main account gives it voice agents only: IVR is closed for it, the main account keeps everything
    out = (await client.patch(f"/product/subaccounts/{sub}", json={"products": ["voice"]}, headers=_as(h, pub))).json()
    assert out["products"] == ["voice"]
    assert (await client.get("/product/me", headers=_as(h, sub))).json()["current_workspace"]["products"] == ["voice"]
    r = await client.get("/product/ivr", headers=_as(h, sub))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "product_not_enabled"
    assert (await client.get("/product/ivr", headers=_as(h, pub))).status_code == 200

    # the platform owner switches IVR on as well; an empty list or nonsense is refused
    r = (await client.put(f"/product/admin/workspaces/{sub}/access", json={"products": ["ivr", "voice", "bogus"]}, headers=admin)).json()
    assert r["products"] == ["voice", "ivr"]
    assert (await client.get("/product/ivr", headers=_as(h, sub))).status_code == 200
    assert (await client.put(f"/product/admin/workspaces/{sub}/access", json={"products": []}, headers=admin)).json()["detail"]["code"] == "no_products"
    detail = (await client.get(f"/product/admin/workspaces/{sub}", headers=admin)).json()["account"]
    assert detail["products"] == ["voice", "ivr"] and [p["id"] for p in detail["all_products"]] == ["voice", "chat", "ivr", "api"]

    # all of them again is stored as "everything"
    out = (await client.patch(f"/product/subaccounts/{sub}", json={"products": ["api", "ivr", "chat", "voice"]}, headers=_as(h, pub))).json()
    assert out["products"] == ["voice", "chat", "ivr", "api"]


@pytest.mark.asyncio
async def test_a_sub_account_can_have_its_own_email_and_password_that_opens_only_it(client):  # noqa: F811
    h, pub, _, _, sub, admin = await _world(client)
    r = await client.post(f"/product/subaccounts/{sub}/logins", json={"email": "Branch@Shop.com", "password": "branch-pass-1", "name": "Branch desk"}, headers=_as(h, pub))
    assert r.status_code == 201 and r.json() == {"email": "branch@shop.com", "role": "admin"}
    logins = (await client.get(f"/product/subaccounts/{sub}/logins", headers=_as(h, pub))).json()
    assert [x["email"] for x in logins] == ["branch@shop.com"]

    # an email that already has an account is never taken over
    r = await client.post(f"/product/subaccounts/{sub}/logins", json={"email": "boss@x.com", "password": "whatever-123"}, headers=_as(h, pub))
    assert r.json()["detail"]["code"] == "email_in_use"
    # and the main account itself gets no sign-ins here
    assert (await client.post(f"/product/admin/workspaces/{pub}/logins", json={"email": "z@z.com", "password": "12345678"}, headers=admin)).json()["detail"]["code"] == "not_a_sub_account"

    # the new sign-in works and sees the sub-account alone
    client.cookies.clear()
    r = await client.post("/product/auth/login", json={"email": "branch@shop.com", "password": "branch-pass-1"})
    body = r.json()
    assert r.status_code == 200, body
    assert "current_workspace" in body, body
    assert body["current_workspace"]["id"] == sub and [w["id"] for w in body["workspaces"]] == [sub]
    token = r.cookies.get(config.SESSION_COOKIE_NAME)
    client.cookies.clear()
    mine = {"Authorization": f"Bearer {token}", config.ENVIRONMENT_HEADER: "live"}
    assert (await client.get("/product/me", headers={**mine, config.WORKSPACE_HEADER: sub})).json()["current_workspace"]["id"] == sub
    other = await client.get("/product/me", headers={**mine, config.WORKSPACE_HEADER: pub})
    assert other.status_code in (403, 404), other.text  # it can't open the main account

    # the platform owner resets the password, then the main account removes the sign-in
    assert (await client.put(f"/product/admin/workspaces/{sub}/logins/password", json={"email": "branch@shop.com", "password": "new-pass-456"}, headers=admin)).json() == {"ok": True}
    assert (await client.post("/product/auth/login", json={"email": "branch@shop.com", "password": "branch-pass-1"})).status_code == 401
    assert (await client.post("/product/auth/login", json={"email": "branch@shop.com", "password": "new-pass-456"})).status_code == 200
    client.cookies.clear()
    assert (await client.delete(f"/product/subaccounts/{sub}/logins", params={"email": "branch@shop.com"}, headers=_as(h, pub))).json() == {"ok": True}
    assert (await client.get(f"/product/subaccounts/{sub}/logins", headers=_as(h, pub))).json() == []


@pytest.mark.asyncio
async def test_the_main_account_gives_a_sub_account_an_agent_and_sees_its_agents(client):  # noqa: F811
    h, pub, _, _, sub, _ = await _world(client)
    made = (await client.post("/product/agents", json={"name": "Front desk"}, headers=_as(h, pub))).json()
    assert (await client.get("/product/subaccounts/agents", headers=_as(h, pub))).json() == []
    r = await client.post(f"/product/subaccounts/{sub}/agents", json={"agent_id": made["id"]}, headers=_as(h, pub))
    assert r.status_code == 201, r.text
    copy = r.json()["agent"]
    assert copy["name"] == "Front desk" and copy["id"] != made["id"]
    # the sub-account has it as its own; the main account keeps the original
    assert [a["id"] for a in (await client.get("/product/agents", headers=_as(h, sub))).json()] == [copy["id"]]
    assert made["id"] in [a["id"] for a in (await client.get("/product/agents", headers=_as(h, pub))).json()]
    seen = (await client.get("/product/subaccounts/agents", headers=_as(h, pub))).json()
    assert [(a["id"], a["sub_id"]) for a in seen] == [(copy["id"], sub)]
    # and the main account edits it in place, by naming the sub-account
    assert (await client.patch(f"/product/agents/{copy['id']}", json={"name": "Pune desk"}, headers=_as(h, sub))).json()["name"] == "Pune desk"
    # a sub-account can't do any of this to its parent
    assert (await client.post(f"/product/subaccounts/{pub}/agents", json={"agent_id": made["id"]}, headers=_as(h, sub))).status_code in (403, 404)


async def test_a_sub_account_sign_in_gets_no_reset_email_its_admin_sets_the_password(client, monkeypatch):
    from api.product import account_router as ar

    monkeypatch.setattr(ar.rate_limit, "enforce", lambda *a, **k: __import__("asyncio").sleep(0))
    h, pub, _, _, sub, _ = await _world(client)
    await client.post(f"/product/subaccounts/{sub}/logins", json={"email": "branch@shop.com", "password": "branch-pass-1"}, headers=_as(h, pub))
    client.mailer.sent.clear()
    a = await client.post("/product/auth/forgot", json={"email": "branch@shop.com"})
    assert a.status_code == 200 and not client.mailer.sent
    b = await client.post("/product/auth/forgot", json={"email": "boss@x.com"})
    assert a.json() == b.json() and [m for m in client.mailer.sent if "Reset" in m[1]]  # the main account still resets by email
