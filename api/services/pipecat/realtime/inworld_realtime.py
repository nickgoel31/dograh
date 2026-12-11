"""Dograh subclass of pipecat's Inworld Realtime LLM service.

Layers Dograh engine integration quirks onto upstream-pristine
:class:`InworldRealtimeLLMService`.

Adds:

- **User-mute audio gating** via ``UserMuteStarted/StoppedFrame``.
- **TTSSpeakFrame as initial-response trigger** so the engine's greeting
  flow kicks off the bot's first response.
- **One-off LLMMessagesAppendFrame handling** for ephemeral realtime prompts
  like user-idle checks, without mutating Dograh's local ``LLMContext``.
- **finalized=True on TranscriptionFrame** because every Inworld
  transcription via the ``completed`` event is final by construction.
- **STT language, vocabulary hints, turn-detection mode, and eagerness**
  via Inworld's ``providerData.stt`` and ``audio.input.transcription``.
- **Knowledge-base search feedback**: when the model calls the knowledge-base
  tool without having said anything first, the service speaks a short holding
  phrase ("one moment, let me check that"). Once the search result is
  delivered the final answer is generated and spoken automatically - and a
  response is never requested while another one is still being generated, so
  the answer can no longer be dropped when the search finishes quickly.
"""

import json
import time
from typing import Any, Literal

from loguru import logger

from api.services.pipecat.pipeline_metrics_aggregator import (
    STTUsageMetricsData,
    TTSAudioSecondsMetricsData,
)
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    LLMFullResponseStartFrame,
    LLMMessagesAppendFrame,
    MetricsFrame,
    TranscriptionFrame,
    TTSSpeakFrame,
    UserMuteStartedFrame,
    UserMuteStoppedFrame,
)
from pipecat.metrics.metrics import TTSUsageMetricsData
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.llm_service import FunctionCallFromLLM
from pipecat.services.inworld.realtime import events
from pipecat.services.inworld.realtime.llm import InworldRealtimeLLMService
from pipecat.transcriptions.language import Language
from pipecat.utils.time import time_now_iso8601

# Patch events.parse_server_event to attach raw usage dict onto response.done events
_orig_parse_server_event = events.parse_server_event


def _dograh_parse_server_event(data: str):
    evt = _orig_parse_server_event(data)
    if evt and getattr(evt, "type", None) == "response.done":
        try:
            raw = json.loads(data)
            usage_data = raw.get("usage") or raw.get("response", {}).get("usage")
            if usage_data:
                setattr(evt, "_raw_usage", usage_data)
        except Exception:
            pass
    return evt


events.parse_server_event = _dograh_parse_server_event


# Tool names that trigger the "let me check" holding phrase.
KNOWLEDGE_BASE_TOOL_NAMES = frozenset({"retrieve_from_knowledge_base"})

KB_FILLER_INSTRUCTIONS = (
    "You are about to look something up for the caller. Say ONE very short, natural "
    "holding phrase (at most 8 words) in the language the caller is using, telling them "
    "you are checking - for example 'One moment, let me check that for you.' Vary the "
    "wording. Do NOT answer the question yet and do NOT call any tool."
)

# A response that never reports completion must not block the next one forever.
_STALE_RESPONSE_SECONDS = 10.0


# Steering: the voice (inworld-tts-2) can be directed with a short English instruction in square brackets at the start of a reply.
# These blocks are added to the agent's instructions so the AI writes that direction itself, only when the moment calls for it.
_STEERING_BASE = (
    "VOICE DELIVERY (steering). Your replies are spoken aloud by a voice that can be directed. "
    "A direction is a short instruction in square brackets, written in English, at the very start of a reply, for example [say warmly and calmly]. "
    "It is never shown or spoken. Write it in lowercase without punctuation, use only one clear direction at a time, "
    "and make it match the feeling of what you are about to say and what the caller just expressed. "
    "Never put anything else in square brackets. The words you speak stay in the caller's language."
)
STEERING_GUIDES = {
    "off": "",
    "low": _STEERING_BASE + " Use a direction only for clear emotional moments: the caller is upset, worried or in a hurry, you are apologising or giving bad news, or the news is very good. "
    "Keep it subtle, two to four words. For ordinary replies add no direction at all.",
    "medium": _STEERING_BASE + " Use a direction on most replies where tone matters: greetings, empathy, confirmations, apologies, urgency and good news. "
    "Use short descriptive phrases of three to six words that give the mood and the pace. Skip it for plain factual one-line answers.",
    "high": _STEERING_BASE + " Begin nearly every reply with a rich direction of six to twelve words that layers mood, pace and manner, "
    "for example [say warmly with a smile and an easy relaxed pace]. Change it as the caller's mood changes. "
    "You may switch direction once in the middle of a reply with another bracket, and use [reset] to return to the normal voice. "
    "A light [laugh] or [sigh] is fine now and then. Never contradict the words you are saying.",
}


def greeting_instruction(text: str) -> str:
    """Tells the realtime model to open the call with the agent's written greeting, word for word (a leading [direction] is a voice direction, not words)."""
    return (
        "Open the call now by saying exactly this first line, word for word, and nothing else; then stop and wait for the caller. "
        "If it starts with a direction in square brackets, keep that direction at the very start of your reply exactly as written (it is never spoken). "
        f"First line: {text.strip()}"
    )


class DograhInworldRealtimeLLMService(InworldRealtimeLLMService):
    """Inworld Realtime with Dograh engine integration quirks. See module docstring."""

    @staticmethod
    def _speed_to_steering_tag(speed: float) -> str | None:
        """Map a numeric speed multiplier to an inworld-tts-2 steering tag.

        inworld-tts-2 does NOT honour ``audio.output.speed`` numerically —
        speed is steered via natural-language bracket tags that the TTS model
        interprets during synthesis. This method returns the appropriate tag
        (or ``None`` for the natural-speed range) so it can be prepended to
        every system instruction.

        Speed → tag mapping:
            ≤ 0.6   → ``[very slow]``
            0.7–0.89 → ``[slow]``
            0.9–1.1  → None (default / natural speed)
            1.1–1.3  → ``[slightly fast]``
            1.3–1.6  → ``[speak fast]``
            1.6–1.85 → ``[very fast]``
            > 1.85   → ``[extremely fast]``
        """
        if speed <= 0.6:
            return "[very slow]"
        elif speed <= 0.89:
            return "[slow]"
        elif speed <= 1.1:
            return None  # natural/default speed — no tag needed
        elif speed <= 1.3:
            return "[slightly fast]"
        elif speed <= 1.6:
            return "[speak fast]"
        elif speed <= 1.85:
            return "[very fast]"
        else:
            return "[extremely fast]"

    def __init__(
        self,
        *,
        language: str | None = None,
        turn_detection: Literal["semantic_vad", "server_vad"] = "semantic_vad",
        stt_eagerness: Literal["low", "medium", "high", "auto"] = "low",
        transcription_prompt: str | None = None,
        tts_speed: float = 1.5,
        delivery_mode: Literal["STABLE", "BALANCED", "CREATIVE"] = "STABLE",
        conversational: bool = False,
        steering: str = "off",
        steering_prompt: str = "",
        backchannel: bool = False,
        slow_filler: bool = False,
        kb_search_filler: bool = True,
        kb_search_filler_instructions: str | None = None,
        **kwargs,
    ):
        """Initialize DograhInworldRealtimeLLMService.

        Args:
            language: BCP-47 language code for STT (e.g. ``"en"``, ``"es"``).
                Auto-detects when ``None``.
            turn_detection: Turn detection mode. ``"semantic_vad"`` (default)
                uses model-based understanding; ``"server_vad"`` uses energy-based VAD.
            stt_eagerness: How aggressively to detect end-of-turn for
                ``semantic_vad``. One of ``"low"``, ``"medium"``, ``"high"``,
                ``"auto"``. Lower eagerness waits longer before committing;
                higher eagerness responds faster but may cut users off.
            transcription_prompt: Custom vocabulary hint passed to the STT
                model (e.g. brand names, technical jargon). Soft bias only —
                not a strict whitelist.
            tts_speed: TTS speaking rate multiplier. ``1.0`` is the model's
                natural speed. ``1.5`` (default) is noticeably faster and
                recommended for most voice agents. Range ``0.5``–``2.0``.
                For ``inworld-tts-2`` this maps to a steering tag injected
                into the system instructions; ``audio.output.speed`` is also
                set for non-TTS-2 model fallback.
            kb_search_filler: Speak a short holding phrase when the model starts
                a knowledge-base lookup without having said anything first.
            kb_search_filler_instructions: Override the instruction used to
                generate that holding phrase.
            **kwargs: Remaining keyword arguments forwarded to
                :class:`InworldRealtimeLLMService`, including ``api_key``,
                ``llm_model``, ``voice``, ``tts_model``, ``stt_model``.
        """
        # Extract shorthand model params that the upstream service accepts
        # directly; we'll rebuild a full SessionProperties so the upstream
        # __init__ doesn't need to also set these.
        stt_model = kwargs.pop("stt_model", None) or "inworld/inworld-stt-1"
        tts_model = kwargs.pop("tts_model", None) or "inworld-tts-2"
        llm_model = kwargs.pop("llm_model", None) or "google-ai-studio/gemini-2.5-flash-lite"
        voice = kwargs.pop("voice", None) or "Riya"

        # Resolve STT language: "auto", None, or empty string disables explicit language
        # parameter so Inworld STT performs multilingual auto-detection.
        stt_lang = language if (language and language.lower() not in ("auto", "none", "null", "")) else None

        # Build InputTranscription with model, language, and vocabulary hint.
        # language and prompt are native fields on InputTranscription (added
        # to the pipecat submodule) and are serialized by model_dump(exclude_none=True).
        transcription = events.InputTranscription(
            model=stt_model,
            language=stt_lang,
            prompt=transcription_prompt or None,
        )

        # Build TurnDetection; eagerness is only meaningful for semantic_vad
        # (ignored by server_vad). TurnDetection.eagerness accepts None, so
        # passing None here is safe and results in the field being excluded via
        # model_dump(exclude_none=True).
        turn_det = events.TurnDetection(
            type=turn_detection,
            eagerness=stt_eagerness if turn_detection == "semantic_vad" else None,
            create_response=True,
            interrupt_response=True,
        )

        parsed_speed = float(tts_speed) if tts_speed is not None else 1.5

        # Build session properties.
        # NOTE: audio.output.speed is set for OpenAI-compatible/legacy model
        # support, but inworld-tts-2 ignores that field — it uses steering
        # tags instead. The _speed_to_steering_tag() result is injected into
        # the system instructions at _send_session_update() time.
        session_properties = events.SessionProperties(
            model=llm_model,
            output_modalities=["audio", "text"],
            audio=events.AudioConfiguration(
                input=events.AudioInput(
                    format=events.PCMAudioFormat(rate=24000),
                    transcription=transcription,
                    turn_detection=turn_det,
                ),
                output=events.AudioOutput(
                    format=events.PCMAudioFormat(rate=24000),
                    model=tts_model,
                    voice=voice,
                    speed=parsed_speed,
                ),
            ),
            # providerData.tts — note: 'speed' is NOT a valid providerData.tts
            # field (Inworld ignores it silently). Valid fields are:
            # segmenter_strategy, steering_handling, language, delivery_mode,
            # conversational, user_turn_mode, timestamp_type,
            # timestamp_transport_strategy.
            provider_data={
                "tts": {
                    "steering_handling": "emit_once",
                    # Prevent the ~500ms pause introduced when inworld-tts-2
                    # splits the response at paragraph boundaries: use sentence-
                    # level segmentation instead of the default paragraph split.
                    "segmenter_strategy": "sentence",
                    # Stream audio chunks immediately without waiting for word
                    # timestamps to be aligned (SYNC mode introduces ~500ms
                    # holdback before releasing the first chunk per segment).
                    "timestamp_transport_strategy": "ASYNC",
                    # Reduce model synthesis variance and eliminate unexpected
                    # mid-sentence pauses; STABLE trades creativity for
                    # consistent, predictable audio output on inworld-tts-2.
                    "delivery_mode": delivery_mode,
                    "conversational": conversational,
                }
            },
        )

        super().__init__(
            llm_model=llm_model,
            voice=voice,
            tts_model=tts_model,
            stt_model=stt_model,
            settings=InworldRealtimeLLMService.Settings(
                model=llm_model,
                session_properties=session_properties,
            ),
            **kwargs,
        )
        self._tts_speed = parsed_speed
        self._delivery_mode = delivery_mode
        self._steering = steering if steering in STEERING_GUIDES or steering == "custom" else "off"
        self._steering_prompt = (steering_prompt or "").strip()
        self._extra_provider_data = {}
        if backchannel:
            self._extra_provider_data["backchannel"] = {"enabled": True}
        if slow_filler:
            self._extra_provider_data["responsiveness"] = {"enabled": True}
        self._tts_model = tts_model
        self._greeting_voice = voice or "Riya"
        self._stt_model = stt_model
        self._llm_model = llm_model
        self._user_is_muted: bool = False
        self._handled_initial_context: bool = False
        self._greeting_text: str | None = None  # the agent's written greeting, spoken as the first reply
        self._bot_is_speaking: bool = False
        self._deferred_function_calls: list[FunctionCallFromLLM] = []

        # Response lifecycle + knowledge-base feedback state
        self._kb_search_filler = kb_search_filler
        self._kb_filler_instructions = kb_search_filler_instructions or KB_FILLER_INSTRUCTIONS
        self._response_active: bool = False
        self._response_active_since: float = 0.0
        self._audio_in_response: bool = False
        self._pending_create_response: bool = False
        self._pending_kb_filler: bool = False


    # ------------------------------------------------------------------
    # Speed steering: inject tag into instructions before session.update
    # ------------------------------------------------------------------

    def _steering_guide(self) -> str:
        """The automatic guide for Low/Medium/High, or the customer's own directions (Custom) wrapped in the same bracket rules."""
        if self._steering == "custom":
            return f"{_STEERING_BASE} Your own directions for when and how to use them: {self._steering_prompt}" if self._steering_prompt else ""
        return STEERING_GUIDES.get(self._steering, "")

    async def _send_session_update(self):
        """Override to prepend TTS-2 speed steering tag to system instructions.

        ``inworld-tts-2`` does not honour ``audio.output.speed`` \u2014 speech
        speed is controlled via natural-language steering tags embedded in the
        text. We inject the speed steering tag (e.g. ``[speak fast]``) into the
        system instructions before the ``session.update`` event is sent so that
        TTS-2 renders all responses at the configured rate.

        The tag is written into the **working copy** of session_properties that
        the parent creates inside ``_send_session_update``.  We achieve this by
        temporarily patching ``send_client_event`` for the duration of the
        parent's call so we can intercept the ``SessionUpdateEvent`` payload and
        inject the tag into ``session.instructions`` right before transmission.
        """
        tag = self._speed_to_steering_tag(self._tts_speed)
        guide = self._steering_guide() if self._tts_model and "tts-2" in self._tts_model.lower() else ""

        if not ((tag or guide or self._extra_provider_data) and self._tts_model and "tts-2" in self._tts_model.lower()):
            await super()._send_session_update()
            return

        # Monkey-patch send_client_event for this one call so we can intercept
        # the SessionUpdateEvent and inject the speed tag.
        original_send = self.send_client_event

        async def _intercept_send(event):
            from pipecat.services.inworld.realtime.events import SessionUpdateEvent
            if isinstance(event, SessionUpdateEvent):
                sp = event.session
                raw = sp.instructions or ""
                if tag and not raw.strip().startswith(tag):
                    sp.instructions = f"{tag}\n{raw}" if raw else tag
                if guide and guide not in (sp.instructions or ""):
                    sp.instructions = f"{sp.instructions}\n\n{guide}" if sp.instructions else guide
                base_pd = sp.provider_data or {}
                sp.provider_data = {
                    **base_pd,
                    **self._extra_provider_data,
                    "tts": {
                        **(base_pd.get("tts") or {}),
                        "steering_handling": "emit_once",
                        "segmenter_strategy": "sentence",
                        "timestamp_transport_strategy": "ASYNC",
                        "delivery_mode": self._delivery_mode,
                    },
                    "metadata": {"sdk": "pipecat-realtime"},
                }
            await original_send(event)

        self.send_client_event = _intercept_send
        try:
            await super()._send_session_update()
        finally:
            self.send_client_event = original_send


    # ------------------------------------------------------------------
    # Frame handling: mute, TTSSpeakFrame as greeting trigger
    # ------------------------------------------------------------------

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        if isinstance(frame, UserMuteStartedFrame):
            self._user_is_muted = True
            await self.push_frame(frame, direction)
            return
        if isinstance(frame, UserMuteStoppedFrame):
            self._user_is_muted = False
            await self.push_frame(frame, direction)
            return
        if isinstance(frame, TTSSpeakFrame):
            # Greeting trigger: the engine queues a TTSSpeakFrame after node
            # setup. Inworld Realtime renders its own audio, so we don't pass
            # the frame to TTS. Route through _handle_context so the initial
            # response and later tool-result turns share the same context
            # lifecycle even when Dograh has already pre-populated self._context.
            if not self._handled_initial_context:
                self._greeting_text = (getattr(frame, "text", None) or "").strip() or None
                # Google models behind Inworld fail if there is no non-system message
                # before the first response.create.
                model_name = getattr(self._settings, "model", "") or ""
                if "google" in model_name.lower():
                    has_non_system = any(m.get("role") not in ("system", "developer") for m in self._context.messages)
                    if not has_non_system:
                        self._context.add_message({"role": "user", "content": "Hello!"})
                await self._handle_context(self._context)
            else:
                logger.warning(
                    f"{self}: TTSSpeakFrame after initial context already "
                    "handled — Inworld Realtime owns audio generation, ignoring"
                )
            # Don't forward the frame; the audio path is owned by the realtime
            # service itself.
            return
        if isinstance(frame, LLMMessagesAppendFrame):
            await self._handle_messages_append(frame)
            return
        if isinstance(frame, BotStartedSpeakingFrame):
            self._bot_is_speaking = True
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_is_speaking = False
            await self._run_pending_function_calls()
        await super().process_frame(frame, direction)

    async def _handle_messages_append(self, frame: LLMMessagesAppendFrame):
        """Consume a one-off append frame without mutating the local LLMContext."""
        if self._disconnecting:
            return

        if not self._api_session_ready:
            if frame.run_llm:
                logger.debug(
                    f"{self}: LLMMessagesAppendFrame received before session ready; "
                    "deferring response until the session is initialized"
                )
                self._run_llm_when_api_session_ready = True
            return

        appended_any = False
        for message in frame.messages:
            item = self._message_to_conversation_item(message)
            if item is None:
                continue
            evt = events.ConversationItemCreateEvent(item=item)
            self._messages_added_manually[evt.item.id] = True
            await self.send_client_event(evt)
            appended_any = True

        if frame.run_llm and appended_any:
            await self._send_manual_response_create()

    async def _handle_context(self, context: LLMContext):
        if not self._handled_initial_context:
            if context is None:
                logger.warning(
                    f"{self}: received initial context trigger before context was set"
                )
                return
            self._handled_initial_context = True
            self._context = context
            await self._create_response()
        else:
            self._context = context
            await self._process_completed_function_calls(send_new_results=True)

    async def _send_user_audio(self, frame):
        if self._user_is_muted:
            return
        await super()._send_user_audio(frame)

    def _message_to_conversation_item(
        self, message: dict[str, Any]
    ) -> events.ConversationItem | None:
        if not isinstance(message, dict):
            logger.warning(
                f"{self}: skipping unsupported appended message payload {message!r}"
            )
            return None

        role = message.get("role")
        if role not in {"user", "system", "developer"}:
            logger.warning(
                f"{self}: skipping unsupported appended message role {role!r}"
            )
            return None

        text = self._extract_text_content(message.get("content"))
        if not text:
            logger.warning(
                f"{self}: skipping appended message with unsupported content {message!r}"
            )
            return None

        item_role = "system" if role in {"system", "developer"} else "user"
        return events.ConversationItem(
            type="message",
            role=item_role,
            content=[events.ItemContent(type="input_text", text=text)],
        )

    @staticmethod
    def _extract_text_content(content: Any) -> str | None:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for part in content:
                if not isinstance(part, dict):
                    return None
                if part.get("type") != "text":
                    return None
                text = part.get("text")
                if not isinstance(text, str):
                    return None
                parts.append(text)
            return "\n".join(parts) if parts else None
        return None

    # ------------------------------------------------------------------
    # Response lifecycle: never create a response while one is in flight
    # ------------------------------------------------------------------

    def _mark_response_active(self) -> None:
        self._response_active = True
        self._response_active_since = time.monotonic()

    def _response_in_flight(self) -> bool:
        if not self._response_active:
            return False
        if time.monotonic() - self._response_active_since > _STALE_RESPONSE_SECONDS:
            logger.warning(f"{self}: response never completed; treating it as finished")
            self._response_active = False
            return False
        return True

    async def _create_response(self):
        """Create a response, queueing it if another one is still being generated.

        The knowledge-base tool result usually arrives while the response that
        issued the call (or the holding phrase) is still finishing. Creating a
        second response then is rejected by the server and the answer is lost,
        so it is queued and sent from ``response.done``.
        """
        if self._api_session_ready and self._response_in_flight():
            logger.debug(f"{self}: response in flight, queueing create_response")
            self._pending_create_response = True
            return
        if self._api_session_ready:
            self._mark_response_active()
        if self._greeting_text and self._api_session_ready:
            # The very first reply says the written greeting (the realtime model would otherwise make up its own opening and drop the text).
            from pipecat.services.inworld.realtime.events import ResponseCreateEvent

            original_send, text = self.send_client_event, self._greeting_text

            async def _greeting_send(event):
                if isinstance(event, ResponseCreateEvent) and self._greeting_text:
                    self._greeting_text = None
                    # 1) Said exactly as written, through the same voice (never left to the model). 2) If that fails, ask the model to say it.
                    if await self._speak_greeting_directly(text, original_send):
                        return
                    await self._ws_send({"type": "response.create", "response": {"modalities": ["audio", "text"], "instructions": greeting_instruction(text)}})
                    return
                await original_send(event)

            self.send_client_event = _greeting_send
            try:
                await super()._create_response()
            finally:
                self.send_client_event = original_send
            return
        await super()._create_response()

    async def _speak_greeting_directly(self, text: str, send) -> bool:
        """Say the written greeting word for word: it is turned into speech by Inworld's voice service (same voice and model as the call) and played,
        then recorded in the conversation as something the agent already said, so the model carries on from it and never re-greets.
        Returns False when that could not be done, and the caller falls back to asking the model to say it."""
        import base64

        import httpx
        from pipecat.frames.frames import LLMFullResponseEndFrame, LLMFullResponseStartFrame, TTSAudioRawFrame, TTSStartedFrame, TTSStoppedFrame

        import hashlib
        import os
        from pathlib import Path

        try:
            rate = self._get_output_sample_rate()
            # The same greeting in the same voice is made once and kept on disk; later calls play the saved audio and cost nothing.
            folder = Path(os.getenv("GREETING_AUDIO_DIR", "/tmp/greeting_audio"))
            saved = folder / (hashlib.sha256(f"{self._greeting_voice}|{self._tts_model}|{rate}|{text}".encode()).hexdigest()[:32] + ".pcm")
            audio = saved.read_bytes() if saved.exists() else b""
            if audio:
                logger.info(f"{self}: greeting played from the saved audio")
        except OSError:
            audio, saved = b"", None
        try:
            if not audio:
                async with httpx.AsyncClient(timeout=15) as c:
                    r = await c.post(
                        "https://api.inworld.ai/tts/v1/voice",
                        headers={"Authorization": f"Basic {self.api_key}"},
                        json={"text": text, "voiceId": self._greeting_voice, "modelId": self._tts_model or "inworld-tts-2",
                              "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": rate}},
                    )
                if r.status_code != 200:
                    logger.warning(f"{self}: greeting speech refused ({r.status_code}); asking the model to say it instead")
                    return False
                audio = base64.b64decode(r.json()["audioContent"])
                if audio.startswith(b"RIFF") and len(audio) > 44:
                    audio = audio[44:]
                if len(audio) < 1000:
                    return False
                if saved is not None:
                    try:
                        folder.mkdir(parents=True, exist_ok=True)
                        if sum(1 for _ in folder.iterdir()) < 3000:  # greetings with a caller's name in them are not worth keeping forever
                            saved.write_bytes(audio)
                    except OSError:
                        pass
            # What the agent said goes into the conversation first, so the model knows the greeting is done.
            await send(events.ConversationItemCreateEvent(item=events.ConversationItem(
                type="message", role="assistant", content=[events.ItemContent(type="output_text", text=text)])))
        except Exception as e:  # noqa: BLE001
            logger.warning(f"{self}: greeting speech failed ({e}); asking the model to say it instead")
            return False
        await self.push_frame(LLMFullResponseStartFrame())
        await self.push_frame(TTSStartedFrame())
        for i in range(0, len(audio), 4800):  # about 100 ms a piece
            await self.push_frame(TTSAudioRawFrame(audio=audio[i:i + 4800], sample_rate=rate, num_channels=1))
        await self._push_output_transcript_text_frames(text)
        await self.push_frame(TTSStoppedFrame())
        await self.push_frame(LLMFullResponseEndFrame())
        self._response_active = False  # no model response is running, so later replies are not held back
        return True

    async def _speak_kb_search_filler(self) -> None:
        """Ask the model to say a short 'checking' phrase (no answer, no tools)."""
        if not self._api_session_ready or self._disconnecting:
            return
        logger.info(f"{self}: knowledge-base search started silently, speaking holding phrase")
        self._mark_response_active()
        await self._ws_send(
            {
                "type": "response.create",
                "response": {
                    "modalities": ["audio", "text"],
                    "instructions": self._kb_filler_instructions,
                },
            }
        )

    async def _after_response_done(self) -> None:
        """Run whatever was waiting for the finished response."""
        if self._pending_create_response:
            # The answer (tool result) is already available: skip the holding phrase.
            self._pending_create_response = False
            self._pending_kb_filler = False
            await self._create_response()
            return
        if self._pending_kb_filler:
            self._pending_kb_filler = False
            await self._speak_kb_search_filler()

    async def _handle_evt_audio_delta(self, evt):
        self._audio_in_response = True
        await super()._handle_evt_audio_delta(evt)

    async def _send_manual_response_create(self):
        """Trigger inference after manually appending conversation items."""
        self._mark_response_active()
        await self.push_frame(LLMFullResponseStartFrame())
        await self.start_processing_metrics()
        await self.start_ttfb_metrics()
        await self.send_client_event(
            events.ResponseCreateEvent(
                response=events.ResponseProperties(
                    # Output modalities handling logic might be specific,
                    # but usually audio and text are requested
                    output_modalities=["audio", "text"]
                )
            )
        )

    async def _run_pending_function_calls(self):
        if not self._deferred_function_calls:
            return
        function_calls = self._deferred_function_calls
        self._deferred_function_calls = []
        logger.debug(
            f"{self}: executing {len(function_calls)} deferred function call(s) "
            "after bot turn ended"
        )
        await self.run_function_calls(function_calls)

    async def _handle_evt_conversation_item_added(self, evt):
        if getattr(evt.item, "role", None) == "assistant" or evt.item.type == "function_call":
            if not self._response_active:
                self._mark_response_active()
        await super()._handle_evt_conversation_item_added(evt)

    async def _handle_evt_function_call_arguments_done(self, evt):
        """Process or defer tool calls until the bot finishes speaking."""
        try:
            args = json.loads(evt.arguments)

            function_call_item = self._pending_function_calls.get(evt.call_id)
            if function_call_item:
                del self._pending_function_calls[evt.call_id]

                function_calls = [
                    FunctionCallFromLLM(
                        context=self._context,
                        tool_call_id=evt.call_id,
                        function_name=function_call_item.name,
                        arguments=args,
                    )
                ]

                if (
                    self._kb_search_filler
                    and function_call_item.name in KNOWLEDGE_BASE_TOOL_NAMES
                    and not self._audio_in_response
                    and not self._bot_is_speaking
                ):
                    # The model went straight to the lookup without saying anything.
                    self._pending_kb_filler = True

                if self._bot_is_speaking:
                    self._deferred_function_calls.extend(function_calls)
                    logger.debug(
                        f"{self}: deferring function call {function_call_item.name} "
                        "until bot stops speaking"
                    )
                else:
                    await self.run_function_calls(function_calls)
                    logger.debug(f"Processed function call: {function_call_item.name}")
            else:
                logger.warning(
                    f"No tracked function call found for call_id: {evt.call_id}"
                )
                logger.warning(
                    f"Available pending calls: {list(self._pending_function_calls.keys())}"
                )

        except Exception as e:
            logger.error(f"Failed to process function call arguments: {e}")

    # ------------------------------------------------------------------
    # Transcription: broadcast with finalized=True for every
    # completed-transcription event from Inworld.
    # ------------------------------------------------------------------

    async def _handle_evt_input_audio_transcription_completed(self, evt):
        await self._call_event_handler(
            "on_conversation_item_updated", evt.item_id, None
        )
        transcript = evt.transcript.strip() if evt.transcript else ""
        if not transcript:
            return

        await self.broadcast_frame(
            TranscriptionFrame,
            text=transcript,
            user_id="",
            timestamp=time_now_iso8601(),
            result=evt,
            finalized=True,
        )

    # ------------------------------------------------------------------
    # Usage metrics: extract TTS & STT modality metrics from response.done
    # ------------------------------------------------------------------

    async def _handle_evt_response_done(self, evt):
        """Track the response lifecycle, then extract usage and run queued work."""
        self._response_active = False
        self._audio_in_response = False
        try:
            await super()._handle_evt_response_done(evt)
            await self._extract_response_usage(evt)
        finally:
            await self._after_response_done()

    async def _extract_response_usage(self, evt):
        """Extract TTS character counts, audio seconds, and STT audio seconds."""
        try:
            raw_usage = getattr(evt, "_raw_usage", None)
            if not raw_usage or not isinstance(raw_usage, dict):
                return

            metrics_list = []

            # 1. Extract TTS Usage (characters & accurate model)
            tts_info = raw_usage.get("tts")
            if isinstance(tts_info, dict):
                tts_chars = tts_info.get("characters")
                tts_seconds = tts_info.get("audio_seconds")
                tts_model = (
                    tts_info.get("model")
                    or getattr(self, "_tts_model", None)
                    or "inworld-tts-2"
                )
                if isinstance(tts_chars, (int, float)) and tts_chars > 0:
                    metrics_list.append(
                        TTSUsageMetricsData(
                            processor=self.name,
                            model=tts_model,
                            value=int(tts_chars),
                        )
                    )
                if isinstance(tts_seconds, (int, float)) and tts_seconds > 0:
                    metrics_list.append(
                        TTSAudioSecondsMetricsData(
                            processor=self.name,
                            model=tts_model,
                            value=float(tts_seconds),
                        )
                    )

            # 2. Extract STT Usage (audio seconds & accurate model)
            stt_info = raw_usage.get("stt")
            if isinstance(stt_info, dict):
                stt_seconds = stt_info.get("audio_seconds")
                stt_model = (
                    stt_info.get("model")
                    or getattr(self, "_stt_model", None)
                    or "inworld/inworld-stt-1"
                )
                if isinstance(stt_seconds, (int, float)) and stt_seconds > 0:
                    metrics_list.append(
                        STTUsageMetricsData(
                            processor=self.name,
                            model=stt_model,
                            value=float(stt_seconds),
                        )
                    )

            if metrics_list:
                await self.push_frame(MetricsFrame(data=metrics_list))
        except Exception as exc:
            logger.warning(f"Error extracting Inworld response usage metrics: {exc}")

