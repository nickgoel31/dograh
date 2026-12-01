"""The support chat assistant's API: who a token names, what the assistant can see, and the support requests it files."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
import pytest_asyncio
from sqlalchemy import select

from api.constants import OSS_JWT_SECRET
from api.db import models, product_models
from api.db.models import UserModel
from api.product import support_bot as sb
from api.product import support_bot_router
from api.tests.product.support import bearer, make_client, signup


@pytest_asyncio.fixture
async def client(monkeypatch):
    async with make_client(monkeypatch) as c:
        app = c._transport.app  # type: ignore[attr-defined]
        app.include_router(support_bot_router.router)
        app.include_router(support_bot_router.bot)
        c.mp = monkeypatch
        yield c


async def _bot(client, email="ann@x.com"):
    """Sign in, get a chat token the way the web app does, return (user headers, bot headers)."""
    _, tok = await signup(client, email)
    h = bearer(tok)
    t = (await client.post("/product/support/token", headers=h)).json()
    return h, bearer(t["token"]), t


async def _admin(client):
    h = bearer((await signup(client, "boss@twjlabs.com"))[1])
    client.mp.setenv("PRODUCT_ADMIN_EMAILS", "boss@twjlabs.com")
    async with client.session_factory() as s:
        u = (await s.execute(select(UserModel).where(UserModel.email == "boss@twjlabs.com"))).scalar_one()
        u.is_superuser = True
        await s.commit()
    return h


@pytest.mark.asyncio
async def test_a_token_names_one_person_and_cannot_be_forged_or_borrowed(client):
    assert (await client.post("/product/support/token")).status_code == 401  # signing in comes first
    h, bot, t = await _bot(client)
    assert t["email"] == "ann@x.com" and t["name"] == "Ann" and t["expires_in"] == sb.TOKEN_SECONDS
    assert (await client.post("/support-bot/context", headers=bot)).status_code == 200

    # no token, a made-up token, a session token and an expired token are all refused
    assert (await client.post("/support-bot/context")).status_code == 401
    assert (await client.post("/support-bot/context", headers=bearer("nonsense"))).status_code == 401
    assert (await client.post("/support-bot/context", headers=h)).status_code == 401  # a login session is not a chat token
    ids = sb.read_token(t["token"])
    stale = jwt.encode({"sub": str(ids[0]), "ws": ids[1], "aud": "support-bot", "exp": datetime.now(UTC) - timedelta(minutes=1)}, OSS_JWT_SECRET + ":support-bot", algorithm="HS256")
    assert (await client.post("/support-bot/context", headers=bearer(stale))).status_code == 401
    wrong_key = jwt.encode({"sub": str(ids[0]), "ws": ids[1], "aud": "support-bot"}, "another-secret", algorithm="HS256")
    assert (await client.post("/support-bot/context", headers=bearer(wrong_key))).status_code == 401
    # a token for a workspace the person does not belong to names nobody
    other = sb.make_token(ids[0], ids[1] + 999)
    assert (await client.post("/support-bot/context", headers=bearer(other))).status_code == 401


@pytest.mark.asyncio
async def test_the_assistant_sees_the_account_and_greets_with_what_needs_attention(client):
    _, bot, _ = await _bot(client)
    client.wallet.balance, client.wallet.minutes = 412.5, 137
    ok = (await client.post("/support-bot/context", headers=bot)).json()
    assert ok["first_name"] == "Ann" and ok["low_balance"] == "no" and ok["has_alerts"] == "no" and ok["kyc_status"] == "none"
    assert "₹412.50" in ok["summary"] and "137 minutes" in ok["summary"] and "ann@x.com" in ok["summary"]

    client.wallet.balance = 4.0  # below the low-balance line
    low = (await client.post("/support-bot/context", headers=bot)).json()
    assert low["low_balance"] == "yes" and "wallet balance is low" in low["alerts"] and low["has_alerts"] == "yes"


@pytest.mark.asyncio
async def test_billing_numbers_calls_and_kyc_in_plain_words(client):
    _, bot, _ = await _bot(client)
    async with client.session_factory() as s:
        ws = (await s.execute(select(product_models.ProductWorkspaceModel))).scalar_one()
        now = datetime.now(UTC)
        s.add_all([
            product_models.ProductPaymentModel(workspace_id=ws.id, provider="razorpay", order_id="order_paid", amount=500.0, currency="INR", status="paid", created_at=now - timedelta(days=2)),
            product_models.ProductPaymentModel(workspace_id=ws.id, provider="razorpay", order_id="order_dead", amount=300.0, currency="INR", status="created", created_at=now - timedelta(hours=3)),
            product_models.ProductPaymentModel(workspace_id=ws.id, provider="razorpay", order_id="order_wait", amount=100.0, currency="INR", status="created", created_at=now - timedelta(minutes=5)),
        ])
        cfg = models.TelephonyConfigurationModel(organization_id=ws.live_org_id, name="c", provider="plivo", credentials={})
        s.add(cfg)
        await s.flush()
        s.add(models.TelephonyPhoneNumberModel(organization_id=ws.live_org_id, telephony_configuration_id=cfg.id, address="+912269985461", address_normalized="+912269985461",
                                               address_type="pstn", is_active=False, extra_metadata={}))
        s.add(product_models.ProductKycModel(workspace_id=ws.id, status="rejected", note="PAN photo is blurry"))
        await s.commit()
    client.wallet.balance = 80.0

    b = (await client.post("/support-bot/billing", headers=bot)).json()
    assert "₹80.00" in b["text"] and "order_paid" in b["text"] and "expired" in b["text"] and "pending" in b["text"]
    assert b["payment_trouble"] == "1"  # only the one nobody finished; the five-minute-old order is still pending

    n = (await client.post("/support-bot/numbers", headers=bot)).json()
    assert n["count"] == "1" and n["kyc_status"] == "rejected" and n["kyc_note"] == "PAN photo is blurry"
    assert "+912269985461: pending" in n["text"] and "blurry" in n["text"]

    c = (await client.post("/support-bot/calls", headers=bot)).json()
    assert c["text"] == "No calls yet." and c["failed_count"] == "0" and c["last_outcome"] == "none"

    ctx = (await client.post("/support-bot/context", headers=bot)).json()
    assert ctx["kyc_status"] == "rejected" and "identity check was rejected" in ctx["alerts"] and "a recent top-up did not complete" in ctx["alerts"]


@pytest.mark.asyncio
async def test_workspaces_only_see_their_own_data(client):
    _, bot_a, _ = await _bot(client, "a@x.com")
    _, bot_b, _ = await _bot(client, "b@x.com")
    async with client.session_factory() as s:
        wa = (await s.execute(select(product_models.ProductWorkspaceModel).order_by(product_models.ProductWorkspaceModel.id))).scalars().first()
        s.add(product_models.ProductPaymentModel(workspace_id=wa.id, provider="razorpay", order_id="order_secret_a", amount=999.0, currency="INR", status="paid", created_at=datetime.now(UTC)))
        await s.commit()
    assert "order_secret_a" in (await client.post("/support-bot/billing", headers=bot_a)).json()["text"]
    assert "order_secret_a" not in (await client.post("/support-bot/billing", headers=bot_b)).json()["text"]


def test_help_answers_come_from_the_articles_and_the_newer_facts():
    assert "Go live" in sb.knowledge("how do I put my IVR menu live")
    assert "per 30 seconds" in sb.knowledge("IVR price per minute")
    assert "sub-account" in sb.knowledge("can sub accounts share a wallet").lower()
    assert "Phone numbers" not in sb.knowledge("zzzz qqqq") and sb.knowledge("zzzz qqqq") == ""  # nothing close: say so, do not guess
    assert len(sb.knowledge("billing wallet top up invoice number", limit=3)) < 3 * 560


@pytest.mark.asyncio
async def test_a_support_request_carries_the_account_and_the_team_can_answer_it(client):
    client.mp.setenv("PRODUCT_SUPPORT_EMAIL", "help@swarvoai.com")
    h, bot, _ = await _bot(client, "ann@x.com")
    client.wallet.balance = 80.0

    kb = (await client.post("/support-bot/kb", json={"question": "my IVR keys do nothing"}, headers=bot)).json()["kb"]
    assert "IVR" in kb

    made = (await client.post("/support-bot/ticket", headers=bot, json={"topic": "Billing", "summary": "Paid Rs 500 but wallet did not change", "transcript": "Customer: hi\nSupport: hello"})).json()
    assert made["ticket_id"].startswith("SUP-") and made["status"] == "open"
    assert made["emailed"] == "yes"
    team = [m for m in client.mailer.sent if m[0] == "help@swarvoai.com"][-1]  # the team is told, with the account and the chat, and who to reply to
    assert made["ticket_id"] in team[1] and "Reply to this customer at ann@x.com" in team[2] and "₹80.00" in team[2] and "Customer: hi" in team[2]
    confirm = [m for m in client.mailer.sent if m[0] == "ann@x.com"][-1]  # the customer is told it arrived
    assert made["ticket_id"] in confirm[1] and "will reply to this email address" in confirm[2] and "wallet did not change" in confirm[2]

    mine = (await client.post("/support-bot/tickets", headers=bot)).json()
    assert mine["open_count"] == "1" and made["ticket_id"] in mine["text"] and "wallet did not change" in mine["text"]
    assert (await client.post("/support-bot/context", headers=bot)).json()["open_tickets"] == "1"

    # only the platform owner can see and answer requests
    assert (await client.get("/product/admin/support", headers=h)).status_code == 403
    admin = await _admin(client)
    listed = (await client.get("/product/admin/support", headers=admin)).json()
    assert len(listed) == 1 and listed[0]["ref"] == made["ticket_id"] and listed[0]["source"] == "bot" and listed[0]["topic"] == "Billing" and "Account" in listed[0]["body"]
    tid = listed[0]["id"]
    done = await client.patch(f"/product/admin/support/{tid}", json={"status": "closed", "reply": "Fixed: your payment was credited."}, headers=admin)
    assert done.status_code == 200 and done.json()["ref"] == made["ticket_id"]
    assert client.mailer.sent[-1][0] == "ann@x.com" and "payment was credited" in client.mailer.sent[-1][2]
    assert (await client.get("/product/admin/support", headers=admin)).json() == []  # closed ones leave the default list
    assert len((await client.get("/product/admin/support?status=all", headers=admin)).json()) == 1

    # the assistant can now tell the customer what the team said, and it is no longer open
    after = (await client.post("/support-bot/tickets", headers=bot)).json()
    assert after["open_count"] == "0" and "closed" in after["text"] and "payment was credited" in after["text"]
    assert (await client.post("/support-bot/context", headers=bot)).json()["open_tickets"] == "0"
    assert (await client.patch("/product/admin/support/99999", json={"status": "closed"}, headers=admin)).status_code == 404


@pytest.mark.asyncio
async def test_with_no_support_address_set_requests_go_to_the_owner_and_are_kept_even_if_email_is_off(client):
    client.mp.delenv("PRODUCT_SUPPORT_EMAIL", raising=False)
    client.mp.setenv("PRODUCT_ADMIN_EMAILS", "owner@twjlabs.com")
    _, bot, _ = await _bot(client)
    made = (await client.post("/support-bot/ticket", headers=bot, json={"topic": "General", "summary": "Keys do nothing", "transcript": ""})).json()
    assert made["emailed"] == "yes" and any(m[0] == "owner@twjlabs.com" and made["ticket_id"] in m[1] for m in client.mailer.sent)

    client.mailer.enabled = False  # email is not set up: nothing is lost, it waits in Admin -> Support requests
    again = (await client.post("/support-bot/ticket", headers=bot, json={"topic": "General", "summary": "Second one", "transcript": ""})).json()
    assert again["emailed"] == "no" and again["status"] == "open"
    assert (await client.post("/support-bot/tickets", headers=bot)).json()["open_count"] == "2"
