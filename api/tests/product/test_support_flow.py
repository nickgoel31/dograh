"""Runs the real Typebot file (scripts/typebot/swarvo-support-bot.json) against the real support API, the way Typebot would.

A small interpreter walks the file's groups and blocks: text bubbles, inputs, buttons, conditions, "Set variable" expressions (run with node), and HTTP requests.
Requests to the Swarvo API go through the test app; requests to the language model go to a stub, so each scenario is deterministic. If the file and the API ever
disagree (a renamed field, a changed path), these tests fail.
"""

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select

from api.db import models, product_models
from api.product import support_bot_router
from api.tests.product.support import bearer, make_client, signup

FLOW_FILE = Path(__file__).resolve().parents[3] / "scripts" / "typebot" / "swarvo-support-bot.json"
pytestmark = pytest.mark.skipif(not shutil.which("node") or not FLOW_FILE.exists(), reason="needs node and the exported Typebot file")


# ---------------------------------------------------------------- a small Typebot
class Bot:
    def __init__(self, client, flow, llm, prefilled, *, undefined_for_empty):
        self.client, self.llm, self.undef = client, llm, undefined_for_empty
        self.groups = {g["id"]: g for g in flow["groups"]}
        self.edges = {e["id"]: e for e in flow["edges"]}
        self.start_edge = flow["events"][0]["outgoingEdgeId"]
        self.vars = {v["name"]: v.get("value") for v in flow["variables"]}
        self.names = {v["id"]: v["name"] for v in flow["variables"]}
        self.vars.update(prefilled)
        self.said, self.menus, self.requests, self.visited = [], [], [], []
        self.waiting = None

    # --- variables in text, in JavaScript, and in JSON bodies
    def text_of(self, s):
        return re.sub(r"\{\{(\w+)\}\}", lambda m: str(self.vars.get(m.group(1)) or ""), s)

    def js_of(self, s):
        def one(m):
            v = self.vars.get(m.group(1))
            return "undefined" if (v in (None, "") and self.undef) else json.dumps("" if v is None else str(v))
        return re.sub(r"\{\{(\w+)\}\}", one, s)

    def json_of(self, s):
        return re.sub(r"\{\{(\w+)\}\}", lambda m: json.dumps(str(self.vars.get(m.group(1)) or ""), ensure_ascii=False)[1:-1], s)

    def evaluate(self, expr):
        code = f"console.log(JSON.stringify(String({self.js_of(expr)})))"
        out = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8")
        assert out.returncode == 0, f"the expression does not run in JavaScript:\n{expr}\n{out.stderr[:300]}"
        return json.loads(out.stdout)

    # --- conditions, the way Typebot compares
    def holds(self, cm):
        val, want, op = self.vars.get(self.names[cm["variableId"]]), cm.get("value", ""), cm["comparisonOperator"]
        s = "" if val is None else str(val)
        if op == "Is empty": return s == ""
        if op == "Is set": return s != ""
        if op == "Equal to": return s == want
        if op == "Not equal": return s != want
        if op == "Contains": return want in s  # case-sensitive, the strictest reading
        if op == "Greater than":
            try: return float(s) > float(want)
            except ValueError: return False
        raise AssertionError(f"operator not simulated: {op}")

    # --- running
    async def run(self, inputs):
        self.inputs, self.waiting = list(inputs), None
        edge = self.start_edge
        group, block = self.edges[edge]["to"]["groupId"], self.edges[edge]["to"].get("blockId")
        steps = 0
        while True:
            steps += 1
            assert steps < 3000, "the flow loops without waiting for the customer"
            g = self.groups[group]
            self.visited.append(group) if not self.visited or self.visited[-1] != group else None
            idx = 0 if block is None else next(i for i, b in enumerate(g["blocks"]) if b["id"] == block)
            block = None
            if idx >= len(g["blocks"]):
                return self
            b = g["blocks"][idx]
            jump = await self.execute(b)
            if jump == "wait":
                return self
            edge = jump or b.get("outgoingEdgeId")
            if edge:
                group, block = self.edges[edge]["to"]["groupId"], self.edges[edge]["to"].get("blockId")
                continue
            # no edge: carry on with the next block of the same group, or the conversation ends
            if idx + 1 >= len(g["blocks"]):
                return self
            block = g["blocks"][idx + 1]["id"]

    async def execute(self, b):
        t, o = b["type"], b.get("options") or {}
        if t == "text":
            self.said.append(" ".join(self.text_of(k.get("text") or k.get("children", [{}])[0].get("text", "")) for k in b["content"]["richText"][0]["children"]))
        elif t in ("text input", "email input"):
            if not self.inputs:
                self.waiting = t
                return "wait"
            self.vars[self.names[o["variableId"]]] = self.inputs.pop(0)
        elif t == "choice input":
            self.menus.append([i["content"] for i in b["items"]])
            if not self.inputs:
                self.waiting = t
                return "wait"
            pick = self.inputs.pop(0)
            item = next((i for i in b["items"] if i["content"] == pick), None)
            assert item is not None, f"there is no button “{pick}”; the buttons are {[i['content'] for i in b['items']]}"
            self.vars[self.names[o["variableId"]]] = pick
            return item.get("outgoingEdgeId")
        elif t == "Set variable":
            name = self.names[o["variableId"]]
            self.vars[name] = None if o["type"] == "Empty" else self.evaluate(o["expressionToEvaluate"])
        elif t == "Condition":
            for it in b["items"]:
                comps = it["content"]["comparisons"]
                hit = any(self.holds(c) for c in comps) if it["content"].get("logicalOperator") == "OR" or len(comps) == 1 else all(self.holds(c) for c in comps)
                if hit:
                    return it.get("outgoingEdgeId")
        elif t == "Webhook":
            await self.request(o)
        else:
            raise AssertionError(f"block type not simulated: {t}")
        return None

    async def request(self, o):
        w = o["webhook"]
        url, body = self.text_of(w["url"]), self.json_of(w["body"])
        headers = {h["key"]: self.text_of(h["value"]) for h in w["headers"]}
        json.loads(body)  # what we send must be JSON
        if "ollama" in url:
            status, data = self.llm(json.loads(body))
        else:
            r = await self.client.post(re.sub(r"^https?://[^/]+/api/v1", "", url), content=body.encode(), headers=headers)
            status, data = r.status_code, (r.json() if r.status_code == 200 else {})
        self.requests.append((url.rsplit("/", 1)[-1], status))
        if status != 200:
            return  # Typebot logs the error and carries on, leaving the variables as they were
        for m in o["responseVariableMapping"]:
            value = self.read_path(m["bodyPath"], status, data)
            assert value is not None, f"Typebot would save nothing for “{m['bodyPath']}” from {url}: it runs the path as JavaScript with the body as `data`, and the body is {data}"
            self.vars[self.names[m["variableId"]]] = str(value)

    def read_path(self, expr, status, data):
        """Typebot runs a response path as JavaScript: new Function('statusCode', 'data', 'return (' + path + ')'). So it must be written like data.message.content."""
        code = "try { const f = new Function('statusCode', 'data', 'return (' + process.argv[1] + ')'); const v = f(Number(process.argv[2]), JSON.parse(process.argv[3])); console.log(JSON.stringify(v === undefined ? null : v)) } catch (e) { console.log('null') }"
        out = subprocess.run(["node", "-e", code, expr, str(status), json.dumps(data)], capture_output=True, text=True, encoding="utf-8")
        return json.loads(out.stdout or "null")

    @property
    def text(self):
        return "\n".join(self.said)


# ---------------------------------------------------------------- fixtures
class StubModel:
    """A stand-in for Ollama: it answers from the prompt, so we can see what reached the model."""

    def __init__(self):
        self.prompts, self.down = [], False

    def __call__(self, body):
        if self.down:
            return 500, {}
        prompt = body["messages"][1]["content"]
        self.prompts.append(prompt)
        question = prompt.rsplit("Customer: ", 1)[-1].lower()
        if "refund" in question:
            return 200, {"message": {"role": "assistant", "content": "[[HANDOFF]]"}}
        balance = re.search(r"Wallet: (₹[\d,.]+)", prompt)
        return 200, {"message": {"role": "assistant", "content": f"You have {balance.group(1) if balance else 'an unknown balance'}. Open Menus, then Go live." if "balance" in question or "money" in question
                                 else "Open Menus, press Go live, then attach it in Phone Numbers."}}


@pytest_asyncio.fixture
async def client(monkeypatch):
    async with make_client(monkeypatch) as c:
        app = c._transport.app  # type: ignore[attr-defined]
        app.include_router(support_bot_router.router)
        app.include_router(support_bot_router.bot)
        c.mp = monkeypatch
        yield c


@pytest.fixture(params=["empty-is-undefined", "empty-is-a-string"])
def undefined_for_empty(request):
    return request.param == "empty-is-undefined"  # how Typebot might hand an unset variable to JavaScript: both must work


async def start(client, undefined_for_empty, email="ann@x.com", token=None):
    _, tok = await signup(client, email)
    t = (await client.post("/product/support/token", headers=bearer(tok))).json()
    model = StubModel()
    flow = json.loads(FLOW_FILE.read_text(encoding="utf-8"))
    bot = Bot(client, flow, model, {"support_token": token if token is not None else t["token"], "user_name": t["name"], "user_email": t["email"], "workspace_name": t["workspace"]},
              undefined_for_empty=undefined_for_empty)
    return bot, model


async def seed_trouble(client):
    """Low balance, a rejected identity check, a top-up that never completed, a pending number and no calls."""
    async with client.session_factory() as s:
        ws = (await s.execute(select(product_models.ProductWorkspaceModel))).scalar_one()
        s.add(product_models.ProductPaymentModel(workspace_id=ws.id, provider="razorpay", order_id="order_dead", amount=300.0, currency="INR", status="created", created_at=datetime.now(UTC) - timedelta(hours=3)))
        cfg = models.TelephonyConfigurationModel(organization_id=ws.live_org_id, name="c", provider="plivo", credentials={})
        s.add(cfg)
        await s.flush()
        s.add(models.TelephonyPhoneNumberModel(organization_id=ws.live_org_id, telephony_configuration_id=cfg.id, address="+912269985461", address_normalized="+912269985461",
                                               address_type="pstn", is_active=False, extra_metadata={}))
        s.add(product_models.ProductKycModel(workspace_id=ws.id, status="rejected", note="PAN photo is blurry"))
        await s.commit()
    client.wallet.balance = 4.0


async def tickets_in_db(client):
    async with client.session_factory() as s:
        return (await s.execute(select(product_models.ProductSupportMessageModel))).scalars().all()


# ---------------------------------------------------------------- the file itself
def test_the_file_only_talks_to_endpoints_the_api_has():
    flow = json.loads(FLOW_FILE.read_text(encoding="utf-8"))
    paths = {w["options"]["webhook"]["url"].rsplit("/", 1)[-1] for g in flow["groups"] for w in g["blocks"] if w["type"] == "Webhook" and "support-bot" in w["options"]["webhook"]["url"]}
    have = {r.path.rsplit("/", 1)[-1] for r in support_bot_router.bot.routes}
    assert paths and paths <= have, f"the file calls {paths - have}, which the API does not have"
    assert all(h["value"] == "Bearer {{support_token}}" for g in flow["groups"] for w in g["blocks"] if w["type"] == "Webhook" and "support-bot" in w["options"]["webhook"]["url"]
               for h in w["options"]["webhook"]["headers"] if h["key"] == "Authorization")


# ---------------------------------------------------------------- conversations
@pytest.mark.asyncio
async def test_a_customer_with_a_healthy_account_asks_about_billing_then_an_ivr_question_then_a_person(client, undefined_for_empty):
    client.wallet.balance, client.wallet.minutes = 412.5, 137
    bot, model = await start(client, undefined_for_empty)
    await bot.run(["💳 Billing & wallet", "❓ Ask a billing question", "what is my balance and how do I add money", "how do I put my IVR menu live", "email support",
                   "My IVR menu does not answer", "👋 That's all"])
    assert not any("person" in label.lower() for menu in bot.menus for label in menu)  # a person is not offered up front: the assistant tries to solve it

    assert bot.text.startswith("Hi Ann 👋")
    assert "heads-up" not in bot.text.lower()  # nothing is wrong, so no warning
    assert "Wallet balance: ₹412.50" in bot.text  # real numbers from the account
    # the question reached the model with the account, the help articles and the question
    first = model.prompts[0]
    assert "ACCOUNT" in first and "₹412.50" in first and "HELP ARTICLES" in first and "Customer: what is my balance and how do I add money" in first
    assert any("You have ₹412.50" in s for s in bot.said)  # the model's answer is shown
    # the second question carries the first one with it (memory) and finds the IVR article
    second = model.prompts[1]
    assert "CONVERSATION SO FAR" in second and "Customer: what is my balance" in second and "Support: You have ₹412.50" in second
    assert "Go live" in second
    # the hand-off filed a real request, with the account and the chat attached
    (t,) = await tickets_in_db(client)
    assert t.source == "bot" and t.status == "open" and "IVR menu does not answer" in t.subject and "ann@x.com" in t.body and "Customer: how do I put my IVR menu live" in t.body
    assert "reference is SUP-" in bot.text and "Thanks, Ann!" in bot.text
    assert ("kb", 200) in bot.requests and ("ticket", 200) in bot.requests
    assert bot.waiting is None  # the conversation ended


@pytest.mark.asyncio
async def test_an_account_with_problems_is_greeted_with_them_and_a_payment_problem_is_filed_for_the_team(client, undefined_for_empty):
    bot, _ = await start(client, undefined_for_empty)
    await seed_trouble(client)
    await bot.run(["💳 Billing & wallet", "🧾 Yes, file it"])

    assert "wallet balance is low" in bot.text and "identity check was rejected" in bot.text and "a recent top-up did not complete" in bot.text
    assert "order_dead" in bot.text and "expired" in bot.text  # the stuck top-up, shown
    assert "Your balance is low" in bot.text  # low-balance advice, then the payment check still ran
    assert "I can see a recent top-up that didn't complete" in bot.text
    (t,) = await tickets_in_db(client)
    assert t.topic == "Billing" and "top-up did not complete" in t.subject and "Identity check (KYC): rejected" in t.body
    assert bot.waiting == "choice input"  # the next step is the Main menu / That's all choice
    assert "reference is SUP-" in bot.text


@pytest.mark.asyncio
async def test_numbers_and_kyc_show_the_real_status_and_the_reviewers_note(client, undefined_for_empty):
    bot, _ = await start(client, undefined_for_empty)
    await seed_trouble(client)
    await bot.run(["📞 Phone numbers & KYC", "🎫 Report a problem to the team", "↩️ Main menu"])
    assert "+912269985461: pending" in bot.text and "PAN photo is blurry" in bot.text and "Send the documents again" in bot.text
    (t,) = await tickets_in_db(client)
    assert t.topic == "Phone numbers" and "identity check" in t.subject.lower()


@pytest.mark.asyncio
async def test_calls_with_no_history_and_the_ai_topics(client, undefined_for_empty):
    client.wallet.balance = 100.0
    bot, model = await start(client, undefined_for_empty)
    await bot.run(["🤖 A call or agent problem", "🔍 Find out what went wrong", "the agent did not answer", "menu", "🔀 IVR phone menus", "keys do nothing on my menu", "menu", "💬 WhatsApp follow-ups", "send a test"])
    assert "No calls yet." in bot.text
    assert "TOPIC: Call problems" in model.prompts[0] and "RECENT CALLS:\nNo calls yet." in model.prompts[0]
    ivr = next(p for p in model.prompts if "TOPIC: IVR phone menus" in p)
    assert "RECENT CALLS" not in ivr  # stale details from another topic are cleared
    assert "TOPIC: WhatsApp follow-ups" in model.prompts[-1] and bot.waiting == "text input"


@pytest.mark.asyncio
async def test_email_to_the_team_is_rare_and_always_the_customers_choice(client, undefined_for_empty):
    # asking for it in words goes straight to the email form
    bot, _ = await start(client, undefined_for_empty)
    await bot.run(["💡 Something else", "can I talk to a Human please", "need help with a charge"])
    assert "I'll email our team your details" in bot.text and "reference is SUP-" in bot.text and "reply by email to ann@x.com" in bot.text

    # the model says it needs the team (a refund): the customer is asked first, and the marker is never shown
    bot, model = await start(client, undefined_for_empty, email="b@x.com")
    await bot.run(["💳 Billing & wallet", "❓ Ask a billing question", "I want a refund", "✉️ Yes, email our team", "charged twice"])
    assert not any("[[HANDOFF]]" in s for s in bot.said) and "something I can't do from here" in bot.text and "reference is SUP-" in bot.text
    # ...and if they say no, the chat simply carries on and nothing is sent
    bot, model = await start(client, undefined_for_empty, email="c@x.com")
    await bot.run(["💳 Billing & wallet", "❓ Ask a billing question", "I want a refund", "↩️ No, keep chatting", "how do I go live"])
    assert "something I can't do from here" in bot.text and len(model.prompts) == 2 and bot.waiting == "text input"
    assert len(await tickets_in_db(client)) == 2  # only the two earlier ones

    # the model is down: one retry, and only the second failure in a row offers email (never automatic)
    bot, model = await start(client, undefined_for_empty, email="d@x.com")
    model.down = True
    await bot.run(["💡 Something else", "hello"])
    assert "hit a snag" in bot.text and "still having trouble" not in bot.text and bot.waiting == "text input"
    bot, model = await start(client, undefined_for_empty, email="e@x.com")
    model.down = True
    await bot.run(["💡 Something else", "hello", "hello again"])
    assert "still having trouble" in bot.text and bot.waiting == "choice input" and len(await tickets_in_db(client)) == 2
    bot, model = await start(client, undefined_for_empty, email="f@x.com")
    model.down = True
    await bot.run(["💡 Something else", "hello", "hello again", "✉️ Yes, email our team", "slow answers"])
    assert "reference is SUP-" in bot.text and len(await tickets_in_db(client)) == 3

    # a long conversation is never cut off or sent away; it gets one gentle reminder that email exists
    bot, model = await start(client, undefined_for_empty, email="g@x.com")
    await bot.run(["💡 Something else"] + ["how do I go live"] * 6)
    assert len(model.prompts) == 6 and bot.text.count("Still not sorted?") == 1 and bot.waiting == "text input"
    assert len(await tickets_in_db(client)) == 3  # no automatic escalation


@pytest.mark.asyncio
async def test_thanks_ends_happily_and_a_bad_rating_goes_to_a_person(client, undefined_for_empty):
    bot, _ = await start(client, undefined_for_empty)
    await bot.run(["🔀 IVR phone menus", "how do I go live", "thanks", "😀 Great"])
    assert "How was this chat?" in bot.text and "Thanks, Ann!" in bot.text and not await tickets_in_db(client)

    bot, _ = await start(client, undefined_for_empty, email="b@x.com")
    await bot.run(["🔀 IVR phone menus", "how do I go live", "thanks", "🙁 Not good", "✉️ Yes, email our team", "it did not help"])
    assert "Would you like me to email our team" in bot.text and "reference is SUP-" in bot.text and len(await tickets_in_db(client)) == 1
    bot, _ = await start(client, undefined_for_empty, email="c@x.com")
    await bot.run(["🔀 IVR phone menus", "how do I go live", "thanks", "🙁 Not good", "No thanks"])
    assert "Thanks, Ann!" in bot.text and len(await tickets_in_db(client)) == 1  # declining sends nothing


@pytest.mark.asyncio
async def test_without_a_valid_token_the_chat_still_works_but_says_it_cannot_see_the_account(client, undefined_for_empty):
    bot, model = await start(client, undefined_for_empty, token="not-a-real-token")
    await bot.run(["💡 Something else", "how do I add money"])
    assert "I can't see your account right now" in bot.text and "Hi Ann" in bot.text  # still knows the name the app gave it
    assert ("context", 401) in bot.requests
    assert bot.menus and "ACCOUNT" in model.prompts[0]
    # it cannot file a request without being signed in, and says so instead of pretending
    bot2, _ = await start(client, undefined_for_empty, email="b@x.com", token="not-a-real-token")
    await bot2.run(["💡 Something else", "email support", "help"])
    assert "couldn't send that" in bot2.text and not await tickets_in_db(client)


@pytest.mark.asyncio
async def test_my_requests_lists_the_status_and_what_the_team_said(client, undefined_for_empty):
    bot, _ = await start(client, undefined_for_empty)
    await bot.run(["💡 Something else", "email support", "My payment is missing", "↩️ Main menu", "🎫 My support requests"])
    assert "SUP-" in bot.text and "open" in bot.text and "My payment is missing" in bot.text
    async with client.session_factory() as s:
        t = (await s.execute(select(product_models.ProductSupportMessageModel))).scalars().first()
        t.status, t.reply = "closed", "We credited your wallet."
        await s.commit()
    bot2 = Bot(client, json.loads(FLOW_FILE.read_text(encoding="utf-8")), StubModel(), {k: bot.vars[k] for k in ("support_token", "user_name", "user_email", "workspace_name")},
               undefined_for_empty=undefined_for_empty)  # a new chat for the same person
    await bot2.run(["🎫 My support requests"])
    assert "closed" in bot2.text and "We credited your wallet." in bot2.text
