"""swarvo-tts 2.5 as a voice provider: its voices, the profile it needs, the call settings it produces, and the streaming client."""

import json

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web

from api.db import models, product_models
from api.product import voices
from api.services.pipecat.swarvo_tts import SwarvoTTSService, stream_url
from api.tests.product.support import bearer, make_client, signup

LLM = {"provider": "inworld_llm", "api_key": "KEY-IW", "model": "google-ai-studio/gemini-3.1-flash-lite"}
STT = {"provider": "assemblyai", "api_key": "KEY-AAI", "model": "universal-3-5-pro", "language": "en"}
INWORLD = {"is_realtime": True, "llm": LLM, "realtime": {"provider": "inworld_realtime", "api_key": "KEY-IW", "model": "google-ai-studio/gemini-3.1-flash-lite", "voice": "Seema",
                                                          "stt_model": "assemblyai/universal-3-5-pro", "tts_model": "inworld-tts-2", "language": "auto", "turn_detection": "server_vad", "stt_eagerness": "medium", "tts_speed": 1.5}}


def swarvo_profile(key="KEY-SW"):
    return {"is_realtime": False, "llm": LLM, "stt": STT, "tts": {"provider": "swarvo_tts", "api_key": key, "model": "swarvo-tts-2.5", "voice": "Ritvik", "language": "hi", "base_url": "https://tts.example.test"}}


@pytest_asyncio.fixture
async def client(monkeypatch):
    async with make_client(monkeypatch, seed_profiles=False) as c:
        monkeypatch.setenv("PRODUCT_VOICE_ENGINES", "inworld,swarvo")
        monkeypatch.setenv("PRODUCT_PROFILES", json.dumps({"default": "inworld", "inworld": "inworld"}))  # no mapping for swarvo: its profile is found by name
        async with c.session_factory() as s:
            s.add(models.ModelProfileModel(slug="inworld", display_name="Inworld", config=INWORLD, is_active=True))
            s.add(product_models.ProductPlatformSettingModel(key="swarvo_tts", value={"everyone": True, "workspaces": []}))  # the owner has switched swarvo-tts on
            await s.commit()
        yield c


async def add_swarvo(client, key="KEY-SW"):
    async with client.session_factory() as s:
        s.add(models.ModelProfileModel(slug="swarvo", display_name="swarvo", config=swarvo_profile(key), is_active=True))
        await s.commit()


def test_the_twenty_built_in_voices_are_listed_with_gender_and_hindi(monkeypatch):
    monkeypatch.setenv("PRODUCT_VOICE_ENGINES", "swarvo")
    vs = voices.catalogue()
    assert len(vs) == 20 and len({v.id for v in vs}) == 20
    assert sorted(v.name for v in vs if v.gender == "Female") == sorted(voices.SWARVO_FEMALE)
    assert sorted(v.name for v in vs if v.gender == "Male") == sorted(voices.SWARVO_MALE)
    assert all(v.language == "Hindi" and v.provider == "Swarvo" and v.engine == "swarvo" for v in vs)
    assert {"Ritvik", "Ahana"} <= {v.name for v in vs}  # names keep their capital letters: the service is case sensitive


async def test_without_a_profile_the_voices_show_but_cannot_be_picked(client):
    _, tok = await signup(client, "a@twjlabs.com")
    h = bearer(tok)
    rows = [v for v in (await client.get("/product/voices", headers=h)).json() if v["provider"] == "Swarvo"]
    assert len(rows) == 20 and all(v["available"] is False for v in rows)
    aid = (await client.post("/product/agents", json={"name": "P", "template": "receptionist"}, headers=h)).json()["id"]
    ahana = next(v for v in rows if v["name"] == "Ahana")
    await client.patch(f"/product/agents/{aid}", json={"voice_id": ahana["id"]}, headers=h)
    checks = {c["id"]: c["level"] for c in (await client.get(f"/product/agents/{aid}/readiness", headers=h)).json()}
    assert checks["voice_ready"] == "blocker"


async def test_a_swarvo_voice_runs_the_normal_listen_think_speak_pipeline(client):
    await add_swarvo(client)
    _, tok = await signup(client, "a@twjlabs.com")
    h = bearer(tok)
    rows = [v for v in (await client.get("/product/voices", headers=h)).json() if v["provider"] == "Swarvo"]
    ahana = next(v for v in rows if v["name"] == "Ahana")
    assert ahana["available"] is True and ahana["has_sample"] is True and ahana["brain_levels"] is True  # the Brain level picks the Inworld model
    assert "KEY-SW" not in json.dumps(rows)
    aid = (await client.post("/product/agents", json={"name": "P", "template": "receptionist"}, headers=h)).json()["id"]
    a = (await client.patch(f"/product/agents/{aid}", json={"voice_id": ahana["id"]}, headers=h)).json()
    assert a["brain_applies"] is True
    assert (await client.post(f"/product/agents/{aid}/publish", headers=h)).status_code == 200
    ov = [o for o in client.fake.overrides.values() if o][-1]
    # listening is AssemblyAI and thinking is the Inworld router, as separate services (not a realtime one)
    assert ov["is_realtime"] is False and ov["llm"]["provider"] == "inworld_llm" and ov["llm"]["model"] == "google-ai-studio/gemini-3.1-flash-lite"
    assert ov["stt"]["provider"] == "assemblyai" and ov["stt"]["model"] == "universal-3-5-pro" and ov["stt"]["api_key"] == "KEY-AAI" and "realtime" not in ov
    await client.patch(f"/product/agents/{aid}", json={"brain": "fast"}, headers=h)
    assert (await client.post(f"/product/agents/{aid}/publish", headers=h)).status_code == 200
    assert [o for o in client.fake.overrides.values() if o][-1]["llm"]["model"] == "google-ai-studio/gemini-2.5-flash-lite"
    assert ov["tts"]["provider"] == "swarvo_tts" and ov["tts"]["voice"] == "Ahana" and ov["tts"]["language"] == "hi" and ov["tts"]["api_key"] == "KEY-SW"
    # an incomplete profile (no listening model) is not offered
    async with client.session_factory() as s:
        from sqlalchemy import select

        p = (await s.execute(select(models.ModelProfileModel).where(models.ModelProfileModel.slug == "swarvo"))).scalar_one()
        p.config = {k: v for k, v in p.config.items() if k != "stt"}
        await s.commit()
    again = next(v for v in (await client.get("/product/voices", headers=h)).json() if v["name"] == "Ahana")
    assert again["available"] is False


def test_the_provider_config_and_service_address(monkeypatch):
    from api.schemas.user_configuration import UserConfiguration

    c = UserConfiguration.model_validate({"tts": swarvo_profile()["tts"]})
    assert c.tts.provider == "swarvo_tts" and c.tts.speed == 1.0 and c.tts.mode == "chat"
    with pytest.raises(Exception):
        UserConfiguration.model_validate({"tts": {**swarvo_profile()["tts"], "speed": 3}})  # the service accepts 0.7 to 1.5
    assert stream_url("https://x.modal.run/") == "wss://x.modal.run/v1/stream"
    with pytest.raises(ValueError):
        stream_url("")


@pytest.mark.parametrize("fail", [False, True])
async def test_the_streaming_client_sends_the_key_in_the_first_message_and_reads_audio(fail, unused_tcp_port):
    seen = {}

    async def stream(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        seen["first"] = json.loads(await ws.receive_str())
        if fail:
            await ws.send_str(json.dumps({"type": "error", "code": 429, "message": "slow down"}))
        else:
            await ws.send_bytes(b"\x01\x00" * 100)
            await ws.send_bytes(b"\x02\x00" * 50)
            await ws.send_str(json.dumps({"type": "end", "stopped": False, "audio_seconds": 0.1}))
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/v1/stream", stream)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    try:
        svc = SwarvoTTSService(api_key="KEY-SW", base_url=f"http://127.0.0.1:{unused_tcp_port}", speed=1.2, mode="read",
                               settings=SwarvoTTSService.Settings(model="swarvo-tts-2.5", voice="Ahana", language="hi-IN"))
        got = []
        if fail:
            with pytest.raises(RuntimeError, match="429"):
                async for chunk in svc._audio("नमस्ते"):
                    got.append(chunk)
        else:
            got = [chunk async for chunk in svc._audio("नमस्ते")]
            assert b"".join(got) == b"\x01\x00" * 100 + b"\x02\x00" * 50
        f = seen["first"]
        assert f["api_key"] == "KEY-SW" and f["voice"] == "Ahana" and f["lang"] == "hi" and f["format"] == "pcm16" and "speed" not in f and f["mode"] == "read" and f["text"] == "नमस्ते"
    finally:
        await runner.cleanup()


def test_the_call_pipeline_builds_the_service_from_the_profile():
    from types import SimpleNamespace

    from api.schemas.user_configuration import UserConfiguration
    from api.services.pipecat.service_factory import create_tts_service

    c = UserConfiguration.model_validate({"tts": swarvo_profile()["tts"]})
    svc = create_tts_service(c, SimpleNamespace())
    assert isinstance(svc, SwarvoTTSService) and svc._url == "wss://tts.example.test/v1/stream"


def test_steering_and_the_other_studio_voice_settings_are_validated_and_applied():
    from api.product import style

    clean = style.clean({"steering": "medium", "backchannel": True, "slow_filler": 1, "steadiness": "balanced"})
    assert clean == {"steering": "medium", "backchannel": True, "slow_filler": True, "steadiness": "balanced"}
    for bad in ({"steering": "extreme"}, {"steadiness": "wild"}):
        with pytest.raises(ValueError):
            style.clean(bad)
    rt = style.overlay({"provider": "inworld_realtime", "model": "m"}, clean)
    assert rt["steering"] == "medium" and rt["backchannel"] is True and rt["slow_filler"] is True and rt["delivery_mode"] == "BALANCED"
    assert style.overlay({"provider": "inworld_realtime"}, {}).get("steering") is None  # untouched when not chosen


def test_each_steering_level_tells_the_ai_when_to_direct_the_voice():
    from api.services.pipecat.realtime.inworld_realtime import STEERING_GUIDES

    assert STEERING_GUIDES["off"] == ""
    low, med, high = (STEERING_GUIDES[k] for k in ("low", "medium", "high"))
    assert all("square brackets" in g and "English" in g for g in (low, med, high))
    assert "only for clear emotional moments" in low and "most replies" in med and "nearly every reply" in high
    assert len({low, med, high}) == 3


def test_the_inworld_listening_service_asks_for_the_right_model_and_cleans_its_word_list():
    from api.services.pipecat.inworld_stt import InworldSTTService, clean_prompts, language_hint

    assert clean_prompts("Dr. Rao, Koregaon Park, R&D, Invisalign @ home") == ["Dr. Rao", "Koregaon Park", "RD", "Invisalign  home"]
    assert language_hint("hi-IN") == "hi" and language_hint("auto") is None and language_hint(None) is None
    svc = InworldSTTService(api_key="KEY-IW", sample_rate=16000, settings=InworldSTTService.Settings(model="assemblyai/universal-3-5-pro", language="hi-IN", prompts=["Dr. Rao"], max_turn_silence_ms=900))
    svc._sample_rate = 16000  # set by the pipeline when the call starts
    cfg = svc.config_message()
    assert cfg["audioProtocol"] == "BINARY"
    t = cfg["transcribeConfig"]
    assert t["modelId"] == "assemblyai/universal-3-5-pro" and t["audioEncoding"] == "LINEAR16" and t["sampleRateHertz"] == 16000 and t["language"] == "hi" and t["prompts"] == ["Dr. Rao"]
    assert "inworldSttV1Config" not in t  # that setting only exists on Inworld's own model


def test_the_call_pipeline_builds_assemblyai_listening_and_inworld_thinking_services():
    from types import SimpleNamespace

    from api.schemas.user_configuration import UserConfiguration
    from api.services.pipecat.service_factory import create_llm_service, create_stt_service
    from pipecat.services.assemblyai.stt import AssemblyAISTTService

    c = UserConfiguration.model_validate({"stt": STT, "llm": LLM})
    stt = create_stt_service(c, SimpleNamespace(transport_in_sample_rate=16000))
    assert isinstance(stt, AssemblyAISTTService) and stt._settings.model == "universal-3-5-pro"
    llm = create_llm_service(c)
    assert type(llm).__name__ == "OpenAILLMService" and "api.inworld.ai/v1" in str(llm._client.base_url)


async def test_the_classic_call_settings_are_saved_exactly_and_reach_the_agent(client):
    _, tok = await signup(client, "a@twjlabs.com")
    h = bearer(tok)
    aid = (await client.post("/product/agents", json={"name": "P", "template": "receptionist"}, headers=h)).json()["id"]
    style = {"call_ambient": {"enabled": True, "volume": 0.5}, "call_turn_strategy": "turn_analyzer", "call_turn_secs": 0.5, "call_compaction": True,
             "call_max_seconds": 600, "call_idle_seconds": 8, "call_concurrency": 4}
    a = (await client.patch(f"/product/agents/{aid}", json={"style": style}, headers=h)).json()
    assert a["style"]["call_turn_secs"] == 0.5 and a["style"]["call_concurrency"] == 4
    settings = [s for s in client.fake.settings.values() if s][-1]
    assert settings["turn_stop_strategy"] == "turn_analyzer" and settings["smart_turn_stop_secs"] == 0.5 and settings["context_compaction_enabled"] is True
    assert settings["max_call_duration"] == 600 and settings["max_user_idle_timeout"] == 8.0 and settings["ambient_noise_configuration"] == {"enabled": True, "volume": 0.5}
    # nothing set means the platform's own defaults stay
    b = (await client.post("/product/agents", json={"name": "Q", "template": "receptionist"}, headers=h)).json()["id"]
    await client.patch(f"/product/agents/{b}", json={"style": {"pace": 1.2}}, headers=h)
    assert "turn_stop_strategy" not in [s for s in client.fake.settings.values() if s][-1]
    for bad in ({"call_turn_secs": 0.1}, {"call_turn_strategy": "magic"}, {"call_ambient": {"volume": 2}}, {"call_max_seconds": 0}):
        assert (await client.patch(f"/product/agents/{aid}", json={"style": bad}, headers=h)).status_code == 400


async def test_concurrency_limit_follows_the_agent_to_its_live_copy_and_respects_the_organization(client):
    _, tok = await signup(client, "a@twjlabs.com")
    h = bearer(tok)
    aid = (await client.post("/product/agents", json={"name": "P", "template": "receptionist"}, headers=h)).json()["id"]
    await client.patch(f"/product/agents/{aid}", json={"voice_id": None, "style": {"call_concurrency": 3}}, headers=h)
    assert (await client.get(f"/product/agents/{aid}/concurrency", headers=h)).json() == {"org_limit": None, "allocated_others": 0}
    await client.patch(f"/product/agents/{aid}", json={"voice_id": next(v for v in (await client.get("/product/voices", headers=h)).json() if v["provider"] == "Studio")["id"]}, headers=h)
    assert (await client.post(f"/product/agents/{aid}/publish", headers=h)).status_code == 200
    assert list(client.fake.concurrency.values()) == [3]  # saved on the Live copy when it went live
    client.fake.org_limit = 5
    other = (await client.post("/product/agents", json={"name": "Q", "template": "receptionist"}, headers=h)).json()["id"]
    too_many = await client.patch(f"/product/agents/{other}", json={"style": {"call_concurrency": 3}}, headers=h)
    assert too_many.status_code == 400 and too_many.json()["detail"]["code"] == "concurrency_exceeded"  # 3 are already held by the first agent, 5 in total
    assert (await client.patch(f"/product/agents/{other}", json={"style": {"call_concurrency": 2}}, headers=h)).status_code == 200
    again = await client.patch(f"/product/agents/{aid}", json={"style": {"call_concurrency": 9}}, headers=h)
    assert again.status_code == 400 and again.json()["detail"]["code"] == "concurrency_exceeded"
    await client.patch(f"/product/agents/{aid}", json={"style": {"call_concurrency": 0}}, headers=h)
    assert list(client.fake.concurrency.values()) == [None]  # empty = no limit


async def test_a_swarvo_agent_can_listen_with_assemblyai_or_deepgram(client):
    await add_swarvo(client)
    _, tok = await signup(client, "a@twjlabs.com")
    h = bearer(tok)
    opts = {e["id"]: e for e in (await client.get("/product/voices/listening", headers=h)).json()["engines"]}
    assert opts["assemblyai"]["available"] is True and opts["deepgram"]["available"] is False  # no Deepgram key yet
    assert {"hi", "ta", "te", "kn", "mr", "bn", "gu", "pa", "ur", "en", "multi"} == {l["id"] for l in opts["deepgram"]["languages"]}
    ahana = next(v for v in (await client.get("/product/voices", headers=h)).json() if v["name"] == "Ahana")
    aid = (await client.post("/product/agents", json={"name": "P", "template": "receptionist"}, headers=h)).json()["id"]
    await client.patch(f"/product/agents/{aid}", json={"voice_id": ahana["id"]}, headers=h)
    await client.patch(f"/product/agents/{aid}", json={"style": {"stt_engine": "deepgram", "stt_language": "ta"}}, headers=h)
    checks = {c["id"]: c["level"] for c in (await client.get(f"/product/agents/{aid}/readiness", headers=h)).json()}
    assert checks["voice_ready"] == "blocker"  # chosen, but the Deepgram key isn't there yet
    for bad in ({"stt_engine": "whisper"}, {"stt_language": "ml"}):
        assert (await client.patch(f"/product/agents/{aid}", json={"style": bad}, headers=h)).status_code == 400

    async with client.session_factory() as s:  # the operator adds the Deepgram key
        s.add(models.ModelProfileModel(slug="swarvo_deepgram", display_name="dg", is_active=True,
                                       config={"stt": {"provider": "deepgram", "api_key": "KEY-DG", "model": "nova-3-general", "language": "hi"}}))
        await s.commit()
    assert {e["id"]: e["available"] for e in (await client.get("/product/voices/listening", headers=h)).json()["engines"]}["deepgram"] is True
    assert (await client.post(f"/product/agents/{aid}/publish", headers=h)).status_code == 200
    ov = [o for o in client.fake.overrides.values() if o][-1]
    assert ov["stt"]["provider"] == "deepgram" and ov["stt"]["model"] == "nova-3-general" and ov["stt"]["language"] == "ta" and ov["stt"]["api_key"] == "KEY-DG"
    assert ov["tts"]["provider"] == "swarvo_tts" and ov["llm"]["provider"] == "inworld_llm"  # speaking and thinking are unchanged
    # back to AssemblyAI
    await client.patch(f"/product/agents/{aid}", json={"style": {"stt_engine": "assemblyai"}}, headers=h)
    assert (await client.post(f"/product/agents/{aid}/publish", headers=h)).status_code == 200
    assert [o for o in client.fake.overrides.values() if o][-1]["stt"]["provider"] == "assemblyai"



def test_the_echo_check_scores_a_doubled_voice_higher_than_a_clean_one():
    import numpy as np

    from api.product.tts_check import echo_score

    rng = np.random.default_rng(1)
    t = np.arange(24000 * 3) / 24000
    voice = (rng.normal(0, 1, t.size) * (1 + np.sin(2 * np.pi * 3 * t)) * 3000).astype("<i2")  # speech-like: no repeating pattern
    delay = int(0.15 * 24000)
    doubled = voice.astype(np.int32)
    doubled[delay:] += (voice[:-delay] * 0.8).astype(np.int32)
    assert echo_score(doubled.clip(-32768, 32767).astype("<i2")) > echo_score(voice) + 0.2
    assert echo_score(np.zeros(100, dtype="<i2")) == 0.0


def test_normal_speed_is_not_sent_to_the_service_at_all():
    svc = SwarvoTTSService(api_key="K", base_url="https://x.test", speed=1.0, settings=SwarvoTTSService.Settings(model="swarvo-tts-2.5", voice="Ritvik", language="hi"))
    assert svc._speed == 1.0 and abs(svc._speed - 1.0) <= 0.01  # the request body leaves "speed" out in this case (checked in the stream test below)


async def test_a_speed_of_one_leaves_the_field_out_of_the_request(unused_tcp_port):
    seen = {}

    async def stream(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        seen["first"] = json.loads(await ws.receive_str())
        await ws.send_bytes(b"\x01\x00" * 10)
        await ws.send_str(json.dumps({"type": "end"}))
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/v1/stream", stream)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    try:
        svc = SwarvoTTSService(api_key="K", base_url=f"http://127.0.0.1:{unused_tcp_port}", speed=1.0, settings=SwarvoTTSService.Settings(model="swarvo-tts-2.5", voice="Ritvik", language="hi"))
        [c async for c in svc._audio("नमस्ते")]
        assert "speed" not in seen["first"]
        await svc._close()
    finally:
        await runner.cleanup()


def test_a_sentence_is_converted_to_the_call_rate_in_one_pass_without_changing_its_length_or_pitch():
    import numpy as np

    from api.services.pipecat.swarvo_tts import resample_once

    t = np.arange(24000) / 24000  # one second of a 300 Hz tone at 24 kHz
    pcm = (np.sin(2 * np.pi * 300 * t) * 8000).astype("<i2").tobytes()
    out = np.frombuffer(resample_once(pcm, 24000, 16000), dtype="<i2")
    assert abs(len(out) - 16000) <= 2  # a second stays a second
    crossings = int(np.sum(np.diff(np.signbit(out.astype(float))) != 0))
    assert 590 <= crossings <= 610  # 300 Hz: two zero crossings per cycle, so the pitch did not move
    assert resample_once(pcm, 24000, 24000) == pcm and resample_once(b"", 24000, 16000) == b""


async def test_paced_delivery_spreads_a_sentence_over_its_playing_time(monkeypatch):
    import time

    import numpy as np
    from api.services.pipecat import swarvo_tts as mod

    monkeypatch.setattr(mod, "PACE_LEAD", 0.2)
    svc = SwarvoTTSService(api_key="K", base_url="https://x.test", settings=SwarvoTTSService.Settings(model="m", voice="Ritvik", language="hi"))
    svc._sample_rate = 16000
    pcm = (np.sin(2 * np.pi * 300 * np.arange(24000 * 1) / 24000) * 5000).astype("<i2").tobytes()  # one second at 24 kHz

    async def fake_audio(text):
        yield pcm

    svc._audio = fake_audio
    t0, stamps = time.monotonic(), []
    async for f in svc.run_tts("x", "c"):
        stamps.append(time.monotonic() - t0)
    assert stamps[0] < 0.1 and 0.6 <= stamps[-1] <= 1.2  # the first piece goes at once, the last about (1 s - 0.2 s head start) later


async def test_the_speaking_pace_slider_never_puts_a_speed_on_a_swarvo_voice(client):
    await add_swarvo(client)
    _, tok = await signup(client, "a@twjlabs.com")
    h = bearer(tok)
    ahana = next(v for v in (await client.get("/product/voices", headers=h)).json() if v["name"] == "Ahana")
    aid = (await client.post("/product/agents", json={"name": "P", "template": "receptionist"}, headers=h)).json()["id"]
    await client.patch(f"/product/agents/{aid}", json={"voice_id": ahana["id"]}, headers=h)
    for pace in (0.75, 1.05, 1.25, 1.5, 1.75):
        await client.patch(f"/product/agents/{aid}", json={"style": {"pace": pace}}, headers=h)
        assert "speed" not in [o for o in client.fake.overrides.values() if o][-1]["tts"]



async def test_no_speed_is_ever_sent_to_the_service(unused_tcp_port):
    seen = []

    async def stream(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        seen.append(json.loads(await ws.receive_str()))
        await ws.send_bytes(b"\x01\x00" * 10)
        await ws.send_str(json.dumps({"type": "end"}))
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/v1/stream", stream)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    try:
        for speed in (1.05, 0.95, 1.2):
            svc = SwarvoTTSService(api_key="K", base_url=f"http://127.0.0.1:{unused_tcp_port}", speed=speed, settings=SwarvoTTSService.Settings(model="m", voice="Ritvik", language="hi"))
            [c async for c in svc._audio("x")]
            await svc._close()
        assert ["speed" in b for b in seen] == [False, False, False]  # never sent, whatever speed the settings hold
    finally:
        await runner.cleanup()


def test_language_choices_are_cleaned_to_at_most_two_known_languages():
    from api.product import style

    assert style.clean({"languages": ["Hinglish", "Marathi", "Tamil"]})["languages"] == ["Hindi", "English"]  # the old Hinglish choice means Hindi and English
    assert style.clean({"languages": ["Klingon", "Tamil", "Hindi", "English"]})["languages"] == ["Tamil", "Hindi"]
    assert style.clean({"languages": []})["languages"] == []
    with pytest.raises(ValueError):
        style.clean({"languages": "Hindi"})


def test_the_language_rule_names_each_languages_own_script():
    from api.product import style

    both = style.language_rule(["Hindi", "English"])
    assert "Devanagari" in both and "Latin letters" in both and "never write Hindi in English letters" in both and "start in Hindi" in both
    tamil = style.language_rule(["Tamil"])
    assert "Tamil script" in tamil and "You speak Tamil." in tamil
    mr_gu = style.language_rule(["Marathi", "Gujarati"])
    assert "Marathi in Devanagari" in mr_gu and "Gujarati in Gujarati script" in mr_gu
    assert style.language_rule([]) == "" and style.language_rule(None) == ""


async def test_an_agents_instructions_get_its_languages_and_scripts(client):
    _, tok = await signup(client, "a@twjlabs.com")
    h = bearer(tok)
    aid = (await client.post("/product/agents", json={"name": "P", "template": "receptionist"}, headers=h)).json()["id"]
    assert "Devanagari" not in (await client.get(f"/product/agents/{aid}", headers=h)).json()["prompt"]
    await client.patch(f"/product/agents/{aid}", json={"style": {"languages": ["Hindi", "English", "Tamil"]}}, headers=h)
    a = (await client.get(f"/product/agents/{aid}", headers=h)).json()
    assert a["style"]["languages"] == ["Hindi", "English"]  # a third is not kept
    assert "Hindi in Devanagari" in a["prompt"] and "English in Latin letters" in a["prompt"] and "Tamil" not in a["prompt"]
    await client.patch(f"/product/agents/{aid}", json={"style": {"languages": ["Telugu"]}}, headers=h)
    assert "Telugu in Telugu script" in (await client.get(f"/product/agents/{aid}", headers=h)).json()["prompt"]


async def test_a_swarvo_agent_has_a_voice_mode_and_chat_level(client):
    await add_swarvo(client)
    _, tok = await signup(client, "a@twjlabs.com")
    h = bearer(tok)
    ahana = next(v for v in (await client.get("/product/voices", headers=h)).json() if v["name"] == "Ahana")
    aid = (await client.post("/product/agents", json={"name": "P", "template": "receptionist"}, headers=h)).json()["id"]
    await client.patch(f"/product/agents/{aid}", json={"voice_id": ahana["id"]}, headers=h)

    async def tts_for(style):
        await client.patch(f"/product/agents/{aid}", json={"style": style}, headers=h)
        return [o for o in client.fake.overrides.values() if o][-1]["tts"]

    t = await tts_for({"tts_mode": "chat", "tts_chat_level": "heavy"})
    assert t["mode"] == "chat" and t["chat_level"] == "heavy"
    t = await tts_for({"tts_mode": "read"})
    assert t["mode"] == "read"
    for bad in ({"tts_mode": "shout"}, {"tts_chat_level": "extreme"}):
        assert (await client.patch(f"/product/agents/{aid}", json={"style": bad}, headers=h)).status_code == 400


@pytest.mark.parametrize("mode,level,sent", [("chat", "heavy", "heavy"), ("chat", "light", "light"), ("chat", "normal", None), ("read", "heavy", None)])
async def test_chat_level_is_only_sent_in_chat_mode_and_when_not_the_default(mode, level, sent, unused_tcp_port):
    seen = {}

    async def stream(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        seen["first"] = json.loads(await ws.receive_str())
        await ws.send_str(json.dumps({"type": "end"}))
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/v1/stream", stream)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    try:
        svc = SwarvoTTSService(api_key="K", base_url=f"http://127.0.0.1:{unused_tcp_port}", mode=mode, chat_level=level, settings=SwarvoTTSService.Settings(model="m", voice="Ritvik", language="hi"))
        [c async for c in svc._audio("x")]
        await svc._close()
        assert seen["first"]["mode"] == mode and seen["first"].get("chat_level") == sent
    finally:
        await runner.cleanup()


# ---------- swarvo-tts is "coming soon" until the owner switches it on ----------
async def _switch(client, **setting):
    from sqlalchemy import delete

    async with client.session_factory() as s:
        await s.execute(delete(product_models.ProductPlatformSettingModel))
        s.add(product_models.ProductPlatformSettingModel(key="swarvo_tts", value={"everyone": False, "workspaces": [], **setting}))
        await s.commit()


async def test_swarvo_voices_are_coming_soon_until_the_owner_turns_them_on(client):
    await add_swarvo(client)
    await _switch(client)
    _, tok = await signup(client, "a@x.com")
    h = bearer(tok)
    rows = [v for v in (await client.get("/product/voices", headers=h)).json() if v["provider"] == "Swarvo"]
    assert len(rows) == 20 and all(v["available"] is False and v["has_sample"] is False for v in rows)  # listed, greyed out, "coming soon"
    aid = (await client.post("/product/agents", json={"name": "P", "template": "receptionist"}, headers=h)).json()["id"]
    r = await client.patch(f"/product/agents/{aid}", json={"voice_id": rows[0]["id"]}, headers=h)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "voice_coming_soon"
    assert (await client.get(f"/product/voices/{rows[0]['id']}/sample", headers=h)).status_code in (404, 502)
    pricing = (await client.get("/product/billing/pricing", headers=h)).json()
    assert [d for d in pricing["voice_discounts"] if d["id"] == "swarvo"] == [{"id": "swarvo", "label": "swarvo-tts 2.5 voices", "percent": 20, "available": False}]


async def test_the_owner_can_switch_swarvo_on_for_one_workspace_or_everyone(client, monkeypatch):
    from sqlalchemy import select

    from api.db.models import UserModel

    await add_swarvo(client)
    await _switch(client)
    cust = bearer((await signup(client, "cust@x.com"))[1])
    owner = bearer((await signup(client, "boss@twjlabs.com"))[1])
    monkeypatch.setenv("PRODUCT_ADMIN_EMAILS", "boss@twjlabs.com")
    async with client.session_factory() as s:
        u = (await s.execute(select(UserModel).where(UserModel.email == "boss@twjlabs.com"))).scalar_one()
        u.is_superuser = True
        await s.commit()
    assert (await client.put("/product/admin/swarvo-tts", headers=cust, json={"everyone": True})).status_code == 403
    wid = (await client.get("/product/admin/workspaces?q=cust@x.com", headers=owner)).json()["workspaces"][0]["id"]
    assert (await client.get(f"/product/admin/workspaces/{wid}", headers=owner)).json()["swarvo_tts"] is False

    assert (await client.put(f"/product/admin/workspaces/{wid}/swarvo-tts", headers=owner, json={"enabled": True})).json()["swarvo_tts"] is True
    mine = [v for v in (await client.get("/product/voices", headers=cust)).json() if v["provider"] == "Swarvo"]
    assert all(v["available"] for v in mine)
    other = bearer((await signup(client, "other@x.com"))[1])
    assert not any(v["available"] for v in (await client.get("/product/voices", headers=other)).json() if v["provider"] == "Swarvo")  # only the chosen workspace
    st = (await client.get("/product/admin/swarvo-tts", headers=owner)).json()
    assert st["everyone"] is False and [w["id"] for w in st["workspaces"]] == [wid] and st["discount_percent"] == 20

    await client.put(f"/product/admin/workspaces/{wid}/swarvo-tts", headers=owner, json={"enabled": False})
    assert not any(v["available"] for v in (await client.get("/product/voices", headers=cust)).json() if v["provider"] == "Swarvo")
    await client.put("/product/admin/swarvo-tts", headers=owner, json={"everyone": True})
    assert all(v["available"] for v in (await client.get("/product/voices", headers=other)).json() if v["provider"] == "Swarvo")


def test_calls_spoken_with_swarvo_tts_cost_twenty_percent_less(monkeypatch):
    from api.services.billing import voice_discount as vd

    swarvo = {"tts": {"SwarvoTTSService#0|||swarvo-tts-2.5": {"characters": 100}}}
    assert vd.multiplier_for_usage(swarvo) == 0.8
    assert vd.multiplier_for_usage({"tts": {"MurfTTSService#0|||falcon-2.1": 100}}) == 1.0 and vd.multiplier_for_usage({}) == 1.0 and vd.multiplier_for_usage(None) == 1.0
    monkeypatch.setenv("SWARVO_TTS_DISCOUNT_PERCENT", "35")
    assert vd.multiplier_for_usage(swarvo) == 0.65
    monkeypatch.setenv("SWARVO_TTS_DISCOUNT_PERCENT", "0")
    assert vd.multiplier_for_usage(swarvo) == 1.0


async def test_live_hand_off_starts_before_the_sentence_is_finished_and_matches_the_whole_sentence(unused_tcp_port):
    import asyncio
    import time

    import numpy as np

    sec = (np.sin(np.arange(24000) / 7) * 8000).astype("<i2").tobytes()  # one second of tone at 24 kHz
    done = {}

    async def stream(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.receive_str()
        for _ in range(3):
            await ws.send_bytes(sec)
            await asyncio.sleep(0.4)
        done["at"] = time.monotonic()
        await ws.send_str(json.dumps({"type": "end"}))
        await ws.close()
        return ws

    app = web.Application()
    app.router.add_get("/v1/stream", stream)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", unused_tcp_port).start()
    try:
        svc = SwarvoTTSService(api_key="K", base_url=f"http://127.0.0.1:{unused_tcp_port}", settings=SwarvoTTSService.Settings(model="swarvo-tts-2.5", voice="Ahana", language="hi-IN"))
        first_at, live = None, bytearray()
        async for piece, _ in svc._live_pieces("नमस्ते", 16000):
            first_at = first_at or time.monotonic()
            live.extend(piece)
        assert first_at < done["at"] - 0.5  # the first piece left long before the service finished
        whole = bytearray()
        async for piece, _ in svc._lump_pieces("नमस्ते", 16000):
            whole.extend(piece)
        assert abs(len(live) - len(whole)) <= 64  # three seconds either way (a converter may differ by a few samples)
    finally:
        await runner.cleanup()
