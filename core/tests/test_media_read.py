"""The bot hears voice messages (Gemini transcription) and sees photos (engine.media_read)."""

import base64
import dataclasses

import pytest
from engine_fakes import ADMIN_PHONE, CLIENT_JID, env, make_msg  # noqa: F401
from httpx import AsyncClient

from iler.engine import handler, media_read
from iler.llm import transcribe
from iler.llm.anthropic_provider import AnthropicProvider
from iler.llm.base import ChatImage, ChatMessage, LlmResponse
from iler.llm.fake import FakeLLM
from iler.llm.openai_provider import to_openai_messages
from iler.settings_models import PHOTO_MESSAGE_DEFAULT, VOICE_MESSAGE_DEFAULT
from iler.whatsapp.evolution import EvolutionError
from iler.whatsapp.parse import parse_upsert

OWNER = {"email": "owner@salon.kz", "password": "owner-pass-123", "name": "Owner"}
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64
OGG = b"OggS" + b"\x00" * 64
HEARD = "Сәлеметсіз бе! Ертең кешке маникюрге жазылуға бола ма?"


def _media_msg(kind: str, msg_id: str, *, text: str = "", **extra):
    media = {"type": kind, "mimetype": "image/jpeg" if kind == "image" else "audio/ogg; codecs=opus", **extra,
             "wa": {"key": {"id": msg_id, "remoteJid": CLIENT_JID, "fromMe": False},
                    "message": {f"{kind}Message": {"mediaKey": "a2V5", "directPath": "/v/x"}}}}
    return dataclasses.replace(make_msg(text, evo_id=msg_id), media=media)


@pytest.fixture
def hears(monkeypatch):
    monkeypatch.setattr(transcribe, "available", lambda: True)


async def _media(pool, evo_id):
    return await pool.fetchval("SELECT media FROM messages WHERE evo_message_id = $1", evo_id)


async def _conv(pool):
    return await pool.fetchrow("SELECT * FROM conversations WHERE chat_jid = $1", CLIENT_JID)


# --- voice ---------------------------------------------------------------------------------------------

async def test_voice_is_transcribed_and_answered(env, pool, hears):
    env.llm = FakeLLM([LlmResponse(text=HEARD)], default="Иә, болады! Сағат нешеде ыңғайлы?")
    env.gw.media["V1"] = (OGG, "audio/ogg")
    await handler.handle_incoming(_media_msg("audio", "V1", seconds=4))
    await env.idle()
    assert env.gw.downloads == ["V1"]
    # 1st call: the transcription (Gemini model, the audio passed inline), 2nd: the reply
    heard_call, reply_call = env.llm.calls
    assert heard_call["model"] == "gemini-3.8-flash"
    [m] = heard_call["messages"]
    assert m.images == [ChatImage(mime="audio/ogg", data=OGG)] and "казахский" in m.content
    user = [m.content for m in reply_call["messages"] if m.role == "user"]
    assert f"[голосовое сообщение, расшифровка] {HEARD}" in user[-1]
    assert env.gw.texts(CLIENT_JID) == ["Иә, болады! Сағат нешеде ыңғайлы?"]
    stored = await _media(pool, "V1")
    assert stored["transcript"] == HEARD and stored["seconds"] == 4
    assert (await pool.fetchval("SELECT count(*) FROM ai_requests WHERE provider = 'gemini'")) >= 1


async def test_transcript_is_not_paid_twice(env, pool, hears):
    env.llm = FakeLLM([LlmResponse(text=HEARD)], default="Ок")
    env.gw.media["V1"] = (OGG, "audio/ogg")
    await handler.handle_incoming(_media_msg("audio", "V1", seconds=4))
    await env.idle()
    await handler.handle_incoming(make_msg("и ещё педикюр"))
    await env.idle()
    assert env.gw.downloads == ["V1"]
    assert len(env.llm.calls) == 3  # transcription + two replies
    user = [m.content for m in env.llm.calls[-1]["messages"] if m.role == "user"]
    assert any(HEARD in u for u in user)


async def test_long_voice_falls_back_to_ask_text(env, pool, hears):
    await handler.handle_incoming(_media_msg("audio", "V2", seconds=media_read.VOICE_MAX_SECONDS + 1))
    await env.idle()
    assert env.gw.texts(CLIENT_JID) == [VOICE_MESSAGE_DEFAULT]
    assert env.llm.calls == [] and env.gw.downloads == []
    assert (await _media(pool, "V2"))["transcript_failed"] == "too_long"


async def test_download_error_falls_back_to_ask_text(env, pool, hears):
    await handler.handle_incoming(_media_msg("audio", "V3", seconds=3))  # gw.media has no V3: download fails
    await env.idle()
    assert env.gw.texts(CLIENT_JID) == [VOICE_MESSAGE_DEFAULT]
    assert (await _media(pool, "V3"))["transcript_failed"] == "error"


async def test_silence_falls_back_to_ask_text(env, pool, hears):
    env.llm = FakeLLM([LlmResponse(text=transcribe.NO_SPEECH)], default="не должен ответить")
    env.gw.media["V4"] = (OGG, "audio/ogg")
    await handler.handle_incoming(_media_msg("audio", "V4", seconds=2))
    await env.idle()
    assert env.gw.texts(CLIENT_JID) == [VOICE_MESSAGE_DEFAULT]
    assert (await _media(pool, "V4"))["transcript_failed"] == "no_speech"


async def test_without_gemini_the_old_way(env, pool):
    # tests have no Gemini key: transcription is not available
    env.gw.media["V5"] = (OGG, "audio/ogg")
    await handler.handle_incoming(_media_msg("audio", "V5", seconds=2))
    await env.idle()
    assert env.gw.texts(CLIENT_JID) == [VOICE_MESSAGE_DEFAULT]
    assert env.gw.downloads == [] and env.llm.calls == []
    assert "transcript_failed" not in (await _media(pool, "V5"))


async def test_ask_text_mode_does_not_transcribe(env, pool, hears):
    await env.set_bot(voice_mode="ask_text")
    env.gw.media["V6"] = (OGG, "audio/ogg")
    await handler.handle_incoming(_media_msg("audio", "V6", seconds=2))
    await env.idle()
    assert env.gw.texts(CLIENT_JID) == [VOICE_MESSAGE_DEFAULT] and env.gw.downloads == []


async def test_transcription_without_coins_hands_over(env, pool, hears, monkeypatch):
    from iler import usage

    async def broke(*a, **k):
        raise usage.CoinsExhausted()

    monkeypatch.setattr(transcribe, "transcribe", broke)
    env.gw.media["V7"] = (OGG, "audio/ogg")
    await handler.handle_incoming(_media_msg("audio", "V7", seconds=2))
    await env.idle()
    assert (await _conv(pool))["status"] == "needs_operator"
    assert env.llm.calls == []


async def test_transcribe_rejects_huge_audio():
    with pytest.raises(transcribe.TranscribeError):
        await transcribe.transcribe(b"0" * (transcribe.MAX_AUDIO_BYTES + 1), "audio/ogg", None, None)


# --- photo ---------------------------------------------------------------------------------------------

async def test_photo_is_seen_by_the_model(env, pool):
    env.llm = FakeLLM(default="Вижу трещину на экране. Замену подскажет мастер после осмотра.")
    env.gw.media["P1"] = (JPEG, "image/jpeg")
    await handler.handle_incoming(_media_msg("image", "P1", text="сколько будет стоить?"))
    await env.idle()
    [call] = env.llm.calls
    last = call["messages"][-1]
    assert last.role == "user" and last.images == [ChatImage(mime="image/jpeg", data=JPEG)]
    assert "[изображение] сколько будет стоить?" in last.content
    assert env.gw.texts(CLIENT_JID) == ["Вижу трещину на экране. Замену подскажет мастер после осмотра."]
    assert (await _conv(pool))["status"] == "active"
    assert "seen" not in (await _media(pool, "P1"))  # the mark is never stored


async def test_photo_burst_goes_with_one_turn(env, pool):
    env.gw.media["P1"] = (JPEG, "image/jpeg")
    env.gw.media["P2"] = (JPEG, "image/png")
    await handler.handle_incoming(_media_msg("image", "P1"))
    await handler.handle_incoming(_media_msg("image", "P2", text="вот так"))
    await env.idle()
    [call] = env.llm.calls
    assert [i.mime for i in call["messages"][-1].images] == ["image/jpeg", "image/png"]


async def test_unreadable_photo_falls_back_to_handover(env, pool):
    await env.set_notify(admin_phones=[ADMIN_PHONE])
    await handler.handle_incoming(_media_msg("image", "P9"))  # download fails
    await env.idle()
    assert env.gw.texts(CLIENT_JID) == [PHOTO_MESSAGE_DEFAULT]
    assert (await _conv(pool))["status"] == "needs_operator"
    assert env.llm.calls == []


async def test_too_many_photos_go_to_the_operator(env, pool):
    for i in range(media_read.MAX_IMAGES + 1):
        env.gw.media[f"P{i}"] = (JPEG, "image/jpeg")
        await handler.handle_incoming(_media_msg("image", f"P{i}"))
    await env.idle()
    assert env.gw.texts(CLIENT_JID) == [PHOTO_MESSAGE_DEFAULT] and env.llm.calls == []


async def test_video_is_not_read(env, pool):
    await handler.handle_incoming(dataclasses.replace(make_msg(""), media={"type": "video"}))
    await env.idle()
    assert env.gw.texts(CLIENT_JID) == [PHOTO_MESSAGE_DEFAULT]
    assert (await _conv(pool))["status"] == "needs_operator"


async def test_handover_mode_does_not_download(env, pool):
    await env.set_bot(photo_mode="handover")
    env.gw.media["P1"] = (JPEG, "image/jpeg")
    await handler.handle_incoming(_media_msg("image", "P1"))
    await env.idle()
    assert env.gw.downloads == [] and env.gw.texts(CLIENT_JID) == [PHOTO_MESSAGE_DEFAULT]


async def test_wrong_photo_type_is_not_passed(env, pool):
    env.gw.media["P1"] = (b"%PDF", "application/pdf")
    await handler.handle_incoming(_media_msg("image", "P1"))
    await env.idle()
    assert env.llm.calls == [] and env.gw.texts(CLIENT_JID) == [PHOTO_MESSAGE_DEFAULT]


# --- parsing, API ----------------------------------------------------------------------------------------

def test_parse_keeps_download_handle_without_thumbnail():
    m = parse_upsert({"event": "messages.upsert", "data": {
        "key": {"remoteJid": CLIENT_JID, "fromMe": False, "id": "AUD1"}, "pushName": "А",
        "message": {"audioMessage": {"url": "https://mmg/x", "mimetype": "audio/ogg; codecs=opus", "seconds": 5,
                                     "ptt": True, "mediaKey": "a2V5", "directPath": "/v/x", "waveform": "AAAA",
                                     "jpegThumbnail": "big"}},
        "messageTimestamp": 1_700_000_000}})
    assert m.media["type"] == "audio" and m.media["seconds"] == 5
    wa = m.media["wa"]
    assert wa["key"] == {"id": "AUD1", "remoteJid": CLIENT_JID, "fromMe": False}
    assert wa["message"]["audioMessage"]["mediaKey"] == "a2V5"
    assert "waveform" not in wa["message"]["audioMessage"] and "jpegThumbnail" not in wa["message"]["audioMessage"]
    doc = parse_upsert({"event": "messages.upsert", "data": {
        "key": {"remoteJid": CLIENT_JID, "fromMe": False, "id": "DOC1"},
        "message": {"documentMessage": {"mediaKey": "a2V5", "fileName": "a.pdf"}}}})
    assert "wa" in doc.media  # the bot does not read documents, the admin panel opens them


async def test_evolution_download_media():
    import httpx

    from iler.config import get_settings
    from iler.whatsapp.evolution import EvolutionGateway

    seen = {}

    def handler_(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = request.read()
        return httpx.Response(200, json={"base64": base64.b64encode(OGG).decode(), "mimetype": "audio/ogg; codecs=opus"})

    gw = EvolutionGateway(get_settings(), transport=httpx.MockTransport(handler_))
    data, mime = await gw.download_media({"key": {"id": "X"}, "message": {"audioMessage": {}}})
    assert data == OGG and mime == "audio/ogg"
    assert seen["path"].startswith("/chat/getBase64FromMediaMessage/")
    assert b'"convertToMp4":false' in seen["body"].replace(b" ", b"")

    bad = EvolutionGateway(get_settings(), transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    with pytest.raises(EvolutionError):
        await bad.download_media({"key": {"id": "X"}})
    await gw.aclose()
    await bad.aclose()


def csrf(c: AsyncClient) -> dict:
    return {"X-ILER-CSRF": c.cookies.get("iler_csrf", "")}


@pytest.fixture
async def owner(client):
    r = await client.post("/api/setup/owner", json=OWNER, headers={"X-ILER-Setup-Token": "test-setup-token"})
    assert r.status_code == 200, r.text
    return client


async def test_admin_api_hides_the_download_handle(env, owner, pool, hears):
    env.llm = FakeLLM([LlmResponse(text=HEARD)], default="Ок")
    env.gw.media["V1"] = (OGG, "audio/ogg")
    await handler.handle_incoming(_media_msg("audio", "V1", seconds=4))
    await env.idle()
    conv = (await _conv(pool))["id"]
    items = (await owner.get(f"/api/conversations/{conv}/messages")).json()["items"]
    voice = next(m for m in items if m["author"] == "client")
    assert voice["media"]["transcript"] == HEARD and "wa" not in voice["media"]


async def test_test_chat_voice_text_and_real_photo(env, owner, hears):
    env.llm = FakeLLM(default="Иә, болады")
    r = await owner.post("/api/test-chat", headers=csrf(owner), json={"messages": [
        {"role": "user", "content": "ертең кешке бола ма", "media": "audio"}]})
    assert r.status_code == 200, r.text
    assert r.json()["reply"] == "Иә, болады"
    user = [m.content for m in env.llm.calls[-1]["messages"] if m.role == "user"]
    assert "[голосовое сообщение, расшифровка] ертең кешке бола ма" in user[-1]

    url = "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()
    r = await owner.post("/api/test-chat", headers=csrf(owner), json={"messages": [
        {"role": "user", "content": "старый", "media": "image"},
        {"role": "assistant", "content": "Спасибо!"},
        {"role": "user", "content": "вот такой", "media": "image", "image": url}]})
    assert r.status_code == 200, r.text
    msgs = env.llm.calls[-1]["messages"]
    assert msgs[-1].images == [ChatImage(mime="image/jpeg", data=JPEG)]
    assert all(not m.images for m in msgs[:-1])

    r = await owner.post("/api/test-chat", headers=csrf(owner), json={"messages": [
        {"role": "user", "content": "", "media": "image", "image": "data:image/jpeg;base64,!!!"}]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "bad_image"
    r = await owner.post("/api/test-chat", headers=csrf(owner), json={"messages": [
        {"role": "user", "content": "x", "image": url}]})
    assert r.status_code == 422


# --- providers ---------------------------------------------------------------------------------------------

def test_providers_pass_images():
    msg = ChatMessage(role="user", content="что это?", images=[ChatImage(mime="image/png", data=b"PNG")])
    _, out = AnthropicProvider("k").to_anthropic_messages([msg])
    blocks = out[0]["content"]
    assert blocks[0] == {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "UE5H"}}
    assert blocks[-1] == {"type": "text", "text": "что это?"}
    [o] = to_openai_messages([msg])
    assert o["content"][0] == {"type": "text", "text": "что это?"}
    assert o["content"][1]["image_url"]["url"] == "data:image/png;base64,UE5H"

    from iler.llm.gemini_provider import GeminiProvider

    _, contents = GeminiProvider("g-key")._contents([msg])
    parts = contents[0].parts
    assert parts[0].inline_data.mime_type == "image/png" and parts[0].inline_data.data == b"PNG"
    assert parts[-1].text == "что это?"


async def _stored(pool, kind: str, msg_id: str, **extra) -> tuple[int, int]:
    conv = await pool.fetchval(
        "INSERT INTO conversations(chat_jid, phone) VALUES ($1, '77010000001')"
        " ON CONFLICT (chat_jid) DO UPDATE SET phone = EXCLUDED.phone RETURNING id", CLIENT_JID)
    media = {**_media_msg(kind, msg_id).media, **extra}
    return conv, await pool.fetchval(
        "INSERT INTO messages(conversation_id, direction, author, text, media) VALUES ($1, 'in', 'client', '', $2)"
        " RETURNING id", conv, media)


async def test_admin_opens_photo_and_voice(env, owner, pool):
    conv, photo = await _stored(pool, "image", "P1")
    _, voice = await _stored(pool, "audio", "V1")
    env.gw.media = {"P1": (JPEG, "image/jpeg"), "V1": (b"OggS-voice", "application/octet-stream")}
    items = (await owner.get(f"/api/conversations/{conv}/messages")).json()["items"]
    assert all(m["media"]["file"] is True and "wa" not in m["media"] for m in items)
    r = await owner.get(f"/api/conversations/{conv}/messages/{photo}/media")
    assert r.status_code == 200 and r.content == JPEG and r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"].startswith("private") and r.headers["x-content-type-options"] == "nosniff"
    r = await owner.get(f"/api/conversations/{conv}/messages/{voice}/media")  # type from the message itself
    assert r.status_code == 200 and r.content == b"OggS-voice" and r.headers["content-type"] == "audio/ogg"


async def test_admin_media_refusals(env, owner, pool):
    conv, expired = await _stored(pool, "image", "GONE")
    _, html = await _stored(pool, "image", "HTML", mimetype="text/html")
    _, svg = await _stored(pool, "image", "SVG", mimetype="image/svg+xml")
    env.gw.media = {"HTML": (b"<script>", "text/html"), "SVG": (b"<svg/>", "image/svg+xml")}
    for mid in (expired, html, svg):
        r = await owner.get(f"/api/conversations/{conv}/messages/{mid}/media")
        assert r.status_code == 503 and r.json()["error"]["code"] == "media_unavailable"
    plain = await pool.fetchval("INSERT INTO messages(conversation_id, direction, author, text)"
                                " VALUES ($1, 'in', 'client', 'x') RETURNING id", conv)
    for path in (f"{conv}/messages/{plain}", f"{conv + 1}/messages/{expired}"):  # no file / another chat
        assert (await owner.get(f"/api/conversations/{path}/media")).status_code == 404
