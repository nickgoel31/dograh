"""Recordings for Swarvo IVR: a person records or uploads their own voice and a step plays it instead of the voice reading text.

The browser turns whatever it was given (a microphone take, an mp3, an m4a) into a plain mono WAV before sending, so the platform stores and serves one
format. Here we check it really is a WAV of a sensible length and size, and keep every recording in the workspace that made it.
"""

from __future__ import annotations

import io
import wave

MAX_BYTES = 4_500_000  # about two minutes of 16 kHz mono speech
MAX_SECONDS = 120
MAX_PER_WORKSPACE = 60


class BadAudio(ValueError):
    pass


def inspect(data: bytes) -> float:
    """Check a WAV and return its length in seconds. Raises BadAudio with a plain message for anything unusable."""
    if len(data) > MAX_BYTES:
        raise BadAudio("That recording is too long. Keep each one under two minutes.")
    if len(data) < 64 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise BadAudio("We couldn't read that audio. Try recording it again, or choose an mp3 or wav file.")
    try:
        with wave.open(io.BytesIO(data)) as w:
            rate, frames, width, chans = w.getframerate(), w.getnframes(), w.getsampwidth(), w.getnchannels()
    except (wave.Error, EOFError):
        raise BadAudio("We couldn't read that audio. Try recording it again, or choose an mp3 or wav file.")
    if rate < 4000 or rate > 48000 or width not in (1, 2) or chans not in (1, 2):
        raise BadAudio("That audio format isn't supported. Try recording it again.")
    seconds = frames / float(rate)
    if seconds < 0.3:
        raise BadAudio("That recording is empty. Try again.")
    if seconds > MAX_SECONDS + 1:
        raise BadAudio("That recording is too long. Keep each one under two minutes.")
    return round(seconds, 2)


def ids_in(flow: dict | None) -> set[str]:
    """Every recording a menu plays."""
    return {n["audio"] for n in ((flow or {}).get("nodes") or {}).values() if isinstance(n, dict) and n.get("audio")}


def keep_known(flow: dict, known: set[str]) -> dict:
    """Drop a recording id the workspace does not own (so a menu can never play somebody else's recording)."""
    for n in flow["nodes"].values():
        if n.get("audio") and n["audio"] not in known:
            n["audio"] = None
    return flow
