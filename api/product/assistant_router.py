"""The helper in the corner of the app: answers questions about running the platform, with the person's own account in mind."""

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from api.db.models import TelephonyPhoneNumberModel
from api.db.product_models import ProductAgentModel
from api.product import config, help_content
from api.product import site_reader
from api.product.setup_router import get_fetcher
from api.product.deps import Ctx, get_ctx
from api.product.llm_gateway import LLMGateway, get_llm
from api.utils import rate_limit

router = APIRouter(prefix="/product/assistant", tags=["assistant"])

PAGES = [
    ("/", "Home: today's numbers and a to-do list"), ("/agents", "Agents: create, edit, publish. Each agent has Flow and Configuration views"),
    ("/conversations", "Conversations: every call with transcript, summary, mood, cost and recording"), ("/contacts", "Contacts and the do-not-call list"),
    ("/numbers", "Phone Numbers: buy one, bring your own, assign it to an agent, set opening hours"), ("/campaigns", "Campaigns: call a list of numbers"),
    ("/knowledge", "Knowledge: websites, PDFs, text and Q&A the agents use, plus questions callers asked that nobody could answer"),
    ("/tools", "Tools & Integrations: Google Calendar, Calendly, HubSpot, Salesforce, Zoho, Shopify, Slack, WhatsApp, Google Sheets, Razorpay links"),
    ("/voices", "Voices"), ("/analytics", "Analytics"), ("/billing", "Billing & Usage: balance, add money, price slabs, invoices"),
    ("/settings", "Team & Settings: team, roles, security, privacy, branding"), ("/developers", "Developers: API keys, webhooks (Advanced view)"), ("/help", "Help articles"),
]
FACTS = """- Calls are billed per minute, rounded up (61 seconds = 2 minutes). A call that never connects is free. Practice calls from the browser are charged at the same price.
- The price per minute depends on the money in the wallet: more balance, lower price, and a slab once reached is kept. Phone number rent is billed separately.
- An agent has two copies: a private Test copy (edit and try freely) and a Live copy callers reach. Press Publish to send the latest changes live.
- Agent tabs under Configuration: Personality (who it is, what you do, script), Voice, Brain, Knowledge, Q&A, Tools, Behavior, Phone, Test, Versions, Publish.
- The Flow view is a top-to-bottom canvas: Start call, Ask a question, Do something, Yes/No check, Hand to a human, Close, Global rules, Send call data, API trigger, Call quality check. "Try a call" chats with the agent.
- The Q&A tab holds questions with fixed answers; they go into the agent's global prompt.
- Numbers in India may need KYC before they can be bought.
- Roles: owner, admin, developer, viewer.
- My Number: the person forwards missed or busy calls on their own mobile number to Swarvo, and their AI agent answers. Calls show in Conversations; a caller who says urgent, WhatsApp or call back is tagged and the person gets a push."""


class Msg(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=16000)


class ChatBody(BaseModel):
    messages: list[Msg] = Field(min_length=1, max_length=20)
    page: str = Field(default="/", max_length=120)


class ChatOut(BaseModel):
    reply: str


def _system(page: str, state: str) -> str:
    pages = "\n".join(f"- {p}: {d}" for p, d in PAGES)
    help_ = "\n".join(f"- {t}: {b}" for _, t, _, b in help_content.ARTICLES)
    return (
        f"You are the built-in helper for {config.PRODUCT_NAME}, a voice-agent platform. You help the person run it: setting up agents, numbers, billing, integrations and fixing problems.\n"
        "Rules: be brief and concrete (under 120 words unless they ask for detail). Use short numbered steps for how-to answers. Use plain words, no jargon. "
        "Only say things supported by the facts below; if you don't know, say so and suggest the Help page or support. Never invent prices, features or settings. "
        "Never ask for passwords, API keys or card details; if the person pastes a secret, tell them not to share it. "
        "When pointing to a page, write a markdown link using exactly one of the paths listed, like [Billing & Usage](/billing).\n\n"
        f"Pages:\n{pages}\n\nFacts:\n{FACTS}\n\nHelp articles:\n{help_}\n\n"
        f"The person is on the page: {page}.\nTheir account right now: {state}"
    )


def _fallback(question: str) -> str:
    words = {w for w in re.findall(r"[a-z]{4,}", question.lower())}
    best = max(help_content.ARTICLES, key=lambda a: len(words & set(re.findall(r"[a-z]{4,}", (a[1] + " " + a[3]).lower()))), default=None)
    if best and words & set(re.findall(r"[a-z]{4,}", (best[1] + " " + best[3]).lower())):
        return f"**{best[1]}**\n{best[3]}\n\nMore in [Help](/help)."
    return "I couldn't reach the assistant just now. Try the [Help](/help) page, or ask again in a moment."


async def _state(ctx: Ctx, page: str = "/") -> str:
    agents = (await ctx.session.execute(select(ProductAgentModel.public_id, ProductAgentModel.name, ProductAgentModel.status).where(ProductAgentModel.workspace_id == ctx.workspace.id).limit(12))).all()
    numbers = await ctx.session.scalar(select(func.count()).select_from(TelephonyPhoneNumberModel).where(TelephonyPhoneNumberModel.organization_id == ctx.workspace.live_org_id)) or 0
    listing = ", ".join(f"{n} [id {i}] ({s})" for i, n, s in agents) or "none yet"
    extra = ""
    try:  # how busy today was, and what needs the person: best effort, never blocks an answer
        from datetime import datetime, time

        from api.db.models import WorkflowRunModel
        from api.product.conversations_router import _scope

        rows = (await ctx.session.scalars(_scope(ctx).where(WorkflowRunModel.created_at >= datetime.combine(datetime.utcnow().date(), time.min)).limit(200))).all()
        tagged = [t for r in rows for t in ((r.gathered_context or {}).get("swarvo_tags") or [])]
        mine = sum(1 for r in rows if (r.initial_context or {}).get("forwarded_from_personal_number"))
        extra = f" calls today: {len(rows)} ({mine} on their own number via My Number); urgent: {tagged.count('urgent')}; asked for WhatsApp: {tagged.count('whatsapp')}."
    except Exception:  # noqa: BLE001
        pass
    here = ""
    m = re.match(r"^/agents/([\w-]+)", page or "")
    if m:  # the person is looking at one agent: "this agent", "it", "change the voice" all mean this one
        a = await ctx.session.scalar(select(ProductAgentModel).where(ProductAgentModel.public_id == m.group(1), ProductAgentModel.workspace_id == ctx.workspace.id))
        if a is not None:
            here = (f" THE PERSON IS LOOKING AT THIS AGENT RIGHT NOW (every request about 'this agent' or 'it' is about it): id {a.public_id}, name {a.name}, status {a.status}, role {a.role}, tone {a.tone}, voice {a.voice_id or 'default'}, "
                    f"business {a.business}. Current script: {(a.script or '(empty)')[:1500]}")
    return f"role {ctx.role}; agents: {listing}; phone numbers: {numbers}.{extra}{here}"


@router.post("/chat", response_model=ChatOut)
async def chat(body: ChatBody, ctx: Ctx = Depends(get_ctx), llm: LLMGateway = Depends(get_llm)):
    await rate_limit.enforce(f"passist:{ctx.user.id}", 40, 600, "You're asking quickly. Give it a minute and try again.")
    messages = [{"role": m.role, "content": m.content} for m in body.messages[-10:]]
    last = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    try:
        text = (await llm.complete(ctx.workspace.test_org_id, ctx.user.id, _system(body.page, await _state(ctx)), messages, platform=True)).strip()
    except Exception:  # noqa: BLE001 - no model available: answer from the help articles instead
        text = ""
    return ChatOut(reply=text[:2500] or _fallback(last))


# ---- the AI home page: the model plans, the person's own browser session carries the plan out -------------------------------------
# Reads run on their own; anything that changes something is shown to the person to confirm first. The browser calls the normal product
# endpoints, so roles, workspaces and limits apply exactly as if the person had clicked the buttons.
TOOLS: dict[str, tuple[str, str]] = {
    "setup_agent": ("auto", "{text: string, languages?: string[]}  -> builds a whole agent in one go (reads their website, writes the agent, adds knowledge, picks the voice, puts it live, connects a free number). Pass everything the person said: the website address and/or what they do and want. languages is what they chose: [\"Hinglish\"] (Hindi and English mixed, the default), [\"English\"], [\"Hindi\"], [\"Tamil\"] and so on"),
    "read_website": ("read", "{url: string}  -> the text of a website's home page and its other pages (prices, services, about). Use it when the person asks about their website: its prices, services, hours or anything on it. Then answer from what it returns, and offer to save it to knowledge with add_knowledge_text. If it fails, say plainly the site could not be read (some sites block readers or load their content with scripts) and ask them to paste the prices here"),
    "list_agents": ("read", "{}  -> all agents with id, name, status"),
    "list_templates": ("read", "{}  -> agent templates (key, name, role, blurb)"),
    "list_numbers": ("read", "{}  -> phone numbers with id, number, assigned agent"),
    "list_contacts": ("read", "{q?: string}  -> people who called or were called"),
    "list_conversations": ("read", "{}  -> recent calls with summary, mood, duration"),
    "list_campaigns": ("read", "{}  -> outbound campaigns and progress"),
    "list_knowledge": ("read", "{}  -> knowledge documents the agents use"),
    "list_integrations": ("read", "{}  -> connected services (calendar, CRM, WhatsApp...)"),
    "get_wallet": ("read", "{}  -> balance and minutes left"),
    "go_to": ("ui", "{path: string}  -> open a page. Use only paths from the page list"),
    "create_agent": ("auto", "{name: string, template?: string, business?: string, what_you_do?: string, script?: string, tone?: string}  -> new agent (private test copy)"),
    "update_agent": ("auto", "{agent_id: string, name?, business?, what_you_do?, script?, tone?}  -> change an agent"),
    "set_voice": ("auto", "{agent_id: string, voice?: string, languages?: string[]}  -> sets the agent's voice. Leave voice empty to get the recommended best voice for the agent's language; or pass a voice name or a hint like \"female\", \"male\", \"calm\". Use this whenever they talk about the voice"),
    "rewrite_agent": ("auto", "{agent_id: string, wishes?: string}  -> rewrites the agent's script and how it talks so it sounds like a real, warm person (short natural sentences, fillers, real examples for this business), keeping its name. Use it when they say the script is bad, robotic, too long or ask for a better or more human script. wishes = what they want changed"),
    "publish_agent": ("auto", "{agent_id: string}  -> send the latest changes live"),
    "assign_number": ("write", "{number_id: string, agent_id: string | null}  -> point a number at an agent (null removes it)"),
    "block_numbers": ("write", "{numbers: string}  -> add to the do-not-call list"),
    "add_knowledge_text": ("auto", "{title: string, text: string}  -> add a note to knowledge"),
    "add_knowledge_qa": ("auto", "{title: string, pairs: [{q: string, a: string}]}  -> add fixed question/answers"),
}


class SiteBody(BaseModel):
    url: str = Field(min_length=3, max_length=2048)


@router.post("/site")
async def read_website(body: SiteBody, ctx: Ctx = Depends(get_ctx), fetch=Depends(get_fetcher)):
    """Read a website for the chat assistant: the plain text of the home page and its best pages (prices first)."""
    await rate_limit.enforce(f"psite:{ctx.user.id}", 20, 600, "You're going quickly. Give it a minute and try again.")
    try:
        pages = await site_reader.read_site(body.url, fetch)
    except ValueError as e:
        return {"ok": False, "problem": str(e), "pages": []}
    return {"ok": True, "pages": [{"url": p.url, "title": p.title, "text": p.text[:5000]} for p in pages]}


class VoiceBody(BaseModel):
    agent_id: str = Field(max_length=40)
    voice: str = Field(default="", max_length=80)
    languages: list[str] = Field(default_factory=list, max_length=3)


async def _own_agent(ctx: Ctx, agent_id: str) -> ProductAgentModel:
    from api.product.errors import product_error

    a = await ctx.session.scalar(select(ProductAgentModel).where(ProductAgentModel.public_id == agent_id, ProductAgentModel.workspace_id == ctx.workspace.id))
    if a is None:
        raise product_error(404, "not_found", "I couldn't find that agent.")
    return a


@router.post("/voice")
async def pick_agent_voice(body: VoiceBody, ctx: Ctx = Depends(get_ctx)):
    """The voice to give an agent: the one asked for (name or a hint like female/male), else the best for the agent's language."""
    from api.product import setup_auto, setup_flow

    a = await _own_agent(ctx, body.agent_id)
    langs = setup_auto.clean_languages(body.languages) or setup_auto.clean_languages((a.style or {}).get("languages")) or setup_auto.clean_languages(["Hinglish"])
    cat, usable = await setup_flow.usable_voices(ctx.session, ctx.user.email)
    want = body.voice.strip().lower()
    if want:
        hit = [v for v in cat if usable(v) and (want == v.id.lower() or want == v.name.lower())]
        if not hit:
            gender = "female" if want in ("female", "woman", "girl", "lady") else "male" if want in ("male", "man", "boy") else ""
            pool = [v for v in cat if usable(v) and (not gender or (getattr(v, "gender", "") or "").lower() == gender) and setup_flow._supports(v, langs[0])]  # noqa: SLF001
            hit = [v for v in pool if want in f"{v.name} {v.style or ''} {v.tts.get('description') or ''}".lower()] or (pool if gender else [])
        if hit:
            v = hit[0]
            return {"id": v.id, "name": v.name, "reason": "The voice you asked for.", "languages": langs}
    pick = setup_flow.pick_voice(cat, usable, langs)
    if pick is None:
        return {"id": None, "name": None, "reason": "No voice is ready for that language yet.", "languages": langs}
    return {"id": pick["id"], "name": pick["name"], "reason": pick["reason"], "languages": langs}


class RewriteBody(BaseModel):
    agent_id: str = Field(max_length=40)
    wishes: str = Field(default="", max_length=3000)


@router.post("/rewrite")
async def rewrite_agent_script(body: RewriteBody, ctx: Ctx = Depends(get_ctx), llm: LLMGateway = Depends(get_llm)):
    """A fresh, human-sounding script and description for an existing agent, from what it already knows plus what the person wants changed."""
    from api.product import agent_writer, setup_auto, voices as voices_mod

    await rate_limit.enforce(f"prewrite:{ctx.user.id}", 20, 600, "You're going quickly. Give it a minute and try again.")
    a = await _own_agent(ctx, body.agent_id)
    langs = setup_auto.clean_languages((a.style or {}).get("languages")) or setup_auto.clean_languages(["Hinglish"])
    v = next((x for x in voices_mod.catalogue() if x.id == a.voice_id), None) if a.voice_id else None
    notes = "\n".join(x for x in (
        f"Business: {a.business}" if a.business else "", f"What they do: {a.what_you_do}" if a.what_you_do else "", f"Role: {a.role}" if a.role else "",
        f"Current script (improve it, keep every real fact, drop robotic phrasing):\n{a.script}" if a.script else "", f"What the owner wants changed: {body.wishes}" if body.wishes else "") if x)
    draft, generated = await agent_writer.write_agent(llm, ctx.workspace.test_org_id, ctx.user.id, usecase="custom", description=notes, languages=langs,
                                                       voice_gender=getattr(v, "gender", None) if v else None, voice_name=v.name if v else None)
    if not generated:
        return {"ok": False, "problem": "I couldn't reach the writer just now. Try again in a moment."}
    return {"ok": True, "script": draft.get("script") or "", "what_you_do": draft.get("what_you_do") or "", "tone": draft.get("tone") or None}


class PlanBody(BaseModel):
    messages: list[Msg] = Field(min_length=1, max_length=40)
    page: str = Field(default="/", max_length=120)


class Call(BaseModel):
    id: str
    tool: str
    kind: str
    args: dict


class PlanOut(BaseModel):
    reply: str
    calls: list[Call] = Field(default_factory=list)


def _plan_system(state: str, page: str = "/") -> str:
    pages = "\n".join(f"- {p}: {d}" for p, d in PAGES)
    tools = "\n".join(f"- {n} ({k}): {d}" for n, (k, d) in TOOLS.items())
    return (
        f"You are the assistant inside {config.PRODUCT_NAME}, a voice-agent platform. You run the platform for the person: you can look things up and, when asked, create and change things.\n"
        'Reply with ONLY a JSON object: {"reply": "short message to the person", "calls": [{"tool": "name", "args": {...}}]}. No text outside the JSON.\n'
        "Rules:\n- Use tools instead of guessing. To find ids, call a list_ tool first, then use the ids it returns.\n"
        "- Results of tools you called come back as a message starting with TOOL RESULTS. Use them to finish the job, then answer with an empty calls list.\n"
        "- Do what the person asks straight away. Never ask \"shall I go ahead?\" or ask them to confirm; creating, changing and publishing agents and adding knowledge run immediately. Only assign_number and block_numbers are shown to the person to approve. Never invent ids, phone numbers or prices.\n"
        "- Do not ask for passwords, API keys or card details; money, buying numbers and billing are done by the person on the Billing and Phone Numbers pages, so point there with go_to.\n"
        "- People write in every way: one word, bad spelling, Hindi in English letters, a pasted website, a long story. Understand all of it. "
        "When the person wants a new agent, or just names a business or a website (\"dentist\", \"mera salon hai\", \"we sell sarees, sareeghar.in\"), call setup_agent right away with everything they have said so far. It does everything by itself. "
        "Even a few words are enough: do not ask for more detail first. The ONE thing to ask before building is the language, unless they already said it or wrote in it: ask \"Which language should your agent speak? Hinglish (Hindi and English mixed) is the default, or choose English, Hindi, Tamil, Telugu, Marathi, Bengali, Gujarati, Kannada, Malayalam or Punjabi.\" If they answer \"default\", \"any\" or anything unclear, use Hinglish. Pass their choice in languages. Only if they have said nothing about a business at all (for example just \"hi\"), reply with ONE friendly line asking what their business is, with two short examples, then call setup_agent as soon as they answer. "
        "Never ask about voices, languages, tone, tools or phone numbers: it chooses well and the person can change them later. Do not use create_agent for this.\n"
        "- If the person gives a website and asks something about it (prices, services, timings, \"read my site\", \"pricing nikal lo\"), call read_website, never setup_agent. Only call setup_agent when they want an agent built.\n"
        "- After setup_agent returns, reply in two short sentences: say the agent is ready and live, and tell them to press Talk to try it. Then suggest the single most useful next thing (for example adding their calendar), and do it for them if they say yes.\n"
        "- When creating an agent by hand with create_agent, write a useful script (numbered steps of what the agent should do on a call) from what the person told you.\n"
        "- EXISTING AGENTS: if the person talks about an agent that already exists (it is in 'agents' in their account, or they are looking at it right now, or they say 'my agent', 'it', 'this one', 'change', 'edit', 'update', 'fix', 'improve'), change THAT agent with update_agent, set_voice or rewrite_agent using its id. NEVER call setup_agent or create_agent for it, and never make a second agent. Only build a new agent when they clearly ask for a new, different one.\n"
        "- VOICE: when they mention the voice (change it, make it female, calmer, better), call set_voice. With no preference, leave voice empty: it picks the recommended best voice for the agent's language.\n"
        "- SCRIPT: when they say the script is bad, robotic, long, or ask for a better or human script, call rewrite_agent (it writes a warm, natural, business-specific script). Do not write long scripts yourself in this JSON.\n"
        "- DO IT NOW: never reply 'sure', 'okay, I will', 'it can be done' or 'working on it' without the matching call in the SAME reply. If you say you will do something, put the call in calls. If nothing needs doing, answer the question instead. After changing an agent, publish_agent only if they asked to put it live or it is already live and they want the change to reach callers; otherwise tell them it is saved in the test copy and offer to publish.\n"
        "- Keep the JSON small: put long text only where a tool needs it, and never paste a website or long text back into your reply.\n"
        "- Be brief and plain. Short sentences. Use **bold** sparingly and markdown links like [Billing & Usage](/billing) with paths from the page list.\n\n"
        f"Pages:\n{pages}\n\nTools:\n{tools}\n\nFacts:\n{FACTS}\n\nThe person is on the page: {page}.\nTheir account right now: {state}"
    )


_PROMISE = re.compile(r"\b(sure|surely|of course|certainly|okay|ok|will do|i('| wi)ll|let me|working on it|on it|right away|one moment|ho jayega|kar deta|kar dunga|kar raha|ठीक है|कर देता|हो जाएगा)\b", re.I)


def _looks_like_plan(text: str) -> bool:
    t = text.lstrip()
    return t.startswith("{") or t.startswith("```") or '"calls"' in t or '"tool"' in t


def _loads(raw: str):
    import json

    start, end = raw.find("{"), raw.rfind("}")
    if start < 0:
        return None
    for chunk in ([raw[start:end + 1]] if end > start else []) + [raw[start:] + tail for tail in ('"}', '"}}', '"}]}', '"}}]}', '"}}}]}', '}}', '}]}', '}}]}')]:  # a reply cut off mid-way: close it
        try:
            data = json.loads(chunk)
            if isinstance(data, dict):
                return data
        except ValueError:
            continue
    return None


def _parse_plan(text: str) -> tuple[str, list[dict], bool]:
    """(reply, calls, ok). ok is False when the model wrote something that looks like a plan but could not be read: the caller asks again and never shows it."""
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-z]*\n?|```$", "", raw).strip()
    data = _loads(raw)
    if not isinstance(data, dict):
        return ("", [], False) if _looks_like_plan(raw) else (raw[:2500], [], True)
    raw_calls = data.get("calls") or ([data] if data.get("tool") in TOOLS else [])  # a bare {"tool": ..., "args": ...} is a call too
    calls = [c for c in raw_calls if isinstance(c, dict) and c.get("tool") in TOOLS][:5]
    return str(data.get("reply") or "")[:2500], [{"tool": c["tool"], "args": c.get("args") if isinstance(c.get("args"), dict) else {}} for c in calls], True


@router.post("/plan", response_model=PlanOut)
async def plan(body: PlanBody, ctx: Ctx = Depends(get_ctx), llm: LLMGateway = Depends(get_llm)):
    await rate_limit.enforce(f"pplan:{ctx.user.id}", 60, 600, "You're asking quickly. Give it a minute and try again.")
    messages = [{"role": m.role, "content": m.content[:6000]} for m in body.messages[-24:]]
    system = _plan_system(await _state(ctx, body.page), body.page)
    reply, raw_calls = "", []
    try:
        text = await llm.complete(ctx.workspace.test_org_id, ctx.user.id, system, messages, platform=True)
        reply, raw_calls, ok = _parse_plan(text)
        last_is_result = messages[-1]["content"].startswith("TOOL RESULTS")
        why = ""
        if not ok:
            why = "Your last reply was not valid JSON (it may have been cut off). Reply again with ONLY a short, valid JSON object {\"reply\": ..., \"calls\": [...]}. Keep long text out of it."
        elif not raw_calls and not last_is_result and _PROMISE.search(reply or "") and re.search(r"\b(agent|voice|script|change|update|set|make|create|publish|add|rewrite|assign)\b", messages[-1]["content"], re.I):
            why = "You said you would do it but returned no calls. Return the JSON now with the calls that actually do what the person asked."
        if why:  # one more try, so the person never has to say \"continue\"
            text = await llm.complete(ctx.workspace.test_org_id, ctx.user.id, system, [*messages, {"role": "assistant", "content": text[:3000]}, {"role": "user", "content": why}], platform=True)
            reply2, calls2, ok2 = _parse_plan(text)
            if ok2:
                reply, raw_calls = reply2, calls2
            elif not ok:
                reply, raw_calls = "That was a lot at once, and my answer got cut off. Please say it again in a shorter way and I will do it.", []
        if not ok and not raw_calls and not reply:
            reply = "That was a lot at once, and my answer got cut off. Please say it again in a shorter way and I will do it."
    except Exception:  # noqa: BLE001 - no model available
        reply, raw_calls = "I couldn't reach the assistant just now. Please try again in a moment.", []
    import secrets

    calls = [Call(id=secrets.token_hex(4), tool=c["tool"], kind=TOOLS[c["tool"]][0], args=c["args"]) for c in raw_calls]
    return PlanOut(reply=reply or ("Working on it." if calls else "Done."), calls=calls)
