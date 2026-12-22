"""Ticks, reactions, presence and the files besides photos and voice (receipts, presence, conversations API)."""

import asyncio
import json

import httpx
import pytest
from engine_fakes import CLIENT_JID, env  # noqa: F401
from test_media_read import _stored, csrf, owner  # noqa: F401

from iler import events, presence, receipts
from iler.config import get_settings
from iler.whatsapp.evolution import EvolutionGateway
from iler.whatsapp.parse import parse_upsert

HEADERS = {"apikey": "test-evo-key"}
URL = "/internal/evolution/webhook"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(receipts, "RETRY_DELAYS", (0.05,))
    presence.reset()
    yield
    presence.reset()


async def _conv(pool) -> int:
    return await pool.fetchval("INSERT INTO conversations(chat_jid, phone) VALUES ($1, '77010000001') RETURNING id",
                               CLIENT_JID)


async def _out(pool, conv: int, evo_id: str) -> int:
    from iler.engine import store

    return (await store.insert_message(conv, "out", "bot", "Здравствуйте!", evo_message_id=evo_id))["id"]


async def _ack(client, evo_id: str, status: str, **kw):
    r = await client.post(URL, headers=HEADERS, json={"event": "messages.update", "instance": "iler", "data": {
        "keyId": evo_id, "remoteJid": CLIENT_JID, "fromMe": True, "status": status, **kw}})
    assert r.status_code == 200
    return r.json()


async def _presence(client, state: str, jid: str = CLIENT_JID, **kw):
    r = await client.post(URL, headers=HEADERS, json={"event": "presence.update", "instance": "iler", "data": {
        "id": jid, "presences": {jid: {"lastKnownPresence": state, **kw}}}})
    assert r.status_code == 200
    return r.json()


# --- ticks ---------------------------------------------------------------------------------------------

async def test_ticks_only_grow(client, pool):
    conv = await _conv(pool)
    mid = await _out(pool, conv, "O1")

    async def status():
        await receipts.wait_idle()
        return await pool.fetchval("SELECT status FROM messages WHERE id = $1", mid)

    assert await status() == "sent"
    async with events.subscription() as q:
        await _ack(client, "O1", "DELIVERY_ACK")
        assert await status() == "delivered"
        ev = q.get_nowait()
        assert ev["type"] == "message.updated" and ev["data"]["message"]["status"] == "delivered"
        await _ack(client, "O1", "READ")
        assert await status() == "read"
        q.get_nowait()
        for late in ("SERVER_ACK", "DELIVERY_ACK", "ERROR", "READ"):
            await _ack(client, "O1", late)
        assert await status() == "read" and q.empty()


async def test_tick_that_beats_the_message_row(client, pool):
    conv = await _conv(pool)
    await _ack(client, "O2", "READ")
    await asyncio.sleep(0.01)
    mid = await _out(pool, conv, "O2")
    await receipts.wait_idle()
    assert await pool.fetchval("SELECT status FROM messages WHERE id = $1", mid) == "read"


async def test_foreign_updates_are_skipped(client, pool):
    assert (await _ack(client, "X", "READ", fromMe=False))["updated"] == 0
    assert (await _ack(client, "X", "READ", remoteJid="1@g.us"))["updated"] == 0
    assert (await _ack(client, "X", "EDITED"))["updated"] == 0


# --- reactions -----------------------------------------------------------------------------------------

async def test_reaction_is_shown_and_removed_without_a_turn(client, pool):
    conv = await _conv(pool)
    mid = await _out(pool, conv, "O3")

    async def react(text, rid, from_me=False):
        r = await client.post(URL, headers=HEADERS, json={"event": "messages.upsert", "instance": "iler", "data": {
            "key": {"remoteJid": CLIENT_JID, "fromMe": from_me, "id": rid},
            "message": {"reactionMessage": {"key": {"id": "O3", "fromMe": True}, "text": text}}}})
        assert r.json()["stored"] == 0
        await receipts.wait_idle()
        return await pool.fetchval("SELECT reactions FROM messages WHERE id = $1", mid)

    assert await react("👍", "R1") == {"client": "👍"}
    assert await react("❤️", "R2", from_me=True) == {"client": "👍", "me": "❤️"}
    assert await react("", "R3") == {"me": "❤️"}
    assert await react("", "R4", from_me=True) is None
    assert await pool.fetchval("SELECT count(*) FROM inbound_events") == 0


# --- presence ------------------------------------------------------------------------------------------

async def test_open_chat_subscribes_once_and_goes_offline(env, owner, pool, monkeypatch):
    conv = await _conv(pool)
    monkeypatch.setattr(presence, "IDLE_SECONDS", 0.2)
    for _ in range(3):
        r = await owner.post(f"/api/conversations/{conv}/presence", headers=csrf(owner))
        assert r.status_code == 200 and r.json() == {"state": None, "last_seen_at": None}
        await presence.wait_idle()
    assert env.gw.online == [True] and env.gw.subscribed == [CLIENT_JID]
    await asyncio.sleep(0.5)
    assert env.gw.online == [True, False]
    assert (await owner.post("/api/conversations/999/presence", headers=csrf(owner))).status_code == 404


async def test_open_chat_subscribes_by_hidden_id(env, owner, pool):
    conv = await _conv(pool)
    env.gw.lids[CLIENT_JID] = "555@lid"
    await owner.post(f"/api/conversations/{conv}/presence", headers=csrf(owner))
    await presence.wait_idle()
    assert env.gw.subscribed == ["555@lid"]
    assert await pool.fetchval("SELECT lid FROM conversations WHERE id = $1", conv) == "555@lid"


async def test_gateway_other_jid():
    def answer(request):
        key = json.loads(request.content)["where"]["key"]
        found = key in ({"remoteJid": "555@lid"}, {"remoteJidAlt": CLIENT_JID})
        records = [{"key": {"remoteJid": "555@lid", "remoteJidAlt": CLIENT_JID}}] if found else []
        return httpx.Response(200, json={"messages": {"records": records}})

    gw = EvolutionGateway(get_settings(), transport=httpx.MockTransport(answer))
    assert await gw.other_jid("555@lid") == CLIENT_JID and await gw.other_jid(CLIENT_JID) == "555@lid"
    assert await gw.other_jid("777@lid") is None
    await gw.aclose()


async def test_presence_states(env, owner, pool):
    conv = await _conv(pool)
    async with events.subscription() as q:
        await _presence(owner, "composing")
        ev = q.get_nowait()
        assert ev == {"type": "presence", "data": {"conversation_id": conv, "state": "typing", "last_seen_at": None}}
        await _presence(owner, "recording")
        assert q.get_nowait()["data"]["state"] == "recording"
        await _presence(owner, "unavailable")  # no time from WhatsApp, but we watched them leave
        data = q.get_nowait()["data"]
        assert data["state"] == "offline" and data["last_seen_at"]
        await _presence(owner, "unavailable", lastSeen=1_700_000_000)
        assert q.get_nowait()["data"]["last_seen_at"].startswith("2023-11-14")
    r = await owner.post(f"/api/conversations/{conv}/presence", headers=csrf(owner))
    assert r.json()["state"] == "offline" and r.json()["last_seen_at"].startswith("2023-11-14")


async def test_hidden_last_seen_stays_unknown(env, owner, pool):
    conv = await _conv(pool)
    await _presence(owner, "unavailable")
    assert await pool.fetchval("SELECT last_seen_at FROM conversations WHERE id = $1", conv) is None


async def test_presence_by_lid(env, owner, pool):
    conv = await _conv(pool)
    env.gw.lids["555@lid"] = CLIENT_JID
    assert (await _presence(owner, "available", jid="555@lid"))["known"] is True
    assert await pool.fetchval("SELECT lid FROM conversations WHERE id = $1", conv) == "555@lid"
    env.gw.lids.clear()
    assert (await _presence(owner, "composing", jid="555:3@lid"))["known"] is True
    assert (await _presence(owner, "composing", jid="777@lid"))["known"] is False
    assert (await _presence(owner, "composing", jid="1@g.us"))["known"] is False


# --- files ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("part,kind", [("videoMessage", "video"), ("ptvMessage", "video"),
                                       ("stickerMessage", "sticker"), ("documentMessage", "document")])
def test_files_keep_a_download_handle(part, kind):
    msg = parse_upsert({"event": "messages.upsert", "data": {
        "key": {"id": "M", "remoteJid": CLIENT_JID, "fromMe": False}, "message": {part: {"mediaKey": "a2V5"}}}})
    assert msg.media["type"] == kind and msg.media["wa"]["message"] == {part: {"mediaKey": "a2V5"}}


async def test_admin_opens_video_sticker_document(env, owner, pool):
    conv, video = await _stored(pool, "video", "V", mimetype="video/mp4")
    _, sticker = await _stored(pool, "sticker", "S", mimetype="image/webp")
    _, doc = await _stored(pool, "document", "D", mimetype="text/html", fileName="счёт №1.html")
    env.gw.media = {"V": (b"mp4", "video/mp4"), "S": (b"webp", "image/webp"), "D": (b"<script>", "text/html")}

    async def get(mid):
        return await owner.get(f"/api/conversations/{conv}/messages/{mid}/media")

    r = await get(video)
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4" and r.content == b"mp4"
    assert (await get(sticker)).headers["content-type"] == "image/webp"
    r = await get(doc)  # never rendered from the panel's origin
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment; filename*=UTF-8''%D1%81")


async def test_too_big_file_is_not_downloaded(env, owner, pool):
    wa = {"key": {"id": "B"}, "message": {"videoMessage": {"fileLength": {"low": 60 * 1024 * 1024, "high": 0}}}}
    conv, big = await _stored(pool, "video", "B", mimetype="video/mp4", wa=wa)
    r = await owner.get(f"/api/conversations/{conv}/messages/{big}/media")
    assert r.status_code == 413 and r.json()["error"]["code"] == "media_too_big" and env.gw.downloads == []
