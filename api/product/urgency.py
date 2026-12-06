"""What the caller said they need: is it urgent, do they want a WhatsApp message, do they want a call back.

Plain word matching on the caller's own words (English, Hindi and Hinglish). No model, so it is instant, free and never wrong in a surprising way:
a tag appears only when the caller really said one of these words. Pure functions, no database.
"""

from __future__ import annotations

import re

TAGS = ("urgent", "whatsapp", "callback")

_RULES: dict[str, re.Pattern[str]] = {
    "urgent": re.compile(
        r"\b(urgent(ly)?|emergency|asap|immediately|right away|right now|as soon as possible|critical|life or death|accident|hospital|ambulance|"
        r"jaldi|turant|turat|zaruri|zaroori|abhi chahiye|bahut zaroori|bohot zaroori)\b|"
        r"(अर्जेंट|जरूरी|ज़रूरी|तुरंत|जल्दी|इमरजेंसी|आपातकाल)",
        re.I,
    ),
    "whatsapp": re.compile(r"\b(whats\s?app|watsapp|whatsap|whtsapp|wa\.me)\b|(व्हाट्सएप|व्हाट्सऐप|वॉट्सऐप|वाट्सएप|वट्सएप)", re.I),
    "callback": re.compile(
        r"\b(call (me )?back|ring (me )?back|phone (me )?back|call me later|please call me|give me a call|"
        r"wapas call|vapas call|call karna|call kar dena|mujhe call|phone karna|phone kar dena)\b|(वापस कॉल|कॉल बैक|कॉल करना|फोन करना)",
        re.I,
    ),
}

LABELS = {"urgent": "Urgent", "whatsapp": "WhatsApp", "callback": "Call back"}


def detect(texts: list[str]) -> list[str]:
    """Tags for the caller's lines, in a fixed order."""
    blob = " \n ".join(t for t in texts if t)
    return [tag for tag in TAGS if _RULES[tag].search(blob)]


def detect_from_turns(turns: list[dict] | None) -> list[str]:
    """Same, from transcript turns (only what the caller said counts, never what the AI said)."""
    return detect([str(t.get("text") or "") for t in (turns or []) if t.get("who") == "caller"])


def caller_said(turns: list[dict] | None, limit: int = 140) -> str:
    """The caller's own words, for a notification body."""
    text = " ".join(str(t.get("text") or "").strip() for t in (turns or []) if t.get("who") == "caller").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
