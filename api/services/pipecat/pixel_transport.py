"""Runs one conversation of a Swarvo Pixel (an ESP32 voice device) on the platform's normal agent pipeline.

The device keeps ONE WebSocket open for good and holds many conversations over it. So the pipeline never talks to the real socket: it gets a
``PixelSocket`` (a stand-in that the device handler feeds with the microphone audio and that sends audio and control messages back), and closing
it only ends the conversation, never the connection.

Wire format (see the Pixel guide): microphone audio in, and speech audio out, are raw 16 kHz 16-bit mono PCM in binary messages. Control messages are
small JSON texts. Everything else (listening, thinking, the AI model, the voice, knowledge, tools, recording, billing) is the same pipeline that
runs browser and phone calls.
"""

from __future__ import annotations

import asyncio
import json
import os
import time

from loguru import logger
from starlette.websockets import WebSocketState

from api.db import db_client
from api.services.pipecat.audio_config import AudioConfig
from pipecat.frames.frames import CancelFrame, EndFrame, Frame, InputAudioRawFrame, InterruptionFrame, OutputAudioRawFrame
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport

RATE = 16000
MAX_CHUNK = 4096  # the device drops larger audio messages
END_SESSION = json.dumps({"type": "end_session"})


class PixelSocket:
    """The slice of a FastAPI WebSocket that the pipecat transport uses, over the device's real (shared) socket."""

    def __init__(self, real, *, queue_limit: int = 800):
        self._real = real
        self._in: asyncio.Queue = asyncio.Queue(maxsize=queue_limit)  # ~16 s of 20 ms packets: a stalled pipeline cannot grow without limit
        self.headers: dict = {}
        self._closed = False
        self.timings = ReplyTimings()  # filled in by the transport and the conversation, written to the log once per reply

    # --- what the transport reads
    @property
    def client_state(self):
        return WebSocketState.DISCONNECTED if self._closed else WebSocketState.CONNECTED

    application_state = client_state

    async def receive(self) -> dict:
        item = await self._in.get()
        if item is None:
            return {"type": "websocket.disconnect", "code": 1000}
        if isinstance(item, bytes):
            return {"type": "websocket.receive", "bytes": item}
        return {"type": "websocket.receive", "text": item}

    # --- what the transport writes
    async def send_bytes(self, data: bytes) -> None:
        if not self._closed:
            await self._real.send_bytes(data)

    async def send_text(self, data: str) -> None:
        if not self._closed:
            await self._real.send_text(data)

    async def close(self, code: int = 1000, reason: str | None = None) -> None:
        self._closed = True  # the conversation is over; the device's connection stays open

    # --- what the device handler feeds in
    def feed_audio(self, pcm: bytes) -> None:
        try:
            self._in.put_nowait(pcm)
        except asyncio.QueueFull:
            pass  # drop rather than lag behind

    def feed_interrupt(self) -> None:
        try:
            self._in.put_nowait("interrupt")
        except asyncio.QueueFull:
            pass

    def finish(self) -> None:
        """Tell the pipeline the caller is gone: it wraps up the call (recording, summary, billing numbers) the normal way."""
        try:
            self._in.put_nowait(None)
        except asyncio.QueueFull:
            self._in.get_nowait()
            self._in.put_nowait(None)


class PixelFrameSerializer(FrameSerializer):
    """Binary PCM in and out; the pipeline's end becomes {"type":"end_session"}; a text "interrupt" becomes an interruption."""

    async def serialize(self, frame: Frame) -> str | bytes | None:
        if isinstance(frame, OutputAudioRawFrame):
            audio = frame.audio
            return audio[: len(audio) // 2 * 2] if audio else None
        if isinstance(frame, (EndFrame, CancelFrame)):
            return END_SESSION
        return None

    async def deserialize(self, data: str | bytes) -> Frame | None:
        if isinstance(data, (bytes, bytearray)):
            if len(data) < 2 or len(data) % 2:
                return None  # the device's rule: odd-sized audio is dropped
            return InputAudioRawFrame(audio=bytes(data), sample_rate=RATE, num_channels=1)
        if data == "interrupt":
            return InterruptionFrame()
        return None


def _ms(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.getenv(name, default))) / 1000.0
    except ValueError:
        return default / 1000.0


LEAD_SECONDS = _ms("PRODUCT_PIXEL_LEAD_MS", 350)  # audio kept ahead of what the device has played: sent at once at the start of a reply, then held at this
PREBUFFER_SECONDS = _ms("PRODUCT_PIXEL_PREBUFFER_MS", 500)  # the first byte of a reply waits until this much speech is ready (a slow voice provider)
PREBUFFER_WAIT_SECONDS = _ms("PRODUCT_PIXEL_PREBUFFER_WAIT_MS", 800)  # ...but never longer than this
SLOW_GAP_SECONDS = 0.25  # a gap between two sends longer than this is worth a warning
LOOP_LAG_WARN_SECONDS = 0.25  # the server did nothing else for this long: something blocked the event loop


class AudioPacer:
    """Keeps the device's buffer about ``lead`` seconds ahead of what it has played: the first ``lead`` of a reply goes out at once, the rest at the
    speed of playback, so audio is never sent in one burst followed by silence. If the device has played everything it was given, the next
    chunk starts a new lead."""

    def __init__(self, lead: float):
        self.lead = lead
        self.reset()

    def reset(self) -> None:
        self.t0: float | None = None  # when the device started playing this stretch of audio
        self.sent = 0.0  # seconds of audio given to the device since then

    def starting(self, now: float) -> bool:
        """True when the device has nothing left to play: a new reply, or it ran dry."""
        return self.t0 is None or now - self.t0 >= self.sent

    def begin(self, now: float) -> None:
        if self.starting(now):
            self.t0, self.sent = now, 0.0

    def after_send(self, now: float, seconds: float) -> float:
        """Seconds to wait before the next chunk so the device is not given more than ``lead`` of audio ahead of its playback."""
        self.sent += seconds
        ahead = self.sent - (now - (self.t0 if self.t0 is not None else now))
        return max(0.0, ahead - self.lead)


class ReplyTimings:
    """What happened to each reply, for the server log: the trigger (touch or the end of the person's turn), when the model and the voice answered,
    when the first audio went out, and how even the sending was."""

    def __init__(self):
        self.label = "pixel"
        self.others = lambda: (0, 0)  # (devices connected to this server, conversations running)
        self.loop_lag_max = 0.0
        self.trigger: str | None = None
        self.trigger_at = 0.0
        self.llm_ttfb: float | None = None
        self._clear()

    def _clear(self) -> None:
        self.arrived_at: float | None = None  # the first speech chunk reached the transport (the voice's first byte)
        self.first_sent_at: float | None = None
        self.last_before = 0.0
        self.chunks = 0
        self.audio_s = 0.0
        self.max_gap = 0.0
        self.gap_sum = 0.0
        self.slow_gaps = 0
        self.max_send = 0.0
        self.held = 0.0  # seconds the first byte was held to build a buffer
        self.underruns = 0
        self.wall0 = time.monotonic()
        self.cpu0 = time.process_time()
        self.loop_lag_max = 0.0

    def mark_trigger(self, what: str) -> None:
        self.trigger, self.trigger_at = what, time.monotonic()

    def set_llm_ttfb(self, seconds: float) -> None:
        self.llm_ttfb = seconds

    def audio_arrived(self, now: float) -> None:
        if self.arrived_at is None:
            self.arrived_at = now

    def sent(self, before: float, took: float, seconds: float) -> None:
        if self.first_sent_at is None:
            self.first_sent_at = before
        else:
            gap = before - self.last_before
            self.gap_sum += gap
            self.max_gap = max(self.max_gap, gap)
            if gap > SLOW_GAP_SECONDS:
                self.slow_gaps += 1
        self.last_before = before
        self.max_send = max(self.max_send, took)
        self.chunks += 1
        self.audio_s += seconds

    def flush(self, why: str = "done") -> None:
        """Write the line for the reply that just ended, then start counting the next one."""
        if self.chunks == 0:
            self._clear()
            return
        rel = lambda t: f"{(t - self.trigger_at):.2f}s" if (t is not None and self.trigger) else "?"  # noqa: E731
        wall = max(time.monotonic() - self.wall0, 1e-3)
        cpu = (time.process_time() - self.cpu0) / wall * 100
        live, running = self.others()
        avg = (self.gap_sum / (self.chunks - 1) * 1000) if self.chunks > 1 else 0.0
        line = (f"[{self.label}] reply after {self.trigger or 'start'}: model first token {self.llm_ttfb:.2f}s, " if self.llm_ttfb is not None else f"[{self.label}] reply after {self.trigger or 'start'}: model first token ?, ")
        line += (f"voice first byte at {rel(self.arrived_at)}, first audio sent at {rel(self.first_sent_at)} (held {self.held:.2f}s to build a buffer) | "
                 f"{self.chunks} chunks, {self.audio_s:.1f}s of speech, average gap {avg:.0f} ms, largest gap {self.max_gap * 1000:.0f} ms, "
                 f"gaps over {int(SLOW_GAP_SECONDS * 1000)} ms: {self.slow_gaps}, slowest send {self.max_send * 1000:.0f} ms, ran dry: {self.underruns} | "
                 f"server: loop lag {self.loop_lag_max * 1000:.0f} ms, process cpu {cpu:.0f}%, devices connected {live}, conversations running {running} ({why})")
        (logger.warning if (self.max_gap > SLOW_GAP_SECONDS or self.loop_lag_max > LOOP_LAG_WARN_SECONDS or self.max_send > SLOW_GAP_SECONDS) else logger.info)(line)
        self.llm_ttfb = None
        self._clear()


async def _prebuffer(out, first_chunk_seconds: float) -> float:
    """Hold the first byte of a reply until PREBUFFER_SECONDS of speech is waiting (or the reply is already all here, or the wait is up), so a
    slow voice provider does not make the device play, run dry and wait. Returns how long it waited."""
    if PREBUFFER_SECONDS <= 0:
        return 0.0
    started = time.monotonic()
    while True:
        queue = getattr(out._media_senders.get(None), "_audio_queue", None)  # replaced after an interruption: always read it fresh
        if queue is None:
            break
        waiting = list(getattr(queue, "_queue", ()))
        ready = first_chunk_seconds + sum(len(f.audio) for f in waiting if isinstance(f, OutputAudioRawFrame)) / (RATE * 2)
        reply_is_whole = any(not isinstance(f, OutputAudioRawFrame) for f in waiting)  # something after the speech is already queued
        if ready >= PREBUFFER_SECONDS or reply_is_whole or time.monotonic() - started >= PREBUFFER_WAIT_SECONDS:
            break
        await asyncio.sleep(0.01)
    return time.monotonic() - started


def _install_pacing(transport: FastAPIWebsocketTransport, timings: ReplyTimings | None = None) -> None:
    """Replace the transport's 'simulate playback' sleep: build a small buffer first, then send at the speed of playback, keeping that lead."""
    out = transport.output()
    pacer = AudioPacer(LEAD_SECONDS)
    timings = timings or ReplyTimings()
    original = out.write_audio_frame

    async def no_sleep() -> None:
        return None

    out._write_audio_sleep = no_sleep  # pacing happens below, after each chunk is sent

    async def write_audio_frame(frame) -> bool:
        now = time.monotonic()
        if out._next_send_time == 0:  # the transport zeroes this on an interruption (and it starts at 0): the device flushed what it had
            pacer.reset()
            out._next_send_time = now
        seconds = len(frame.audio) / (RATE * 2)
        timings.audio_arrived(now)
        if pacer.starting(now):
            if timings.chunks > 0:
                timings.underruns += 1  # the device played everything and had to wait for more
            timings.held += await _prebuffer(out, seconds)
        before = time.monotonic()
        pacer.begin(before)
        ok = await original(frame)
        after = time.monotonic()
        timings.sent(before, after - before, seconds)
        delay = pacer.after_send(after, seconds)
        if delay > 0:
            await asyncio.sleep(delay)
        return ok

    out.write_audio_frame = write_audio_frame


def create_pixel_transport(socket: PixelSocket) -> FastAPIWebsocketTransport:
    transport = _make_pixel_transport(socket)
    _install_pacing(transport, socket.timings)
    return transport


def _make_pixel_transport(socket: PixelSocket) -> FastAPIWebsocketTransport:
    return FastAPIWebsocketTransport(
        websocket=socket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_sample_rate=RATE,
            audio_out_sample_rate=RATE,
            serializer=PixelFrameSerializer(),
            allowed_origins=[],  # the device authenticates with its activation code, not with a browser origin
        ),
    )


async def run_pipeline_pixel(socket: PixelSocket, *, workflow_id: int, workflow_run_id: int, user_id: int) -> None:
    """Run the agent's pipeline for one Pixel conversation, like run_pipeline_telephony does for a phone call."""
    from api.services.configuration.resolve import resolve_effective_config
    from api.services.pipecat.run_pipeline import _run_pipeline
    from pipecat.utils.run_context import set_current_org_id, set_current_run_id

    set_current_run_id(workflow_run_id)
    workflow = await db_client.get_workflow_by_id(workflow_id)
    if workflow:
        set_current_org_id(workflow.organization_id)
    workflow_run = await db_client.get_workflow_run_by_id(workflow_run_id)
    user_config = await db_client.get_user_configurations(user_id, organization_id=getattr(workflow, "organization_id", None))
    run_configs = (workflow_run.definition.workflow_configurations or {}) if workflow_run else {}
    user_config = resolve_effective_config(user_config, run_configs.get("model_overrides"))
    audio_config = AudioConfig(transport_in_sample_rate=RATE, transport_out_sample_rate=RATE, vad_sample_rate=RATE, pipeline_sample_rate=RATE)
    logger.info(f"[run {workflow_run_id}] Pixel conversation starting")
    await _run_pipeline(
        create_pixel_transport(socket), workflow_id, workflow_run_id, user_id,
        audio_config=audio_config, workflow_run=workflow_run, resolved_user_config=user_config,
    )
