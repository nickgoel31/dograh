"""The IVR simulator's voice: the same Amazon Polly voice the phone network speaks with on a real call.

Real calls keep using Plivo's <Speak> (no extra charge). Only the free simulator asks Polly, once per sentence, and the audio is kept in the
database, so trying a menu again, or another customer trying the same words, costs nothing. Needs AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY
for a user allowed only polly:SynthesizeSpeech; without them the simulator shows the words as text.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from api.db.product_models import ProductIvrSpeechModel

log = logging.getLogger(__name__)
MAX_CHARS = 600


def key_of(voice: str, language: str, text: str, speed: int = 100, volume: int = 0) -> str:
    style = f"|{speed}|{volume}" if (speed, volume) != (100, 0) else ""
    return hashlib.sha256(f"{voice}|{language}|{text}{style}".encode()).hexdigest()


def available() -> bool:
    return bool(os.getenv("AWS_ACCESS_KEY_ID") and os.getenv("AWS_SECRET_ACCESS_KEY"))


def _polly(voice_name: str, language: str, text: str, speed: int = 100, volume: int = 0) -> bytes | None:
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError

    from xml.sax.saxutils import escape

    client = boto3.client("polly", region_name=os.getenv("AWS_POLLY_REGION", "us-east-1"))
    from api.product.ivr_engine import prosody

    pro = prosody(speed, volume)
    kind, body = ("ssml", f"<speak>{pro}{escape(text)}</prosody></speak>") if pro else ("text", text)
    for engine in ("standard", "neural"):  # the phone network uses the standard voice when there is one
        try:
            r = client.synthesize_speech(Text=body, TextType=kind, VoiceId=voice_name, LanguageCode=language, Engine=engine, OutputFormat="mp3", SampleRate="22050")
            return r["AudioStream"].read()
        except (ClientError, BotoCoreError) as e:
            last = e
    log.warning("ivr preview: Polly failed for %s/%s: %s", voice_name, language, last)
    return None


async def speech(session, voice: str, language: str, text: str, make=None, speed: int = 100, volume: int = 0) -> bytes | None:
    """MP3 of the sentence in this voice: from the store if made before, otherwise made once by Polly and stored. None when it can't be made."""
    text = (text or "").strip()[:MAX_CHARS]
    if not text or not voice.startswith("Polly."):
        return None
    k = key_of(voice, language, text, speed, volume)
    have = await session.scalar(select(ProductIvrSpeechModel.data).where(ProductIvrSpeechModel.key == k))
    if have is not None:
        return have
    if make is None:
        if not available():
            return None
        make = _polly
    audio = await asyncio.to_thread(make, voice.split(".", 1)[1], language, text, speed, volume) if make is _polly else await asyncio.to_thread(make, voice.split(".", 1)[1], language, text)
    if not audio:
        return None
    session.add(ProductIvrSpeechModel(key=k, voice=voice, language=language, text=text, data=audio))
    try:
        await session.commit()
    except IntegrityError:  # stored by someone else a moment ago
        await session.rollback()
    return audio
