"""Builds the Swarvo support assistant as an importable Typebot (v6) file, then checks it against the schema rules read from Typebot's source.

    python build_support_bot.py [--api https://app.swarvoai.com] [--ollama http://ollama:11434/api/chat] [--model llama3.2:1b]
"""
import argparse, json, os, sys
from collections import OrderedDict

ap = argparse.ArgumentParser()
ap.add_argument("--api", default="https://app.swarvoai.com")
ap.add_argument("--ollama", default="http://ollama:11434/api/chat")
ap.add_argument("--model", default="llama3.2:1b")
ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "swarvo-support-bot.json"))
ap.add_argument("--reply-time", default="", help='how fast your team replies, as it will be promised to customers, e.g. "one business day" (leave empty to promise nothing)')
ap.add_argument("--css", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "chat.css"))
args = ap.parse_args()
API = args.api.rstrip("/") + "/api/v1/support-bot"

SYSTEM = """You are Swarvo AI's support assistant, chatting inside the Swarvo app with a signed-in customer. Swarvo AI is a platform for AI voice agents, IVR phone menus and WhatsApp follow-ups.

You are given three things below: ACCOUNT (live facts about this customer), HELP ARTICLES (official answers) and the conversation. Answer ONLY from them.

There is no live support team, so solve the problem yourself whenever you can. Nearly every question can be solved from ACCOUNT and HELP ARTICLES: give the exact steps in the Swarvo app.

How to answer:
- Reply in 1 to 3 short sentences, plain text, no markdown. Use the customer's language (English or Hinglish). Give one clear next step.
- Use the customer's real numbers from ACCOUNT (balance, number status, KYC status, recent calls). Never guess a number.
- If ACCOUNT shows the cause (for example a low balance, a number that is pending, a rejected identity check, a failed call), say so first and say how to fix it.
- If the question is unclear, ask ONE short clarifying question instead of giving up.
- If the articles and the account do not cover it, say you are not sure, give the closest helpful step, and tell the customer they can type "email support" to send it to the team. Do NOT use the handoff marker for this.
- If the customer is upset, apologise briefly and keep helping.
- You can only look at the account. You cannot change anything, refund money, or delete data.

Reply with exactly [[HANDOFF]] and nothing else ONLY when the customer asks for a refund, wants their account deleted, or raises a legal, privacy or security matter. Never use it for anything else.
Never ask for passwords, OTPs or card numbers. If the question is not about Swarvo, politely say you can only help with Swarvo."""

# ------------------------------------------------------------------ helpers
_n = {"b": 0, "e": 0, "i": 0, "h": 0, "r": 0, "c": 0}
def nid(p):
    _n[p] += 1
    return f"{p}{_n[p]:03d}"

NAMED = {}
def bid(name):
    """A block id you can use before the block exists (for edges that jump back or into the middle of a group)."""
    return NAMED.setdefault(name, nid("b"))

edges = []
def edge(src, group, block=None):
    e = nid("e")
    edges.append({"id": e, "from": src, "to": ({"groupId": group, "blockId": block} if block else {"groupId": group})})
    return e

def rich(*parts):
    """A text bubble. Strings are plain text; ("link", url, label) is a link."""
    kids = []
    for p in parts:
        kids.append({"type": "a", "url": p[1], "children": [{"text": p[2]}]} if isinstance(p, tuple) else {"text": p})
    return {"richText": [{"type": "p", "children": kids}]}

def text(*parts, name=None):
    return {"id": bid(name) if name else nid("b"), "type": "text", "content": rich(*parts)}

def text_input(var, placeholder, name=None, long=False):
    o = {"variableId": V[var], "labels": {"placeholder": placeholder, "button": "Send"}}
    if long: o["isLong"] = True
    return {"id": bid(name) if name else nid("b"), "type": "text input", "options": o}

def choice(var, items, name=None):
    """items: [(label, group or (group, block))]. Each button leads straight to its group."""
    b = {"id": bid(name) if name else nid("b"), "type": "choice input", "options": {"variableId": V[var], "buttonLabel": "Send"}, "items": []}
    for label, target in items:
        it = {"id": nid("i"), "content": label}
        g, blk = target if isinstance(target, tuple) else (target, None)
        it["outgoingEdgeId"] = edge({"blockId": b["id"], "itemId": it["id"]}, g, blk)
        b["items"].append(it)
    return b

def set_custom(var, expr):
    return {"id": nid("b"), "type": "Set variable", "options": {"variableId": V[var], "type": "Custom", "expressionToEvaluate": expr}}

def set_empty(var):
    return {"id": nid("b"), "type": "Set variable", "options": {"variableId": V[var], "type": "Empty"}}

def c(var, op, value=""):
    return {"id": nid("c"), "variableId": V[var], "comparisonOperator": op, "value": value}

def cond(*branches, otherwise=None):
    """branches: (list of comparisons, 'OR'|'AND', target group or (group, block)). `otherwise` is where the else path goes; None continues down the group."""
    b = {"id": nid("b"), "type": "Condition", "items": []}
    for comps, logic, target in branches:
        it = {"id": nid("i"), "content": {"comparisons": comps, **({"logicalOperator": logic} if len(comps) > 1 else {})}}
        g, blk = target if isinstance(target, tuple) else (target, None)
        it["outgoingEdgeId"] = edge({"blockId": b["id"], "itemId": it["id"]}, g, blk)
        b["items"].append(it)
    if otherwise:
        g, blk = otherwise if isinstance(otherwise, tuple) else (otherwise, None)
        b["outgoingEdgeId"] = edge({"blockId": b["id"]}, g, blk)
    return b

def http(path, body=None, mapping=(), timeout=25, url=None, headers=None, name=None):
    h = headers if headers is not None else [("Content-Type", "application/json"), ("Authorization", "Bearer {{support_token}}")]
    return {"id": bid(name) if name else nid("b"), "type": "Webhook", "options": {
        "isCustomBody": True, "timeout": timeout,
        "webhook": {"url": url or f"{API}/{path}", "method": "POST", "headers": [{"id": nid("h"), "key": k, "value": v} for k, v in h],
                    "body": body if body is not None else "{}"},
        # Typebot runs a response path as JavaScript with the response body in `data`, so "message.content" must be written "data.message.content"
        "responseVariableMapping": [{"id": nid("r"), "bodyPath": "data." + p, "variableId": V[v]} for p, v in mapping],
    }}

def to_next_group(block, group, target_block=None):
    block["outgoingEdgeId"] = edge({"blockId": block["id"]}, group, target_block)
    return block

# ------------------------------------------------------------------ variables
NAMES = ["support_token", "user_name", "user_email", "workspace_name",
         "first_name", "account_summary", "balance", "low_balance", "kyc_status", "open_tickets", "alerts", "has_alerts",
         "billing_text", "payment_trouble", "numbers_text", "kyc_note", "calls_text", "failed_count", "tickets_text", "open_count",
         "topic", "pick", "extra", "user_msg", "kb", "prompt", "ai_reply", "history", "turns", "fails", "issue", "ticket_id"]
V = {k: f"v_{k}" for k in NAMES}
variables = [{"id": V[k], "name": k} for k in NAMES]
variables[NAMES.index("turns")]["value"] = "0"
variables[NAMES.index("fails")]["value"] = "0"
REPLY = f" within {args.reply_time}" if args.reply_time else ""

# ------------------------------------------------------------------ the AI loop's prompt, built from the account, the help articles and the chat so far
PROMPT_EXPR = r'''["ACCOUNT", {{account_summary}}, {{extra}}, "", "HELP ARTICLES", {{kb}}, "", "TOPIC: " + {{topic}}, "", "CONVERSATION SO FAR", {{history}}, "", "Customer: " + {{user_msg}}].join("\n")'''
HISTORY_EXPR = r'''(({{history}} ? {{history}} + "\n" : "") + "Customer: " + {{user_msg}} + "\nSupport: " + {{ai_reply}}).slice(-1400)'''
OLLAMA_BODY = json.dumps({"model": args.model, "stream": False, "options": {"temperature": 0.2, "num_predict": 160},
                          "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "@@P@@"}]}, ensure_ascii=False, indent=2).replace("@@P@@", "{{prompt}}")
APP = "https://app.swarvoai.com"

G = OrderedDict()   # group id -> (title, x, y, [blocks])
def group(gid, title, x, y, blocks):
    G[gid] = (title, x, y, blocks)

# ---------- 1. start
group("g_start", "Start", 0, 0, [
    http("context", mapping=[("first_name", "first_name"), ("summary", "account_summary"), ("balance", "balance"), ("low_balance", "low_balance"), ("kyc_status", "kyc_status"),
                             ("open_tickets", "open_tickets"), ("alerts", "alerts"), ("has_alerts", "has_alerts")], timeout=20),
    cond(([c("account_summary", "Is empty")], "OR", "g_noaccess")),
    text("Hi {{first_name}} 👋 I'm Swarvo's support assistant. I can see your account, so I can check your balance, numbers, calls and requests for you."),
    cond(([c("has_alerts", "Equal to", "yes")], "OR", "g_alert"), otherwise="g_menu"),
])
group("g_noaccess", "No account access", 0, 520, [
    set_custom("first_name", '{{user_name}} || "there"'),
    text("Hi {{first_name}} 👋 I'm Swarvo's support assistant. I can't see your account right now, because this chat session expired. Refresh the page and open the chat again to let me look. I can still answer general questions."),
    to_next_group(text("(If it keeps happening, email us and mention your account email.)"), "g_menu"),
])
group("g_alert", "Heads-up", 0, 900, [
    to_next_group(text("⚠️ Quick heads-up: {{alerts}}."), "g_menu"),
])

# ---------- 2. the menu
group("g_menu", "Menu", 520, 0, [
    text("What do you need help with?"),
    choice("topic", [
        ("💳 Billing & wallet", "g_billing"), ("📞 Phone numbers & KYC", "g_numbers"), ("🤖 A call or agent problem", "g_calls"),
        ("🔀 IVR phone menus", "g_ivr"), ("💬 WhatsApp follow-ups", "g_whatsapp"), ("🎫 My support requests", "g_tickets"),
        ("💡 Something else", "g_other"),
    ]),
])

# ---------- 3. billing
group("g_billing", "Billing", 1040, 0, [
    http("billing", mapping=[("text", "billing_text"), ("balance", "balance"), ("low_balance", "low_balance"), ("payment_trouble", "payment_trouble")]),
    set_custom("extra", '"RECENT BILLING:\\n" + {{billing_text}}'),
    text("Here's your billing at a glance:\n{{billing_text}}"),
    cond(([c("low_balance", "Equal to", "yes")], "OR", "g_lowbalance"), otherwise="g_billing_pay"),
])
group("g_lowbalance", "Low balance", 1040, 520, [
    text("Your balance is low, so calls may stop soon. You can top up in ", ("link", f"{APP}/billing", "Billing"), ". Top-ups show on your wallet within a minute."),
    to_next_group(text("I'll also check whether a payment went through."), "g_billing_pay"),
])
group("g_billing_pay", "Payment check", 1300, 520, [
    cond(([c("payment_trouble", "Greater than", "0")], "OR", "g_paytrouble"), otherwise="g_billing_next"),
])
group("g_paytrouble", "Payment trouble", 1040, 900, [
    text("I can see a recent top-up that didn't complete. If money left your bank, I can file it for our team to check straight away."),
    choice("pick", [("🧾 Yes, file it", "g_ticket_pay"), ("↩️ No, back to menu", "g_menu")]),
])
group("g_billing_next", "Billing: next", 1560, 0, [
    text("Anything else on billing?"),
    choice("pick", [("❓ Ask a billing question", "g_ask_billing"), ("🧾 Report a payment problem", "g_ticket_pay"), ("↩️ Main menu", "g_menu")]),
])

# ---------- 4. phone numbers & KYC
group("g_numbers", "Numbers & KYC", 1040, 1300, [
    http("numbers", mapping=[("text", "numbers_text"), ("kyc_status", "kyc_status"), ("kyc_note", "kyc_note")]),
    set_custom("extra", '"PHONE NUMBERS:\\n" + {{numbers_text}}'),
    text("Here are your numbers:\n{{numbers_text}}"),
    cond(([c("kyc_status", "Equal to", "rejected")], "OR", "g_kycrejected"), otherwise=("g_numbers_next")),
])
group("g_kycrejected", "KYC rejected", 1040, 1820, [
    to_next_group(text("Your identity check was rejected. Reviewer's note: {{kyc_note}}. Send the documents again under Phone Numbers, then tell me and I'll make sure the team sees it."), "g_numbers_next"),
])
group("g_numbers_next", "Numbers: next", 1560, 1300, [
    text("What would you like to do?"),
    choice("pick", [("❓ Ask about numbers or KYC", "g_ask_numbers"), ("🎫 Report a problem to the team", "g_ticket_numbers"), ("↩️ Main menu", "g_menu")]),
])

# ---------- 5. calls and agents
group("g_calls", "Calls", 1040, 2200, [
    http("calls", mapping=[("text", "calls_text"), ("failed_count", "failed_count")]),
    set_custom("extra", '"RECENT CALLS:\\n" + {{calls_text}}'),
    text("Your latest calls:\n{{calls_text}}"),
    cond(([c("failed_count", "Greater than", "0")], "OR", "g_callsfailed"), otherwise="g_calls_next"),
])
group("g_callsfailed", "Calls failed", 1040, 2720, [
    to_next_group(text("I can see {{failed_count}} failed call(s) in your recent history. Tell me what you noticed and I'll help work out why."), "g_calls_next"),
])
group("g_calls_next", "Calls: next", 1560, 2200, [
    text("How can I help with your calls?"),
    choice("pick", [("🔍 Find out what went wrong", "g_ask_calls"), ("🎫 Report this to the team", "g_ticket_calls"), ("↩️ Main menu", "g_menu")]),
])

# ---------- 6. topics that go straight to the AI
def topic_entry(gid, title, y, topic_value, greeting, keep_extra=False):
    blocks = [set_custom("topic", f'"{topic_value}"')]
    if not keep_extra:
        blocks.append(set_empty("extra"))
    blocks.append(to_next_group(text(greeting), "g_ai", bid("ai_input")))
    group(gid, title, 2080, y, blocks)

topic_entry("g_ivr", "IVR", 0, "IVR phone menus", "I can help with IVR phone menus: building one, going live, your own recordings, test calls and pricing. What's going on?")
topic_entry("g_whatsapp", "WhatsApp", 260, "WhatsApp follow-ups", "I can help with WhatsApp follow-ups after calls: setting up, test sends and the sends log. What do you need?")
topic_entry("g_other", "Something else", 520, "General", "Sure. Tell me what's going on and I'll do my best.")
topic_entry("g_ask_billing", "Ask: billing", 780, "Billing and wallet", "Go ahead, ask me anything about billing. I can see your balance and top-ups.", keep_extra=True)
topic_entry("g_ask_numbers", "Ask: numbers", 1040, "Phone numbers and KYC", "Go ahead. I can see your numbers and identity check.", keep_extra=True)
topic_entry("g_ask_calls", "Ask: calls", 1300, "Call problems", "Go ahead. What did you notice about the call? I can see your recent calls.", keep_extra=True)

# ---------- 7. my support requests
group("g_tickets", "My requests", 1040, 3100, [
    http("tickets", mapping=[("text", "tickets_text"), ("open_count", "open_count")]),
    text("Your support requests:\n{{tickets_text}}"),
    choice("pick", [("🎫 New request", "g_handoff"), ("↩️ Main menu", "g_menu")]),
])

# ---------- 8. the AI conversation
group("g_ai", "Ask the assistant", 2600, 0, [
    text_input("user_msg", "Type your question, or “menu”…", name="ai_input"),
    # only an explicit request goes straight to the email form; everything else the assistant tries to solve itself
    cond(([c("user_msg", "Contains", w) for w in ("email support", "Email support", "contact support", "Contact support", "human", "Human", "real person", "Real person", "talk to someone", "Talk to someone", "customer care", "Customer care")], "OR", "g_handoff"),
         ([c("user_msg", "Equal to", w) for w in ("menu", "Menu", "MENU")], "OR", "g_menu"),
         ([c("user_msg", "Contains", w) for w in ("thank you", "Thank you", "thanks", "Thanks", "that's all", "solved", "Solved")], "OR", "g_feedback")),
    set_custom("turns", "Number({{turns}}) + 1"),
    cond(([c("turns", "Equal to", "4")], "OR", "g_hint")),  # a gentle, one-time reminder that email support exists
    http("kb", body='{\n  "question": "{{user_msg}}"\n}', mapping=[("kb", "kb")], timeout=15, name="kb_request"),
    set_empty("ai_reply"),
    set_custom("prompt", PROMPT_EXPR),
    http(None, url=args.ollama, body=OLLAMA_BODY, headers=[("Content-Type", "application/json")], timeout=90, mapping=[("message.content", "ai_reply")], name="ollama"),
    cond(([c("ai_reply", "Contains", "[[HANDOFF]]")], "OR", "g_confirm"), ([c("ai_reply", "Is empty")], "OR", "g_retry")),
    text("{{ai_reply}}"),
    set_custom("fails", "0"),
    to_next_group(set_custom("history", HISTORY_EXPR), "g_ai", bid("ai_input")),
])
group("g_hint", "Email support hint", 2600, 1100, [
    to_next_group(text("💡 Still not sorted? Type “email support” any time and I'll send this to our team with your account details."), "g_ai", bid("kb_request")),
])
# the assistant says this needs a person (a refund, deleting an account, a legal matter): ask first, never hand over silently
group("g_confirm", "Needs the team", 2600, 1500, [
    text("That's something I can't do from here, for example a refund, closing an account, or a legal or privacy request. I can email our team with your account details and this chat so they can take care of it. Shall I?"),
    choice("pick", [("✉️ Yes, email our team", "g_handoff"), ("↩️ No, keep chatting", ("g_ai", bid("ai_input")))]),
])
# the model did not answer: try once more before suggesting email
group("g_retry", "Retry", 2600, 1900, [
    set_custom("fails", "Number({{fails}}) + 1"),
    cond(([c("fails", "Greater than", "1")], "OR", "g_aidown")),
    to_next_group(text("Sorry, I hit a snag on my side. Could you ask that again?"), "g_ai", bid("ai_input")),
])
group("g_aidown", "Assistant unavailable", 2600, 2300, [
    text("I'm sorry, I'm still having trouble answering. I can email your question to our team instead, with your account details attached."),
    choice("pick", [("✉️ Yes, email our team", "g_handoff"), ("↩️ Try again", ("g_ai", bid("ai_input")))]),
])

# ---------- 9. hand-off to the team (files a real support request with the account and the chat attached)
group("g_handoff", "Email our team", 3120, 0, [
    text("No problem. I'll email our team your details and this chat, so you won't have to repeat anything."),
    text_input("issue", "In a sentence or two, what should they know?", name="issue_input", long=True),
    set_empty("ticket_id"),
    http("ticket", body='{\n  "topic": "{{topic}}",\n  "summary": "{{issue}}",\n  "transcript": "{{history}}"\n}', mapping=[("ticket_id", "ticket_id")], name="file_ticket"),
    cond(([c("ticket_id", "Is empty")], "OR", "g_ticketfail")),
    text("✅ Sent! Your reference is {{ticket_id}}. Our team will reply by email to {{user_email}}" + REPLY + ". You can check its status any time under “My support requests”."),
    choice("pick", [("↩️ Main menu", "g_menu"), ("👋 That's all", "g_end")]),
])
def ticket_entry(gid, title, y, topic_value, issue_text):
    group(gid, title, 2080, y, [set_custom("topic", f'"{topic_value}"'), set_custom("issue", f'"{issue_text}"'), set_empty("ticket_id"),
                                to_next_group(text("I'll email this to our team with your account details attached."), "g_handoff", bid("file_ticket"))])
ticket_entry("g_ticket_pay", "File: payment", 1560, "Billing", "A top-up did not complete or the wallet did not update. Please check my payments.")
ticket_entry("g_ticket_numbers", "File: numbers", 1820, "Phone numbers", "A phone number or identity check problem. Please check my numbers and KYC.")
ticket_entry("g_ticket_calls", "File: calls", 2080, "Call problems", "A call failed or did not sound right. Please check my recent calls.")
group("g_ticketfail", "Ticket failed", 3120, 1300, [
    to_next_group(text("I couldn't send that just now. Please email our support team from {{user_email}} and mention what happened. Sorry about that!"), "g_end"),
])

# ---------- 10. feedback and goodbye
group("g_feedback", "Feedback", 3640, 0, [
    text("Glad I could help! How was this chat?"),
    choice("pick", [("😀 Great", "g_end"), ("🙂 Okay", "g_end"), ("🙁 Not good", "g_sorry")]),
])
group("g_sorry", "Sorry", 3640, 1000, [
    text("I'm sorry I couldn't sort it out. Would you like me to email our team about it, so someone can look into it?"),
    choice("pick", [("✉️ Yes, email our team", "g_handoff"), ("No thanks", "g_end")]),
])
group("g_end", "Goodbye", 3640, 520, [
    text("Thanks, {{first_name}}! I'm here whenever you need me 👋"),
])

# the file-a-request flow can start from the middle (after the question is already answered)
# so give the "file the ticket" request block a stable name the entry groups can jump to
# (the block is the one built with name="file_ticket"; entry groups jump to it directly)

# ------------------------------------------------------------------ assemble
groups_out = []
for gid, (title, x, y, blocks) in G.items():
    groups_out.append({"id": gid, "title": title, "graphCoordinates": {"x": x, "y": y}, "blocks": blocks})

start_edge = edge({"eventId": "ev_start"}, "g_start")
theme = {}
if os.path.exists(args.css):
    theme["customCss"] = open(args.css, encoding="utf-8").read()
doc = {
    "version": "6", "id": "swarvo-support-pro", "name": "Swarvo support assistant",
    "events": [{"id": "ev_start", "type": "start", "graphCoordinates": {"x": -420, "y": 0}, "outgoingEdgeId": start_edge}],
    "groups": groups_out, "edges": edges, "variables": variables, "theme": theme, "selectedThemeTemplateId": None, "settings": {},
    "createdAt": "2026-12-01T00:00:00.000Z", "updatedAt": "2026-12-01T00:00:00.000Z",
    "icon": None, "folderId": None, "publicId": None, "customDomain": None, "workspaceId": "import",
    "resultsTablePreferences": None, "isArchived": False, "isClosed": False, "whatsAppCredentialsId": None, "riskLevel": None, "spaceId": None,
}

# ------------------------------------------------------------------ checks against the rules read from Typebot's source
REQUIRED = ["version", "id", "name", "events", "groups", "edges", "variables", "theme", "selectedThemeTemplateId", "settings", "createdAt", "updatedAt", "icon", "folderId", "publicId",
            "customDomain", "workspaceId", "resultsTablePreferences", "isArchived", "isClosed", "whatsAppCredentialsId", "riskLevel", "spaceId"]
OPS = {"Equal to", "Not equal", "Contains", "Does not contain", "Greater than", "Greater or equal to", "Less than", "Less or equal to", "Is set", "Is empty", "Starts with", "Ends with", "Matches regex", "Does not match regex"}
TYPES = {"text", "text input", "email input", "choice input", "Set variable", "Condition", "Webhook", "Redirect", "Wait"}
SET_TYPES = {"Custom", "Empty", "Append value(s)"}
problems = []
for k in REQUIRED:
    if k not in doc: problems.append(f"missing {k}")
ids = set()
def seen(i, what):
    if i in ids: problems.append(f"duplicate id {i} ({what})")
    ids.add(i)
var_ids = {v["id"] for v in variables}
blocks = {}
gids = {g["id"] for g in doc["groups"]}
for g in doc["groups"]:
    seen(g["id"], "group")
    if not g["blocks"]: problems.append(f"group {g['id']} is empty")
    for b in g["blocks"]:
        seen(b["id"], "block"); blocks[b["id"]] = (g["id"], b)
        if b["type"] not in TYPES: problems.append(f"unknown block type {b['type']}")
        o = b.get("options") or {}
        for key in ("variableId", "dialogueVariableId"):
            if o.get(key) and o[key] not in var_ids: problems.append(f"{b['id']}: unknown variable {o[key]}")
        if b["type"] == "Set variable" and o.get("type") not in SET_TYPES: problems.append(f"{b['id']}: set variable type {o.get('type')}")
        for it in b.get("items", []):
            seen(it["id"], "item")
            if b["type"] == "choice input" and not isinstance(it.get("content"), str): problems.append(f"{b['id']}: a button needs its label as text")
            for cm in ((it.get("content") or {}).get("comparisons", []) if b["type"] == "Condition" else []):
                if cm["comparisonOperator"] not in OPS: problems.append(f"bad operator {cm['comparisonOperator']}")
                if cm["variableId"] not in var_ids: problems.append(f"{b['id']}: comparison uses unknown variable")
        if b["type"] == "Webhook":
            w = o["webhook"]
            if not w["url"].startswith(("https://", "http://")): problems.append(f"{b['id']}: bad url {w['url']}")
            try:
                json.loads(w["body"].replace("{{prompt}}", "x").replace("{{user_msg}}", "x").replace("{{issue}}", "x").replace("{{topic}}", "x").replace("{{history}}", "x"))
            except Exception as e:
                problems.append(f"{b['id']}: request body is not valid JSON: {e}")
            for m in o["responseVariableMapping"]:
                if m["variableId"] not in var_ids: problems.append(f"{b['id']}: response maps to unknown variable")
                if not m["bodyPath"].startswith("data."): problems.append(f"{b['id']}: response path {m['bodyPath']} must start with data.")
        if b["type"] == "choice input" and not b["items"]: problems.append(f"{b['id']}: buttons without items")
edge_ids = {e["id"] for e in edges}
for e in edges:
    seen(e["id"], "edge")
    f, t = e["from"], e["to"]
    if "blockId" in f and f["blockId"] not in blocks: problems.append(f"edge {e['id']} from unknown block")
    if "itemId" in f and f["itemId"] not in ids: problems.append(f"edge {e['id']} from unknown item")
    if t["groupId"] not in gids: problems.append(f"edge {e['id']} to unknown group {t['groupId']}")
    if t.get("blockId") and (t["blockId"] not in blocks or blocks[t["blockId"]][0] != t["groupId"]): problems.append(f"edge {e['id']} to a block that is not in group {t['groupId']}")
referenced = {doc["events"][0]["outgoingEdgeId"]} | {b["outgoingEdgeId"] for _, b in blocks.values() if "outgoingEdgeId" in b} | {it["outgoingEdgeId"] for _, b in blocks.values() for it in b.get("items", []) if "outgoingEdgeId" in it}
if referenced != edge_ids: problems.append(f"edges and outgoingEdgeIds do not match: {sorted(referenced ^ edge_ids)}")
# every group must be reachable from the start
reach, todo = set(), [e["to"]["groupId"] for e in edges if "eventId" in e["from"]]
bygroup = {}
for e in edges:
    if "blockId" in e["from"]: bygroup.setdefault(blocks[e["from"]["blockId"]][0], []).append(e["to"]["groupId"])
while todo:
    g = todo.pop()
    if g in reach: continue
    reach.add(g); todo += bygroup.get(g, [])
for g in gids - reach: problems.append(f"group {g} can never be reached")
if problems:
    print("PROBLEMS:", *problems, sep="\n  "); sys.exit(1)
os.makedirs(os.path.dirname(args.out), exist_ok=True)
with open(args.out, "w", encoding="utf-8") as f:
    json.dump(doc, f, ensure_ascii=False, indent=2)
print("ok:", len(groups_out), "groups,", len(blocks), "blocks,", len(edges), "edges,", len(variables), "variables ->", args.out)
