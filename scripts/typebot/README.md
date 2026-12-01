# Swarvo support assistant (Typebot)

A support chat that knows who it is talking to. It can look at the customer's own wallet, phone numbers, identity check (KYC), calls and support requests,
answers questions from the help articles, and, only when it truly cannot solve something, emails the team a support request with the account and the chat attached. There is no live team: every hand-off is an email, and the customer gets a confirmation email too.

| File | What it is |
|---|---|
| `swarvo-support-bot.json` | The Typebot flow. Import this. |
| `build_support_bot.py` | Rebuilds the JSON (and checks it) with your own server URLs and model. |
| `chat.css` | The look: header, bubbles, button rows, and the message box pinned to the bottom. It is copied into the JSON's theme. |

## Set it up

1. **Deploy the platform.** The assistant needs the new support API and a database migration:
   `cd ~/dograh && git pull && ~/deploy.sh api && ~/deploy.sh vocalis`
2. **Import the flow.** In Typebot: *Create a typebot* → *Import a file* → choose `swarvo-support-bot.json`.
3. **Point it at your servers** if they differ from the defaults, by rebuilding the file:
   `python scripts/typebot/build_support_bot.py --api https://app.swarvoai.com --ollama http://ollama:11434/api/chat --model llama3.2:1b`
   - `--api` is where the Swarvo API lives (Typebot's server calls it, so it must be reachable from there).
   - `--ollama` and `--model` are your own model. A 3B model such as `llama3.2:3b` follows the rules and Hinglish much better than 1B, if your server can run it.
4. **Publish** the typebot, then find its public id: in Typebot click **Share**; the link looks like `https://bot.swarvoai.com/<public-id>`, and the public id is the last part (you can edit it there). On the server that builds the web app, add it to the `.env` next to `docker-compose.yaml`:
   `SUPPORT_BOT_ID=<public-id>` (and `SUPPORT_BOT_HOST=https://bot.swarvoai.com` only if your Typebot lives somewhere else). Then rebuild: `~/deploy.sh vocalis`. Left empty, the web app uses its built-in default bot.
5. **Email.** Every request is emailed to `PRODUCT_SUPPORT_EMAIL` (if unset, to the platform owner's address from `PRODUCT_ADMIN_EMAILS`), and the customer gets a confirmation. This needs the platform's email settings (`PRODUCT_SMTP_HOST`, `PRODUCT_SMTP_PORT`, `PRODUCT_SMTP_USER`, `PRODUCT_SMTP_PASSWORD`, `PRODUCT_EMAIL_FROM`). Without them nothing is lost: requests are saved and appear in Admin → Support requests, but no email goes out.
6. **Optional:** promise a reply time with `--reply-time "one business day"` when you rebuild the file. Left empty, the bot promises nothing.

## When it hands over (rarely)

The assistant tries to solve everything itself. It offers email only: when the customer types "email support" (or "human"), after the assistant answers that it needs the team (a refund, closing an account, a legal or privacy request) and the customer says yes, after two model failures in a row, or when a customer rates a chat "Not good" and says yes. After four questions it mentions once that "email support" exists. It never sends anything without the customer's yes.

## How it knows who is chatting

The web app asks `POST /product/support/token` (signed in) and passes the result to the chat as the variable `support_token`. The flow sends it as
`Authorization: Bearer …` to `/api/v1/support-bot/*`. A token names one person in one workspace, lasts three hours, and can only **read** that account's summary and
**file support requests**. It cannot spend money, change settings or see another workspace. The API addresses are fixed inside the flow (not variables), so a customer
cannot redirect them.

## What you do with a request

You get an email with the customer's address, account summary and chat. Reply to the customer from your mail, or open **Admin → Support requests**. Each request shows the account summary and the chat. Replying emails the customer and lets the assistant tell them what you said
(under *My support requests*). `GET/PATCH /product/admin/support` does the same from code.

## If every answer fails ("I can't see your account", empty billing, "trouble answering")

Open the HTTP Request block in Typebot, press *Test the request*, and read the result. Typical causes:

- **A response path without `data.`**: Typebot reads paths as JavaScript with the body in `data` (for example `data.summary`, `data.message.content`). The file already does this.
- **Typebot blocks private addresses**: its server refuses requests that resolve to internal IPs (10.x, 172.16-31.x, 192.168.x, localhost) unless the host is listed in the `SSRF_ALLOWED_HOSTS` environment variable. Docker names like `ollama` usually resolve to a 172.x address. Add `SSRF_ALLOWED_HOSTS=ollama` (or your host name) to the Typebot server and restart it.
- **Timeouts**: Typebot may cap a request at 10 seconds unless `CHAT_API_TIMEOUT` is set on its server. A model on a CPU can need longer; the model call asks for 90 seconds.
- **The model name**: `llama3.2:1b` must already be pulled (`ollama list`).

## If the assistant says it can't see the account

The chat session's token expired or could not be fetched. Refresh the page. If it keeps happening, check that `/api/v1/product/support/token` answers for a signed-in user.

## Tests

`api/tests/product/test_support_bot.py` covers the API (tokens, account data, tickets, admin). `api/tests/product/test_support_flow.py` runs this exact JSON file against the API
with a small Typebot-style interpreter and a stub model, through scripted conversations: billing, KYC, calls, hand-offs, a model that is down, and an expired token.
If you change the file or an endpoint and the two disagree, these fail. Both need Node for the flow test.
