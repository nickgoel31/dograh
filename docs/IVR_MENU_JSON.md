# Swarvo IVR menu: JSON import format

Give this file to your AI. It can then write menu files you upload with **Import JSON** on the Menus (IVR) page.
Import creates every menu as a **Draft**. You check it in the simulator, then press **Go live**.

## 1. File shape

One menu:

```json
{ "name": "Clinic main line", "flow": { "start": "hours", "nodes": { } }, "settings": { } }
```

Several menus in one file (max 25):

```json
{ "menus": [ { "name": "...", "flow": {}, "settings": {} }, { "name": "...", "flow": {}, "settings": {} } ] }
```

A plain array of menus, or a bare `{ "start": "...", "nodes": { } }` flow, is also accepted.
`settings` is optional. Files made with **Export JSON** import back as they are.

## 2. Steps (`flow.nodes`)

`nodes` is an object. The key is the step id: letters, numbers, `-` and `_`, 1-24 characters, max **60 steps**.
`start` is the id of the first step (if wrong, the first step in the file is used).
Every step has `type` and an optional `label` (max 60 characters, shown in the builder).
Links (`next`, `open`, `closed`, `on_fail`, option and keyword targets) are step ids. A link to an id that doesn't exist is dropped.

Sentences are max **600 characters**. `{{name}}` placeholders are filled in at call time (see section 4).

| type | fields | notes |
|---|---|---|
| `menu` | `say` (required), `options`, `keywords`, `retries`, `invalid`, `on_fail`, `agent_id`, `speech` | Needs at least one option, keyword, or `agent_id`. |
| `say` | `say` (required), `next` | Speaks, then goes to `next`. No `next` = call ends. |
| `hours` | `open`, `closed` | No speech. Picks by the menu's business hours. **Both are required to go live.** |
| `collect` | `say` (required), `digits`, `var`, `next` | Caller types digits. |
| `transfer` | `number` (required), `say`, `fail_say`, `on_fail` | Rings another phone. |
| `voicemail` | `say`, `seconds`, `next` | Records a message. |
| `agent` | `agent_id` (required), `say` | Hands the call to an AI voice agent. |
| `hangup` | `say` | Says goodbye and ends the call. |

### `menu`
- `options`: `{ "1": "sales", "2": "support", "0": "front" }`. Keys are one of `0-9`, `*`, `#`. Value is a step id.
- `keywords`: `{ "price, pricing, cost": "sales" }`. Words the caller can say instead of pressing a key. Lowercased, max 120 characters per group. Needs `speech` on (it is on by default when keywords exist).
- `retries`: 0-5, default 2. How many times to repeat when the caller presses nothing or something wrong.
- `invalid`: max 200 characters, what to say on a wrong key. Default: "Sorry, I didn't get that."
- `on_fail`: step id to go to after the retries run out. If missing, the call ends.
- `agent_id`: id of an AI voice agent that catches anything the menu doesn't match (max 40). Make sure it exists in the account, because the file can't check it.
- `speech`: true/false. Lets the caller speak as well as press keys.

### `collect`
- `digits`: 1-20, default 4.
- `var`: lowercase letters, numbers, `_`, max 24, default `code`. Later sentences can use `{{var}}`. Digits are read one by one.

### `transfer`
- `number`: international format with country code, e.g. `+919876543210`. Spaces, `()` and `-` are ignored.
- `say`: said before ringing. `fail_say`: max 300 characters, said if nobody answers. `on_fail`: step to go to then.

### `voicemail`
- `seconds`: 10-180, default 60.

### `audio` (recordings)
Any speaking step may have `"audio": "rec_xxxxxxxx"`. That is a recording that already exists in the account.
**Don't put this in generated files**: unknown recording ids are removed on import, so the sentence in `say` is used instead.

## 3. Settings (`settings`, all optional)

| key | values |
|---|---|
| `voice` | One of: `Polly.Aditi`, `Polly.Kajal`, `Polly.Raveena`, `Polly.Joanna`, `Polly.Salli`, `Polly.Kendra`, `Polly.Kimberly`, `Polly.Ivy`, `Polly.Matthew`, `Polly.Joey`, `Polly.Justin`, `Polly.Amy`, `Polly.Emma`, `Polly.Brian`, `Polly.Nicole`, `Polly.Russell`. Default `Polly.Aditi`. |
| `language` | `en-IN` (default), `hi-IN`, `en-US`, `en-GB`, `en-AU`. **Hindi needs `Polly.Aditi` or `Polly.Kajal`.** If the voice can't speak the language, a voice that can is used. |
| `speed` | Whole number 70-130 (percent), default `100`. Lower is slower speech. |
| `volume` | Whole number -6 to 6 (dB), default `0`. |
| `pulse` | `60` (default) or `30`: how call minutes are billed. |
| `max_seconds` | `null` (no limit) or a whole number 10-14400. The call is cut after this long. |
| `hours` | See below, or `null`. |
| `paused_message` | Max 200 characters. Said when the menu is paused. |

`hours`:

```json
{ "enabled": true, "tz": "Asia/Kolkata",
  "windows": [ { "days": [0,1,2,3,4], "start": "09:00", "end": "18:00" } ],
  "closed_message": "We are closed right now." }
```

`days`: 0 = Monday ... 6 = Sunday. `start` must be before `end` (24-hour `HH:MM`). `tz` is an IANA zone. If `enabled` is true there must be at least one window.

**Not imported on purpose:** `outbound_number` and `ab` (A/B test). Pick the outgoing number and set up A/B tests in the app after importing.

## 4. Placeholders

`{{name}}` in a sentence is replaced at call time. Available:
- Any `collect` step's `var` (for example `{{code}}`), after the caller has typed it.
- In **menu campaigns**, every column of the contact list (for example `{{name}}`, `{{amount}}`).

If a value isn't known the placeholder is left empty.

## 5. Rules to go live

Import always works as a draft if the file is valid. **Go live** is refused if:
- a step can never be reached from `start`, or
- an `hours` step is missing `open` or `closed`.

Other limits: max 25 menus per file, 60 steps per menu, 25 steps in a row without waiting for the caller.

## 6. Full example

```json
{
  "name": "Clinic main line",
  "settings": {
    "voice": "Polly.Aditi",
    "language": "en-IN",
    "pulse": 60,
    "max_seconds": 600,
    "hours": {
      "enabled": true,
      "tz": "Asia/Kolkata",
      "windows": [{ "days": [0, 1, 2, 3, 4, 5], "start": "09:00", "end": "19:00" }],
      "closed_message": "Our clinic is closed. Please leave a message."
    },
    "paused_message": "Sorry, this line isn't taking calls right now."
  },
  "flow": {
    "start": "hours",
    "nodes": {
      "hours": { "type": "hours", "label": "Open?", "open": "main", "closed": "vm" },
      "main": {
        "type": "menu",
        "label": "Main menu",
        "say": "Welcome to City Clinic. Press 1 to book an appointment, 2 for lab reports, 3 to talk to reception, or 9 to hear this again.",
        "options": { "1": "book", "2": "report", "3": "desk", "9": "main" },
        "keywords": { "appointment, book, booking": "book", "report, reports, lab": "report" },
        "retries": 2,
        "invalid": "Sorry, I didn't get that.",
        "on_fail": "desk",
        "agent_id": "",
        "speech": true
      },
      "book": { "type": "agent", "label": "AI booking", "say": "One moment, connecting you to our booking assistant.", "agent_id": "REPLACE_WITH_AGENT_ID" },
      "report": { "type": "collect", "label": "Report number", "say": "Please type your 6 digit report number, then wait.", "digits": 6, "var": "reportno", "next": "report_say" },
      "report_say": { "type": "say", "say": "You entered {{reportno}}. Your report will be sent on WhatsApp within the hour.", "next": "bye" },
      "desk": { "type": "transfer", "label": "Reception", "say": "Connecting you to reception.", "number": "+919876543210", "fail_say": "Nobody is free right now.", "on_fail": "vm" },
      "vm": { "type": "voicemail", "label": "Leave a message", "say": "Please leave your name and number after the beep.", "seconds": 60, "next": "bye" },
      "bye": { "type": "hangup", "say": "Thank you for calling City Clinic. Goodbye." }
    }
  }
}
```

## 7. Tips for the AI writing the file

- Keep sentences short and spoken. No emojis or symbols. Write digits as words if they must be read aloud.
- Every step must be reachable from `start`, and every menu needs an `on_fail` so callers aren't dropped.
- For Hindi, set `language: "hi-IN"` with `Polly.Aditi` or `Polly.Kajal`, and write the sentences in Devanagari or romanised Hindi.
- Don't invent `agent_id` values: use a placeholder and set the real agent in the builder (the `agent` step and `agent_id` on menus must have one, so import with a placeholder and change it, or use a `transfer` step instead).
- Never include `audio`, `outbound_number`, or `ab`.

## 8. Not supported yet (ideas, don't use in files)

- Per-step retries for `collect` (re-ask when too few digits).
- Condition steps (branch on a typed value or a campaign column).
- Language-choice step (press 1 for English, 2 for Hindi, switching voice mid-call).
- Callback request step (save the caller's number and notify the team).
- Send-SMS / WhatsApp step (a payment link, directions).
- Webhook step (look up an order status from your own system and speak the result).
- Time-of-day or day-of-week routing beyond the single business-hours schedule.
- Whole-call recording (not offered because the carrier charges extra).
