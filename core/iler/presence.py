"""Who is online, typing or recording: like WhatsApp Web, only for the chat open in the admin panel.

WhatsApp tells a device about others only while the device itself is "available", and only about chats it
subscribed to. An open chat therefore sends a beat (POST /api/conversations/{id}/presence); while beats come we
are online and subscribed, and IDLE_SECONDS after the last one we go offline again: an "available" linked
device keeps the owner's phone from showing notifications.

WhatsApp answers a subscription by the hidden id (...@lid) only: one by the phone number is accepted and stays
silent (checked live, Baileys 7.0.0-rc.9). The id is learned from Evolution's messages and kept in the row.

The live state is in memory (one worker); only ``last_seen_at`` is stored. A client who hides "last seen" or
"online" in WhatsApp has none here.
"""

import asyncio
import logging
import time
from datetime import UTC, datetime

from iler import events
from iler.db.pool import get_pool

log = logging.getLogger("iler.presence")

IDLE_SECONDS = 75
ONLINE_EVERY = 120  # a reconnect of the session resets it to offline
SUBSCRIBE_EVERY = 300
STATES = {"available": "online", "composing": "typing", "recording": "recording", "unavailable": "offline"}

_state: dict[int, str] = {}
_subscribed: dict[int, float] = {}
_unknown_lids: set[str] = set()
_last_beat = 0.0
_online_at: float | None = None
_idle_task: asyncio.Task | None = None
_tasks: set[asyncio.Task] = set()
_lock = asyncio.Lock()


def reset() -> None:
    """Forget everything (tests)."""
    global _last_beat, _online_at, _idle_task
    if _idle_task is not None:
        _idle_task.cancel()
    _state.clear()
    _subscribed.clear()
    _unknown_lids.clear()
    _last_beat, _online_at, _idle_task = 0.0, None, None


def state(conversation_id: int) -> str | None:
    return _state.get(conversation_id)


async def _lid(conversation_id: int, jid: str) -> str | None:
    from iler.whatsapp import get_gateway

    lid = await get_pool().fetchval("SELECT lid FROM conversations WHERE id = $1", conversation_id)
    if lid is None and (lid := await get_gateway().other_jid(jid)):
        await get_pool().execute("UPDATE conversations SET lid = $2 WHERE id = $1", conversation_id, lid)
    return lid


async def _keep(conversation_id: int, jid: str) -> None:
    global _online_at
    from iler.whatsapp import get_gateway
    from iler.whatsapp.evolution import EvolutionError

    async with _lock:
        now = time.monotonic()
        try:
            if _online_at is None or now - _online_at > ONLINE_EVERY:
                await get_gateway().set_online(True)
                _online_at = now
            if now - _subscribed.get(conversation_id, -SUBSCRIBE_EVERY) >= SUBSCRIBE_EVERY:
                await get_gateway().subscribe_presence(await _lid(conversation_id, jid) or jid)
                _subscribed[conversation_id] = now
        except EvolutionError as e:
            log.info("presence of conversation %s not available: %s", conversation_id, type(e).__name__)


async def _watch_idle() -> None:
    while (left := _last_beat + IDLE_SECONDS - time.monotonic()) > 0:
        await asyncio.sleep(left)
    await go_offline()


async def go_offline() -> None:
    global _online_at
    from iler.whatsapp import get_gateway
    from iler.whatsapp.evolution import EvolutionError

    async with _lock:
        _online_at = None
        _state.clear()  # nobody tells us about changes any more
        _subscribed.clear()
        try:
            await get_gateway().set_online(False)
        except EvolutionError as e:
            log.info("could not go offline: %s", type(e).__name__)


def beat(conversation_id: int, jid: str) -> None:
    """The chat is on somebody's screen."""
    global _last_beat, _idle_task
    _last_beat = time.monotonic()
    task = asyncio.create_task(_keep(conversation_id, jid))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    if _idle_task is None or _idle_task.done():
        _idle_task = asyncio.create_task(_watch_idle())


async def wait_idle() -> None:
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


async def _conversation_id(jid: str) -> int | None:
    pool = get_pool()
    found = await pool.fetchval("SELECT id FROM conversations WHERE chat_jid = $1 OR lid = $1 LIMIT 1", jid)
    if found is not None or not jid.endswith("@lid") or jid in _unknown_lids:
        return found
    from iler.whatsapp import get_gateway

    phone_jid = await get_gateway().other_jid(jid)
    if phone_jid:
        found = await pool.fetchval("UPDATE conversations SET lid = $2 WHERE chat_jid = $1 RETURNING id", phone_jid, jid)
    if found is None:
        _unknown_lids.add(jid)
    return found


def _seen_at(value) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(value), UTC) if value else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


async def on_update(payload: dict) -> bool:
    """PRESENCE_UPDATE webhook: {id, presences: {participant: {lastKnownPresence, lastSeen?}}}."""
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("presences"), dict):
        return False
    jid = str(data.get("id") or "")
    if not jid.endswith(("@s.whatsapp.net", "@lid")):
        return False
    info = next((p for p in data["presences"].values() if isinstance(p, dict)), None)
    new = STATES.get(str((info or {}).get("lastKnownPresence") or ""))
    if new is None:
        return False
    user, _, server = jid.partition("@")
    conversation_id = await _conversation_id(f"{user.split(':', 1)[0]}@{server}")
    if conversation_id is None:
        return False
    seen = _seen_at(info.get("lastSeen"))
    if new == "offline" and seen is None and _state.get(conversation_id) not in (None, "offline"):
        seen = datetime.now(UTC)  # we watched them leave
    _state[conversation_id] = new
    last_seen = await get_pool().fetchval(
        "UPDATE conversations SET last_seen_at = coalesce($2, last_seen_at) WHERE id = $1 RETURNING last_seen_at",
        conversation_id, seen,
    )
    events.publish("presence", {"conversation_id": conversation_id, "state": new,
                                "last_seen_at": last_seen.isoformat() if last_seen else None})
    return True
