"""Agent script, the in-app assistant, identity verification (KYC) before buying numbers, and number prices."""

import pytest
import base64

import pytest_asyncio

from api.product import llm_gateway, number_providers, numbers_router
from api.tests.product.support import bearer, make_client, signup
from api.tests.product.test_platform import make_agent, workspace

PDF = base64.b64encode(b"%PDF-1.4 test").decode()


@pytest_asyncio.fixture
async def client(monkeypatch):
    async with make_client(monkeypatch) as c:
        yield c


async def test_script_is_saved_returned_and_goes_into_the_prompt(client):
    _, tok = await signup(client, "a@x.com")
    h = bearer(tok)
    made = (await client.post("/product/agents", json={"name": "Bot", "template": "receptionist", "script": "1. Greet.\n2. Ask the name."}, headers=h)).json()
    assert made["script"].startswith("1. Greet")
    ws = await workspace(client)
    from sqlalchemy import select

    from api.db import product_models

    async with client.session_factory() as s:
        wf = (await s.execute(select(product_models.ProductAgentModel.test_workflow_id))).scalar_one()
    graph = await client.fake.working_definition(ws.test_org_id, wf)
    assert "Ask the name." in next(n for n in graph["nodes"] if n["type"] == "startCall")["data"]["prompt"]
    r = await client.patch(f"/product/agents/{made['id']}", json={"script": "Always offer a callback."}, headers=h)
    assert r.status_code == 200 and r.json()["script"] == "Always offer a callback."
    graph = await client.fake.working_definition(ws.test_org_id, wf)
    assert "Always offer a callback." in next(n for n in graph["nodes"] if n["type"] == "startCall")["data"]["prompt"]


async def test_assistant_answers_and_falls_back_to_the_help_articles(client):
    _, tok = await signup(client, "a@x.com")
    h = bearer(tok)
    body = {"messages": [{"role": "user", "content": "How do I buy a phone number?"}], "page": "/numbers"}
    ok = await client.post("/product/assistant/chat", json=body, headers=h)
    assert ok.status_code == 200 and ok.json()["reply"]
    assert "Phone Numbers" in client.llm.calls[-1] or client.llm.calls  # the model was asked

    class Down:
        async def complete(self, *a, **k):
            raise RuntimeError("no model")

    client._transport.app.dependency_overrides[llm_gateway.get_llm] = lambda: Down()
    fb = (await client.post("/product/assistant/chat", json=body, headers=h)).json()["reply"]
    assert "phone number" in fb.lower() and "/help" in fb
    assert (await client.post("/product/assistant/chat", json={"messages": [], "page": "/"}, headers=h)).status_code == 422
    client.cookies.clear()
    assert (await client.post("/product/assistant/chat", json=body)).status_code == 401


async def test_indian_numbers_need_approved_kyc_and_show_prices(client, monkeypatch):
    monkeypatch.setenv("PRODUCT_OPS_SECRET", "ops-secret")
    monkeypatch.setenv("PRODUCT_NUMBER_MONTHLY_LOCAL", "299")
    monkeypatch.setattr(numbers_router.providers, "provider_for", lambda env: number_providers.SandboxNumbers())
    _, tok = await signup(client, "a@x.com")
    live = {**bearer(tok), "X-Environment": "live"}
    assert (await client.get("/product/kyc", headers=live)).json()["status"] == "none"
    offers = (await client.get("/product/numbers/available?country=IN", headers=live)).json()
    assert offers[0]["kyc_required"] is True and offers[0]["monthly"] == 299 and offers[0]["per_minute"] > 0 and offers[0]["currency"] == "INR"
    blocked = await client.post("/product/numbers", json={"number": offers[0]["number"]}, headers=live)
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "kyc_required"

    form = {"business_name": "Smile Dental", "business_type": "company", "contact_name": "Asha Rao", "contact_email": "asha@smile.in", "contact_phone": "+919999999999",
            "address": "12 MG Road", "city": "Pune", "state": "Maharashtra", "postal_code": "411001", "pan": "abcde1234f", "gstin": None}
    docs = [{"kind": "pan", "name": "pan.pdf", "mime": "application/pdf", "data_b64": PDF}, {"kind": "address_proof", "name": "bill.pdf", "mime": "application/pdf", "data_b64": PDF}]
    assert (await client.put("/product/kyc", json={**form, "pan": "123", "documents": docs}, headers=live)).status_code in (400, 422)
    assert (await client.put("/product/kyc", json={**form, "documents": docs[:1]}, headers=live)).json()["detail"]["code"] == "documents_missing"
    sent = await client.put("/product/kyc", json={**form, "documents": docs}, headers=live)
    assert sent.status_code == 200 and sent.json()["status"] == "submitted" and sent.json()["data"]["pan"] == "AB******4F" and len(sent.json()["documents"]) == 2
    assert (await client.post("/product/numbers", json={"number": offers[0]["number"]}, headers=live)).status_code == 403  # still under review

    ws = (await workspace(client)).id
    assert (await client.get("/product/ops/kyc")).status_code == 401
    pending = (await client.get("/product/ops/kyc", headers={"X-Ops-Secret": "ops-secret"})).json()
    assert pending[0]["workspace_id"] == ws and pending[0]["pan"] == "ABCDE1234F"
    doc = await client.get(f"/product/ops/kyc/{ws}/documents/0", headers={"X-Ops-Secret": "ops-secret"})
    assert doc.status_code == 200 and doc.content.startswith(b"%PDF")
    no = await client.post(f"/product/ops/kyc/{ws}", json={"status": "rejected"}, headers={"X-Ops-Secret": "ops-secret"})
    assert no.status_code == 400  # a reason is needed
    assert (await client.post(f"/product/ops/kyc/{ws}", json={"status": "approved"}, headers={"X-Ops-Secret": "ops-secret"})).status_code == 200
    assert (await client.get("/product/kyc", headers=live)).json()["status"] == "approved"
    assert (await client.post("/product/numbers", json={"number": offers[0]["number"]}, headers=live)).status_code == 201
    assert (await client.put("/product/kyc", json={**form, "documents": docs}, headers=live)).status_code == 409  # approved details are locked


async def test_home_assistant_plans_tool_calls_and_ignores_unknown_ones(client):
    _, tok = await signup(client, "a@x.com")
    h = bearer(tok)

    async def said(text):
        async def complete(*a, **k):
            return text

        client.llm.complete = complete
        return (await client.post("/product/assistant/plan", json={"messages": [{"role": "user", "content": "hi"}], "page": "/"}, headers=h)).json()

    out = await said('```json\n{"reply": "Let me look.", "calls": [{"tool": "list_agents", "args": {}}, {"tool": "delete_everything", "args": {}}, {"tool": "create_agent", "args": {"name": "Bot"}}]}\n```')
    assert out["reply"] == "Let me look." and [(c["tool"], c["kind"]) for c in out["calls"]] == [("list_agents", "read"), ("create_agent", "auto")]
    plain = await said("Just text, no JSON.")
    assert plain["reply"] == "Just text, no JSON." and plain["calls"] == []


async def test_an_agent_can_be_deleted_only_from_its_own_workspace(client):
    _, tok = await signup(client, "a@x.com")
    h = bearer(tok)
    made = (await client.post("/product/agents", json={"name": "Bot", "template": "receptionist"}, headers=h)).json()
    other = bearer((await signup(client, "b@x.com"))[1])
    assert (await client.delete(f"/product/agents/{made['id']}", headers=other)).status_code == 404
    assert (await client.delete(f"/product/agents/{made['id']}", headers=h)).status_code == 204
    assert (await client.get(f"/product/agents/{made['id']}", headers=h)).status_code == 404
    assert [a["id"] for a in (await client.get("/product/agents", headers=h)).json()] == []


async def test_the_assistant_uses_the_platform_key_but_other_features_do_not(monkeypatch):
    from api.product import llm_gateway

    seen = {}

    async def fake_inference(llm, messages, system):
        seen["llm"] = llm
        return "hi"

    def fake_service(provider, model, key, **extra):
        seen["cfg"] = (provider, model, key)
        return "svc"

    import api.services.pipecat.service_factory as sf
    import api.services.workflow.qa.analysis as qa

    monkeypatch.setattr(sf, "create_llm_service_from_provider", fake_service)
    monkeypatch.setattr(qa, "_run_llm_inference", fake_inference)
    monkeypatch.setenv("PRODUCT_ASSISTANT_OPENAI_KEY", "sk-platform")
    class Svc:
        def __init__(self, api_key, settings):
            seen["gpt6"] = (api_key, settings.model, settings.extra)

    class Settings:
        def __init__(self, model, extra=None):
            self.model, self.extra = model, extra

    monkeypatch.setattr(sf, "OpenAILLMService", Svc)
    monkeypatch.setattr(sf, "OpenAILLMSettings", Settings)
    out = await llm_gateway.CoreLLM().complete(1, 1, "sys", [{"role": "user", "content": "x"}], platform=True)
    # the platform's helper runs on GPT-6 Luna with a low reasoning effort and no sampling settings (OpenAI only takes them with effort "none")
    assert out == "hi" and seen["gpt6"] == ("sk-platform", "gpt-6-luna", {"reasoning_effort": "low"}) and "cfg" not in seen
    await llm_gateway.CoreLLM().complete(1, 1, "sys", [{"role": "user", "content": "x"}], platform=True, reasoning="medium", temperature=0.9)
    assert seen["gpt6"][2] == {"reasoning_effort": "medium"}
    await llm_gateway.CoreLLM().complete(1, 1, "sys", [{"role": "user", "content": "x"}], platform=True, reasoning="bogus")
    assert seen["gpt6"][2] == {"reasoning_effort": "low"}
    monkeypatch.setenv("PRODUCT_ASSISTANT_MODEL", "gpt-4.1-mini")  # the owner can still pick an older model without a release
    seen.clear()
    await llm_gateway.CoreLLM().complete(1, 1, "sys", [{"role": "user", "content": "x"}], platform=True)
    assert seen["cfg"] == ("openai", "gpt-4.1-mini", "sk-platform") and "gpt6" not in seen


class FakePlivoCompliance:
    """Stands in for Plivo's compliance service."""

    def __init__(self, fail=False):
        self.fail, self.sent, self.state, self.linked = fail, [], ("submitted", None), []

    async def needed(self, business_type):
        if business_type in ("individual", "sole_proprietor"):
            return [{"kind": "pan", "name": "PAN", "required": True}, {"kind": "address_proof", "name": "Address proof", "required": True}]
        return [{"kind": "business_proof", "name": "Registration Certificate", "required": True}, {"kind": "gst", "name": "GST Certificate", "required": True}]

    async def submit(self, data, docs, callback_url, compliance_id=None):
        self.again = compliance_id
        self.alias = data.get("alias")
        if self.fail:
            from api.product.plivo_kyc import ComplianceError

            raise ComplianceError("Plivo returned no document list")
        self.sent.append((data["business_name"], sorted(d["kind"] for d in docs), callback_url))
        return "cmp-123"

    async def status(self, cid):
        assert cid == "cmp-123"
        return self.state

    async def link(self, number, cid):
        self.linked.append((number, cid))


def _form(kind="company"):
    form = {"business_name": "Smile Dental", "business_type": kind, "contact_name": "Asha Rao", "contact_email": "asha@smile.in", "contact_phone": "+919999999999",
            "address": "12 MG Road", "city": "Pune", "state": "Maharashtra", "postal_code": "411001", "pan": "ABCDE1234F", "gstin": "27ABCDE1234F1Z5"}
    docs = [{"kind": k, "name": f"{k}.pdf", "mime": "application/pdf", "data_b64": PDF} for k in ("pan", "address_proof", "business_proof", "gst")]
    return form, docs


async def test_kyc_is_sent_to_the_carrier_and_settles_by_itself(client, monkeypatch):
    from api.product import kyc_router, plivo_kyc

    fake = FakePlivoCompliance()
    client._transport.app.dependency_overrides[plivo_kyc.get_compliance] = lambda: fake
    monkeypatch.setenv("PRODUCT_OPS_SECRET", "ops")
    _, tok = await signup(client, "a@x.com")
    live = {**bearer(tok), "X-Environment": "live"}
    form, docs = _form()
    # a business must send its registration and GST papers
    assert (await client.put("/product/kyc", json={**form, "documents": docs[:2]}, headers=live)).json()["detail"]["code"] == "documents_missing"
    sent = (await client.put("/product/kyc", json={**form, "documents": docs}, headers=live)).json()
    assert sent["status"] == "submitted" and "plivo_id" not in sent["data"] and fake.sent[0][0] == "Smile Dental" and fake.sent[0][1] == ["address_proof", "business_proof", "gst", "pan"]
    assert fake.sent[0][2].endswith("/api/v1/product/hooks/plivo-kyc")
    # still being checked: nothing changes
    assert (await client.get("/product/kyc", headers=live)).json()["status"] == "submitted"
    # the carrier approves; the callback makes us ask it, and the workspace is approved without anyone clicking
    fake.state = ("approved", None)
    assert (await client.post("/product/hooks/plivo-kyc", json={"compliance_id": "cmp-123"})).status_code == 200
    assert (await client.get("/product/kyc", headers=live)).json()["status"] == "approved"


async def test_a_rejection_comes_back_with_the_reason_and_a_failed_submission_falls_back_to_a_person(client, monkeypatch):
    from api.product import kyc_router, plivo_kyc

    fake = FakePlivoCompliance()
    client._transport.app.dependency_overrides[plivo_kyc.get_compliance] = lambda: fake
    _, tok = await signup(client, "a@x.com")
    live = {**bearer(tok), "X-Environment": "live"}
    form, docs = _form()
    await client.put("/product/kyc", json={**form, "documents": docs}, headers=live)
    fake.state = ("rejected", "GST certificate is blurry")
    async with client.session_factory() as s:
        assert await kyc_router.sync_all(s, fake, None) == 1
    got = (await client.get("/product/kyc", headers=live)).json()
    assert got["status"] == "rejected" and got["note"] == "GST certificate is blurry"
    # fixing it sends the same application again, instead of opening a second one
    assert fake.again is None and fake.alias.startswith("Smile Dental (")
    fixed = (await client.put("/product/kyc", json={**form, "documents": docs[3:]}, headers=live)).json()
    assert fixed["status"] == "submitted" and fake.again == "cmp-123"
    # when the carrier can't be reached the verification is simply waiting for a person, like before
    broken = FakePlivoCompliance(fail=True)
    client._transport.app.dependency_overrides[plivo_kyc.get_compliance] = lambda: broken
    again = (await client.put("/product/kyc", json={**form, "documents": docs}, headers=live)).json()
    assert again["status"] == "submitted"
    async with client.session_factory() as s:
        row = await kyc_router.get_row(s, (await workspace(client)).id)
        assert "no document list" in row.data["auto_error"] and "plivo_id" not in row.data


def test_plivo_requirements_are_read_whatever_the_reply_looks_like():
    from api.product import plivo_kyc

    reply = {"api_id": "x", "requirements": {"documents": [{"document_type_id": "d1", "name": "Registration Certificate", "proof_required": True, "data_fields": [{"field_name": "business_name"}]},
                                                           {"document_type_id": "d2", "name": "GST Registration Certificate", "proof_required": True}]}}
    got = plivo_kyc._doc_types(reply)
    assert [(d["id"], plivo_kyc.kind_of(d["name"]), d["fields"]) for d in got] == [("d1", "business_proof", ["business_name"]), ("d2", "gst", [])]



def test_plivo_requirements_read_required_fields():
    from api.product import plivo_kyc

    reply = {"requirement_id": "r", "document_types": [{"document_type_id": "d1", "name": "Registration Certificate", "proof_required": True,
                                                         "required_fields": [{"field_name": "business_name", "required": True}, {"field_name": "note", "required": False}]}]}
    assert plivo_kyc._doc_types(reply)[0]["fields"] == ["business_name"]


async def test_details_only_documents_are_sent_to_plivo_without_a_file():
    import httpx

    from api.product import plivo_kyc

    reply = {"document_types": [{"document_type_id": "d-pan", "name": "PAN Card", "proof_required": True, "required_fields": []},
                                {"document_type_id": "d-details", "name": "Business Details", "proof_required": False, "required_fields": [{"field_name": "business_name", "required": True}]}]}
    sent = []

    def handle(request):
        if request.url.path.endswith("Requirements"):
            return httpx.Response(200, json=reply)
        sent.append(request.content.decode("utf-8", "ignore"))
        return httpx.Response(201, json={"compliance_id": "cmp-9"})

    comp = plivo_kyc.PlivoCompliance("id", "token", transport=httpx.MockTransport(handle))
    assert [d["kind"] for d in await comp.needed("individual")] == ["pan"]  # nothing to upload for the details-only one
    pan = {"kind": "pan", "name": "scan.pdf", "mime": "application/pdf", "b64": "JVBERi0="}
    assert await comp.submit({"business_type": "individual", "business_name": "Asha Rao"}, [pan], None) == "cmp-9"
    assert '"document_type_id": "d-details", "data_fields": {"business_name": "Asha Rao"}' in sent[0]
    assert "documents[0].file" in sent[0] and "documents[1].file" not in sent[0]

    reply["document_types"][1]["required_fields"].append({"field_name": "aadhaar_number", "required": True})
    with pytest.raises(plivo_kyc.ComplianceError, match="aadhaar_number"):  # said plainly, instead of being left out
        await comp.submit({"business_type": "individual", "business_name": "Asha Rao"}, [pan], None)


async def test_the_form_asks_for_what_plivo_needs(client):
    from api.product import plivo_kyc

    client._transport.app.dependency_overrides[plivo_kyc.get_compliance] = lambda: FakePlivoCompliance()
    _, tok = await signup(client, "a@x.com")
    live = {**bearer(tok), "X-Environment": "live"}
    biz = (await client.get("/product/kyc/requirements?business_type=company", headers=live)).json()
    assert biz["auto"] and [d["kind"] for d in biz["documents"]] == ["business_proof", "gst"]
    form, docs = _form()
    # a business no longer needs PAN or address proof, but its GST number is required
    r = await client.put("/product/kyc", json={**form, "pan": "", "gstin": None, "documents": docs[2:]}, headers=live)
    assert r.json()["detail"]["code"] == "gstin_missing"
    assert (await client.put("/product/kyc", json={**form, "pan": "", "documents": docs[2:]}, headers=live)).json()["status"] == "submitted"
