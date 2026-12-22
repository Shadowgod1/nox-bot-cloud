"""Delivery ticks and reactions: small updates of messages that are already stored.

- MESSAGES_UPDATE: Evolution reports SERVER_ACK / DELIVERY_ACK / READ / PLAYED of our own messages. A status
  only grows (sent -> delivered -> read): WhatsApp may repeat or reorder them. A client who turned read
  receipts off in WhatsApp stays at "delivered" forever.
- a reaction is a MESSAGES_UPSERT with ``reactionMessage``; an empty text removes it. It never starts a turn.

An update may arrive before the message row exists (the send is still being recorded), so a miss is retried.
"""

import asyncio
import logging

from iler import events
from iler.db.pool import get_pool
from iler.engine import store

log = logging.getLogger("iler.receipts")

STATUSES = {"SERVER_ACK": "sent", "DELIVERY_ACK": "delivered", "READ": "read", "PLAYED": "read", "ERROR": "error"}
_RANK = "CASE {} WHEN 'read' THEN 3 WHEN 'delivered' THEN 2 WHEN 'error' THEN 1 ELSE 0 END"
RETRY_DELAYS = (2.0, 10.0)
_tasks: set[asyncio.Task] = set()


def _publish(row) -> None:
    events.publish("message.updated", {"conversation_id": row["conversation_id"], "message": store.msg_dict(row)})


async def set_status(evo_id: str, status: str) -> bool:
    """Raise the status of our message; False when there is no such message (yet)."""
    row = await get_pool().fetchrow(
        f"UPDATE messages SET status = $2 WHERE evo_message_id = $1 AND direction = 'out'"
        f" AND {_RANK.format('$2::text')} > {_RANK.format('coalesce(status, $$$$)')} RETURNING {store.MSG_COLS}",
        evo_id, status,
    )
    if row is not None:
        _publish(row)
        return True
    return await store.message_exists(evo_id)


async def set_reaction(evo_id: str, who: str, emoji: str) -> bool:
    row = await get_pool().fetchrow(
        "UPDATE messages SET reactions = nullif(CASE WHEN $3 = '' THEN coalesce(reactions, '{}'::jsonb) - $2::text"
        " ELSE coalesce(reactions, '{}'::jsonb) || jsonb_build_object($2::text, $3::text) END, '{}'::jsonb)"
        f" WHERE evo_message_id = $1 RETURNING {store.MSG_COLS}",
        evo_id, who, emoji,
    )
    if row is not None:
        _publish(row)
    return row is not None


async def _apply(fn, *args) -> None:
    try:
        for delay in (0.0, *RETRY_DELAYS):
            await asyncio.sleep(delay)
            if await fn(*args):
                return
    except Exception:  # noqa: BLE001 - a lost tick must never break the webhook
        log.exception("message update was not stored")


def _schedule(fn, *args) -> None:
    task = asyncio.create_task(_apply(fn, *args))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def wait_idle() -> None:
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


def on_update(payload: dict) -> int:
    """MESSAGES_UPDATE webhook: ticks of our messages in private chats. Returns how many were taken."""
    data = payload.get("data")
    taken = 0
    for item in data if isinstance(data, list) else [data]:
        if not isinstance(item, dict) or item.get("fromMe") is not True:
            continue
        status = STATUSES.get(str(item.get("status") or ""))
        evo_id = item.get("keyId")
        if status and evo_id and not str(item.get("remoteJid") or "").endswith("@g.us"):
            _schedule(set_status, str(evo_id), status)
            taken += 1
    return taken


def on_reaction(data: dict) -> bool:
    """True when the MESSAGES_UPSERT item is a reaction (handled here, not an inbound event)."""
    message = data.get("message")
    reaction = message.get("reactionMessage") if isinstance(message, dict) else None
    if not isinstance(reaction, dict):
        return False
    key = data.get("key") if isinstance(data.get("key"), dict) else {}
    target = (reaction.get("key") or {}).get("id") if isinstance(reaction.get("key"), dict) else None
    if target and not str(key.get("remoteJid") or "").endswith(("@g.us", "@broadcast", "@newsletter")):
        _schedule(set_reaction, str(target), "me" if key.get("fromMe") else "client", str(reaction.get("text") or "")[:16])
    return True
