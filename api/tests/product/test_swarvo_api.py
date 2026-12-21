"""Swarvo API: the owner's price list and promotions, speech made in the app and through an API key, what it costs, and a person's main product."""

import io
import wave
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select

from api.db import product_models
from api.db.models import UserModel
from api.product import swarvo_api
from api.tests.product.support import bearer, make_client, signup


def wav(seconds: float) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\0\0" * int(8000 * seconds))
    return b.getvalue()


@pytest_asyncio.fixture
async def client(monkeypatch):
    money = {"balance": 100.0, "taken": []}

    async def balance(org):
        return money["balance"]

    async def take(org, amount, description, key):
        money["taken"].append(amount)

    async def synth(session, *a):
        return wav(30)

    monkeypatch.setattr(swarvo_api, "balance_of", balance)
    monkeypatch.setattr(swarvo_api, "take_money", take)
    monkeypatch.setattr(swarvo_api, "synthesize", synth)
    async with make_client(monkeypatch) as c:
        monkeypatch.setenv("PRODUCT_VOICE_ENGINES", "inworld,swarvo")
        async with c.session_factory() as s:
            s.add(product_models.ProductPlatformSettingModel(key="swarvo_tts", value={"everyone": True, "workspaces": []}))
            await s.commit()
        c.money = money
        c.mp = monkeypatch
        yield c


async def person(client, email="a@twjlabs.com"):
    _, tok = await signup(client, email)
    if email.startswith("boss@"):
        client.mp.setenv("PRODUCT_ADMIN_EMAILS", email)
        async with client.session_factory() as s:
            u = (await s.execute(select(UserModel).where(UserModel.email == email))).scalar_one()
            u.is_superuser = True
            await s.commit()
    return bearer(tok)


SAY = {"text": "Namaste, kaise ho?", "voice": "Ahana", "lang": "hi"}
STEPS = [{"from_minutes": 0, "rate": 4}, {"from_minutes": 1, "rate": 2}]


async def set_prices(client, h, steps=STEPS, promos=()):
    return await client.put("/product/admin/swarvo-api-pricing", json={"steps": steps, "promos": list(promos)}, headers=h)


async def test_only_the_owner_edits_prices_and_bad_lists_are_refused(client):
    h, boss = await person(client), await person(client, "boss@twjlabs.com")
    assert (await set_prices(client, h)).status_code in (403, 404)
    assert (await set_prices(client, boss, steps=[{"from_minutes": 5, "rate": 2}])).status_code == 400
    assert (await set_prices(client, boss, promos=[{"name": "x", "rate": 1, "start": "2030-02-02", "end": "2030-01-01"}])).status_code == 400
    assert (await set_prices(client, boss)).status_code == 200
    assert (await client.get("/product/swarvo-api/pricing", headers=h)).json()["your_rate"] == 4


async def test_speech_is_charged_by_length_and_the_price_drops_with_usage(client):
    h, boss = await person(client), await person(client, "boss@twjlabs.com")
    await set_prices(client, boss)
    for _ in range(3):
        r = await client.post("/product/swarvo-api/tts", json=SAY, headers=h)
        assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert client.money["taken"] == [2.0, 2.0, 1.0]  # 30s at ₹4, 30s at ₹4, then a minute is used so ₹2
    u = (await client.get("/product/swarvo-api/usage", headers=h)).json()
    assert u["totals"] == {"minutes": 1.5, "cost": 5.0, "requests": 3, "characters": 3 * len(SAY["text"])}


async def test_a_low_wallet_is_refused_before_anything_is_made(client):
    h = await person(client)
    client.money["balance"] = 0
    r = await client.post("/product/swarvo-api/tts", json=SAY, headers=h)
    assert r.status_code == 402 and client.money["taken"] == []


@pytest.mark.parametrize("promo,rate", [
    ({}, 1),
    ({"end": "today"}, 1),
    ({"end": "yesterday"}, 4),
    ({"start": "tomorrow"}, 4),
    ({"active": False}, 4),
    ({"after_minutes": 10}, 4),
    ({"up_to_minutes": 10}, 1),
    ({"rate": 9}, 4),  # a promotion never makes it dearer
])
async def test_promotions(client, promo, rate):
    day = {"yesterday": -1, "today": 0, "tomorrow": 1}
    p = {"name": "Winter", "rate": 1, **{k: (str(swarvo_api.today() + timedelta(days=day[v])) if v in day else v) for k, v in promo.items()}}
    h, boss = await person(client), await person(client, "boss@twjlabs.com")
    assert (await set_prices(client, boss, promos=[p])).status_code == 200
    assert (await client.get("/product/swarvo-api/pricing", headers=h)).json()["your_rate"] == rate


async def test_a_usage_promotion_ends_once_the_minutes_are_used(client):
    h, boss = await person(client), await person(client, "boss@twjlabs.com")
    await set_prices(client, boss, steps=[{"from_minutes": 0, "rate": 4}], promos=[{"name": "First minute", "rate": 1, "up_to_minutes": 1}])
    for _ in range(3):
        assert (await client.post("/product/swarvo-api/tts", json=SAY, headers=h)).status_code == 200
    assert client.money["taken"] == [0.5, 0.5, 2.0]


async def test_api_keys_make_speech_and_nothing_else(client):
    h = await person(client)
    made = await client.post("/product/swarvo-api/keys", json={"name": "server"}, headers=h)
    assert made.status_code == 201
    raw = made.json()["key"]
    assert raw.startswith("sk_tts_")
    kh = {"Authorization": f"Bearer {raw}"}
    r = await client.post("/public/tts", json=SAY, headers=kh)
    assert r.status_code == 200 and r.content[:4] == b"RIFF" and r.headers["x-audio-seconds"] == "30"
    assert (await client.get("/public/calls", headers=kh)).status_code == 401  # it can't read the account
    read = (await client.post("/product/developers/keys", json={"name": "reader"}, headers=h)).json()["key"]
    assert (await client.post("/public/tts", json=SAY, headers={"Authorization": f"Bearer {read}"})).status_code == 401  # and a read key can't spend
    listed = (await client.get("/product/swarvo-api/keys", headers=h)).json()
    assert [k["name"] for k in listed] == ["server"] and listed[0]["key"] is None
    assert (await client.delete(f"/product/swarvo-api/keys/{made.json()['id']}", headers=h)).status_code == 204
    assert (await client.post("/public/tts", json=SAY, headers=kh)).status_code == 401


async def test_the_main_product_is_remembered(client):
    h = await person(client)
    assert (await client.get("/product/me", headers=h)).json()["home_product"] is None
    assert (await client.put("/product/swarvo-api/home", json={"home": True}, headers=h)).status_code == 200
    assert (await client.get("/product/me", headers=h)).json()["home_product"] == "api"


async def test_streamed_speech_plays_as_it_is_made_and_is_charged_for_what_was_sent(client):
    from types import SimpleNamespace

    from api.product import deps, models_config

    async def profile(session, name):
        return SimpleNamespace(config={"tts": {"base_url": "https://tts.test", "api_key": "k"}})

    async def pieces(base, key, **kw):
        for _ in range(3):
            yield b"\x01\x00" * 24000  # one second each

    client.mp.setattr(models_config, "engine_profile", profile)
    client.mp.setattr(swarvo_api, "upstream_pcm", pieces)
    client.mp.setattr(deps, "session_factory", lambda: client.session_factory)
    h = await person(client)
    raw = (await client.post("/product/swarvo-api/keys", json={"name": "s"}, headers=h)).json()["key"]
    r = await client.post("/public/tts/stream", json=SAY, headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 200 and r.headers["x-sample-rate"] == "24000" and len(r.content) == 3 * 48000
    usage = (await client.get("/product/swarvo-api/usage", headers=h)).json()
    assert usage["totals"]["requests"] == 1 and round(usage["totals"]["minutes"], 2) == 0.05
    assert client.money["taken"] and abs(client.money["taken"][-1] - 3 / 60 * (await client.get("/product/swarvo-api/pricing", headers=h)).json()["your_rate"]) < 0.01


async def test_a_stream_that_fails_before_any_audio_is_a_clean_error(client):
    from types import SimpleNamespace

    from api.product import models_config

    async def profile(session, name):
        return SimpleNamespace(config={"tts": {"base_url": "https://tts.test", "api_key": "k"}})

    async def broken(base, key, **kw):
        raise RuntimeError("down")
        yield b""

    client.mp.setattr(models_config, "engine_profile", profile)
    client.mp.setattr(swarvo_api, "upstream_pcm", broken)
    h = await person(client)
    raw = (await client.post("/product/swarvo-api/keys", json={"name": "s"}, headers=h)).json()["key"]
    r = await client.post("/public/tts/stream", json=SAY, headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 502 and r.json()["detail"]["code"] == "tts_unavailable"


async def test_every_service_language_is_accepted_and_the_openai_format_works(client):
    from api.product import models_config

    assert set(swarvo_api.LANGS) == {"hi", "en", "bn", "ta", "te", "mr", "gu", "kn", "ml", "pa", "or", "as"}
    assert models_config.swarvo_language(["Tamil", "English"], "hi") == "ta" and models_config.swarvo_language(["Urdu"], "hi") == "hi" and models_config.swarvo_language(None, "hi") == "hi"
    h = await person(client)
    raw = (await client.post("/product/swarvo-api/keys", json={"name": "o"}, headers=h)).json()["key"]
    kh = {"Authorization": f"Bearer {raw}"}
    voices = (await client.get("/public/tts/voices", headers=kh)).json()["voices"]
    r = await client.post("/public/audio/speech", json={"model": "swarvo-tts-3", "input": "வணக்கம்", "voice": voices[0].lower(), "response_format": "wav", "language": "ta", "speed": 3}, headers=kh)
    assert r.status_code == 200 and r.content[:4] == b"RIFF"
    bad = await client.post("/public/audio/speech", json={"input": "hi", "voice": voices[0], "response_format": "mp3"}, headers=kh)
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "unsupported_format"


async def test_recommended_swarvo_voices_come_first_and_are_marked(client):
    h = await person(client)
    voices = (await client.get("/product/swarvo-api/tts/voices", headers=h)).json()["voices"]
    rec = [v["name"] for v in voices if v["recommended"]]
    assert rec[0:1] and "Tanushree" in rec and len(rec) == 5
    assert [v["recommended"] for v in voices][: len(rec)] == [True] * len(rec)  # all of them at the top


class _Outbox:
    enabled = True

    def __init__(self):
        self.sent = []

    async def send(self, to, subject, text, html=None):
        self.sent.append((to, subject, text))
        return True


async def test_welcome_email_when_the_api_is_chosen_and_one_usage_email_after_a_lot_of_text(client):
    from api.product import emailer

    box = _Outbox()
    client.mp.setattr(emailer, "_mailer", box)
    client.mp.setenv("PRODUCT_TTS_NUDGE_CHARS", "60")
    h = await person(client)
    assert (await client.post("/product/swarvo-api/welcome", headers=h)).json() == {"sent": True}
    assert (await client.post("/product/swarvo-api/welcome", headers=h)).json() == {"sent": False}  # once only
    assert len(box.sent) == 1 and "Welcome" in box.sent[0][1] and "/swarvo-api/keys" in box.sent[0][2]
    voice = (await client.get("/product/swarvo-api/tts/voices", headers=h)).json()["voices"][0]["name"]
    short = {**SAY, "text": "a" * 30}
    await client.post("/product/swarvo-api/tts", json=short, headers=h)
    assert len(box.sent) == 1  # 30 characters: not yet
    await client.post("/product/swarvo-api/tts", json={**short, "text": "b" * 40}, headers=h)
    assert len(box.sent) == 2 and "70 characters" in box.sent[1][1] and "/billing" in box.sent[1][2]
    await client.post("/product/swarvo-api/tts", json=short, headers=h)
    assert len(box.sent) == 2  # and never again


async def test_platform_lists_need_the_token_and_show_usage_and_signups(client):
    h = await person(client)
    await client.post("/product/swarvo-api/tts", json={**SAY, "text": "a" * 50}, headers=h)
    assert (await client.get("/admin/usage")).status_code == 404  # no token set: the address does not exist
    client.mp.setenv("PLATFORM_ADMIN_TOKEN", "t" * 32)
    assert (await client.get("/admin/usage")).status_code == 401
    assert (await client.get("/admin/usage", headers={"Authorization": "Bearer wrong"})).status_code == 401
    ok = {"Authorization": "Bearer " + "t" * 32}
    rows = (await client.get("/admin/usage", headers=ok)).json()
    assert len(rows) == 1 and rows[0]["characters_total"] == 50 and rows[0]["characters_yesterday"] == 0 and rows[0]["topup_url"].endswith("/billing") and "@" in rows[0]["email"]
    new = (await client.get("/admin/signups", headers=ok)).json()
    assert len(new) == 1 and new[0]["email"] == rows[0]["email"] and new[0]["source"] == "app" and new[0]["company"]
    assert (await client.get("/admin/signups?since=2999-01-01T00:00:00Z", headers=ok)).json() == []


async def test_utm_tags_are_saved_once_for_a_new_account_and_shown_to_the_owner_lists(client):
    h = await person(client)
    tags = {"source": "Reddit", "medium": "paid", "campaign": "launch", "landing": "api.swarvoai.com/"}
    assert (await client.post("/product/auth/attribution", json=tags, headers=h)).json() == {"saved": True}
    assert (await client.post("/product/auth/attribution", json={"source": "google"}, headers=h)).json() == {"saved": False}  # first touch wins
    client.mp.setenv("PLATFORM_ADMIN_TOKEN", "t" * 32)
    ok = {"Authorization": "Bearer " + "t" * 32}
    row = (await client.get("/admin/signups", headers=ok)).json()[0]
    assert (row["utm_source"], row["utm_medium"], row["utm_campaign"]) == ("reddit", "paid", "launch")


async def test_support_bot_finds_a_customer_by_verified_whatsapp_number_and_is_token_guarded(client):
    from api.db.product_models import ProductUserProfileModel

    h = await person(client)
    async with client.session_factory() as s:
        p = (await s.execute(select(ProductUserProfileModel))).scalars().first()
        p.verified_phone = "919876543210"
        await s.commit()
    assert (await client.get("/support-bot/customer?phone=9876543210")).status_code == 404  # no token set
    client.mp.setenv("PLATFORM_SUPPORT_TOKEN", "s" * 32)
    assert (await client.get("/support-bot/customer?phone=9876543210", headers={"Authorization": "Bearer " + "t" * 32})).status_code == 401
    ok = {"Authorization": "Bearer " + "s" * 32}
    d = (await client.get("/support-bot/customer?phone=%2B91%2098765%2043210", headers=ok)).json()
    assert d["found"] and "wallet" in d and "payments" in d and "numbers" in d and d["customer"]["email"].count("•") >= 1 and "@" in d["customer"]["email"]
    assert not {"password_hash", "totp_secret", "key_hash", "otp_hash"} & set(str(d).replace("'", " ").split())
    assert (await client.get("/support-bot/customer?phone=9000000000", headers=ok)).json()["found"] is False
    assert (await client.get("/support-bot/customer?phone=12", headers=ok)).status_code == 422


async def test_support_bot_email_lookup_gives_only_basic_facts(client):
    await person(client, "Dana@Example.com")
    client.mp.setenv("PLATFORM_SUPPORT_TOKEN", "s" * 32)
    assert (await client.get("/support-bot/account?email=dana@example.com")).status_code == 401  # no token sent
    ok = {"Authorization": "Bearer " + "s" * 32}
    d = (await client.get("/support-bot/account?email=DANA@example.com", headers=ok)).json()
    assert d["exists"] and "dana" not in d["email"] and "@example.com" in d["email"]
    assert not {"payments", "invoices", "numbers", "wallet", "text_to_speech"} & set(d)
    assert (await client.get("/support-bot/account?email=nobody@example.com", headers=ok)).json()["exists"] is False
