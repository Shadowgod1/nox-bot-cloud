"""Outgoing webhooks: booking and handover events for the owner's CRM.

Contract (agreed with the NOX SW CRM receiver):
- POST, JSON body (UTF-8), one event per request, strictly one request at a time.
- Headers: X-ILER-Event, X-ILER-Delivery (= delivery_id in the body),
  X-ILER-Signature: sha256=<hex HMAC-SHA256(secret, raw body)>.
- 2xx: delivered. 5xx, 408, 429, a timeout or a network error: retried with BACKOFF (about 24 h), then
  dead letter. Any other 4xx: dead letter at once (bad signature, bad body, no phone).
- The body is frozen at enqueue time: a retry sends the same bytes and delivery_id, the receiver drops repeats.

Nothing here raises to the engine: `emit_*` log and return.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import socket
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx

from iler import settings_store
from iler.config import VERSION, get_settings
from iler.db.pool import get_pool
from iler.settings_models import NotifySettings, WebhookSettings

log = logging.getLogger("iler.webhooks")

# the receiver may answer slowly (the NOX SW CRM sends its Telegram alert before replying, up to ~40 s)
TIMEOUT = httpx.Timeout(50.0, connect=10.0)
# delay before attempt 2, 3, ...: 30 s, 2 min, 10 min, 30 min, 1 h, 2 h, 4 h, 8 h, 8 h (about 24 h in all)
BACKOFF = (30, 120, 600, 1800, 3600, 7200, 14400, 28800, 28800)
ERROR_MAX = 300

_transport: httpx.AsyncBaseTransport | None = None  # tests inject a MockTransport
_wake = asyncio.Event()


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    global _transport
    _transport = transport


def wake() -> None:
    _wake.set()


async def wait_for_work(timeout: float) -> None:
    try:
        await asyncio.wait_for(_wake.wait(), timeout)
    except TimeoutError:
        pass
    _wake.clear()


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def configured(s: WebhookSettings) -> bool:
    return bool(s.url) and s.secret is not None and bool(s.secret.get_secret_value())


async def bot_id() -> str:
    """The bot's domain (service.noxsw.kz): the receiver keys records by (bot, id)."""
    base = get_settings().public_url.strip()
    if not base:
        try:
            base = (await settings_store.get("notify", NotifySettings)).admin_url
        except Exception:  # noqa: BLE001
            base = ""
    return (urlsplit(base).hostname or "").lower() or "iler-bot"


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# --- target check ----------------------------------------------------------------------------------

class WebhookBlocked(Exception):
    pass


_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def _private(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return (a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast
            or a.is_unspecified or (isinstance(a, ipaddress.IPv4Address) and a in _CGNAT))


async def check_target(url: str) -> None:
    """The webhook goes to a public address only: the owner of a cloud bot must not be able to reach the
    server's internal services through it. ILER_WEBHOOK_ALLOW_PRIVATE=1 lifts this for LAN installs."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise WebhookBlocked("неверный адрес вебхука")
    if os.environ.get("ILER_WEBHOOK_ALLOW_PRIVATE") == "1":
        return
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(parts.hostname, parts.port or 443,
                                                             type=socket.SOCK_STREAM)
    except OSError:
        raise WebhookBlocked(f"не удалось найти адрес {parts.hostname}") from None
    if not infos or any(_private(info[4][0]) for info in infos):
        raise WebhookBlocked("адрес вебхука ведёт во внутреннюю сеть — нужен публичный адрес")


# --- sending ---------------------------------------------------------------------------------------

async def post(url: str, secret: str, event: str, delivery_id: str, body: str) -> tuple[int | None, str | None]:
    """One request. Returns (HTTP status or None, error text or None)."""
    raw = body.encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": f"ILER-Webhook/{VERSION}",
        "X-ILER-Event": event,
        "X-ILER-Delivery": delivery_id,
        "X-ILER-Signature": sign(secret, raw),
    }
    try:
        if _transport is None:
            await check_target(url)
        async with httpx.AsyncClient(timeout=TIMEOUT, transport=_transport, follow_redirects=False) as client:
            r = await client.post(url, content=raw, headers=headers)
    except WebhookBlocked as e:
        return None, str(e)
    except httpx.TimeoutException:
        return None, "таймаут"
    except httpx.HTTPError as e:
        return None, f"сеть недоступна ({type(e).__name__})"
    if 200 <= r.status_code < 300:
        return r.status_code, None
    return r.status_code, f"HTTP {r.status_code}: {r.text[:200]}"


def retryable(status: int | None, error: str | None) -> bool:
    if status is None:
        return not (error or "").startswith(("адрес вебхука", "неверный адрес"))
    return status >= 500 or status in (408, 429)


async def enqueue(event: str, data: dict, dedupe_key: str) -> bool:
    """Freeze the event into the outbox. False when webhooks are off, the event is not selected, or it is
    already queued. Never raises."""
    try:
        s = await settings_store.get("webhook", WebhookSettings)
        if not configured(s) or event not in s.events:
            return False
        delivery_id = str(uuid.uuid4())
        body = json.dumps({"event": event, "delivery_id": delivery_id, "occurred_at": _now_iso(),
                           "source": "whatsapp-bot", "bot": await bot_id(), **data},
                          ensure_ascii=False, separators=(",", ":"))
        row = await get_pool().fetchval(
            "INSERT INTO webhook_outbox(delivery_id, dedupe_key, event, body) VALUES ($1, $2, $3, $4)"
            " ON CONFLICT (dedupe_key) DO NOTHING RETURNING id",
            uuid.UUID(delivery_id), dedupe_key, event, body,
        )
    except Exception:  # noqa: BLE001 - a webhook must not break the caller
        log.exception("could not queue webhook %s", event)
        return False
    if row is not None:
        wake()
    return row is not None


async def deliver_due(limit: int = 50) -> int:
    """Send due events one by one. Returns how many were attempted."""
    s = await settings_store.get("webhook", WebhookSettings)
    if not configured(s):
        return 0
    secret = s.secret.get_secret_value()
    pool = get_pool()
    done = 0
    while done < limit:
        row = await pool.fetchrow(
            "SELECT id, delivery_id, event, body, attempts FROM webhook_outbox"
            " WHERE status = 'pending' AND next_at <= now() ORDER BY next_at, id LIMIT 1"
        )
        if row is None:
            break
        done += 1
        status, error = await post(s.url, secret, row["event"], str(row["delivery_id"]), row["body"])
        attempts = row["attempts"] + 1
        if error is None:
            await pool.execute(
                "UPDATE webhook_outbox SET status = 'sent', attempts = $2, last_status = $3, last_error = NULL,"
                " sent_at = now() WHERE id = $1", row["id"], attempts, status,
            )
            continue
        if retryable(status, error) and attempts <= len(BACKOFF):
            await pool.execute(
                "UPDATE webhook_outbox SET attempts = $2, last_status = $3, last_error = $4, next_at = now() + $5"
                " WHERE id = $1", row["id"], attempts, status, error[:ERROR_MAX],
                timedelta(seconds=BACKOFF[attempts - 1]),
            )
            log.warning("webhook %s #%s failed (attempt %d, will retry): %s", row["event"], row["id"], attempts, error)
            break  # the receiver is struggling: do not hammer it with the rest of the queue
        await pool.execute(
            "UPDATE webhook_outbox SET status = 'failed', attempts = $2, last_status = $3, last_error = $4"
            " WHERE id = $1", row["id"], attempts, status, error[:ERROR_MAX],
        )
        log.warning("webhook %s #%s dead-lettered: %s", row["event"], row["id"], error)
    return done


async def ping(s: WebhookSettings) -> tuple[int | None, str | None]:
    """The admin panel's "check" button: a signed `ping` right now, outside the outbox."""
    if not configured(s):
        return None, "укажите адрес и секрет"
    delivery_id = str(uuid.uuid4())
    body = json.dumps({"event": "ping", "delivery_id": delivery_id, "occurred_at": _now_iso(),
                       "source": "whatsapp-bot", "bot": await bot_id()}, ensure_ascii=False, separators=(",", ":"))
    return await post(s.url, s.secret.get_secret_value(), "ping", delivery_id, body)


async def recent(limit: int = 20) -> list[dict]:
    rows = await get_pool().fetch(
        "SELECT id, event, status, attempts, last_status, last_error, created_at, sent_at, next_at"
        " FROM webhook_outbox ORDER BY id DESC LIMIT $1", limit,
    )
    return [dict(r) for r in rows]


async def retry_failed() -> int:
    """Put dead-lettered events back in the queue (after the owner fixed the URL or the secret)."""
    n = await get_pool().fetchval(
        "WITH r AS (UPDATE webhook_outbox SET status = 'pending', attempts = 0, next_at = now()"
        " WHERE status = 'failed' RETURNING 1) SELECT count(*) FROM r"
    )
    if n:
        wake()
    return int(n or 0)


# --- events ----------------------------------------------------------------------------------------

def handover_kind(summary: str) -> str:
    head = (summary or "").lstrip().lower()
    if head.startswith("продаж"):
        return "sales"
    if head.startswith("срочно"):
        return "urgent"
    return "service"


async def emit_booking(b, event: str) -> None:
    """booking.created / booking.updated for a BookingRequest (iler.bookings.service)."""
    try:
        from iler.bookings.service import when_text
        from iler.notify import conversation_link

        p = b.payload or {}
        data = {"booking": {
            "id": b.id, "status": b.status, "phone": b.phone or "", "name": b.name or str(p.get("name") or ""),
            "service": str(p.get("service") or ""), "date": str(p.get("date") or ""),
            "time": str(p.get("time") or ""), "when": when_text(p), "comment": str(p.get("comment") or ""),
            "admin_note": b.admin_note or "", "dialog_url": await conversation_link(b.conversation_id),
        }}
        key = f"{event}:{b.id}" if event == "booking.created" else f"{event}:{b.id}:{b.status}"
        await enqueue(event, data, key)
    except Exception:  # noqa: BLE001
        log.exception("booking webhook failed")


async def emit_handover(conversation_id: int, phone: str, name: str, summary: str, key: str) -> None:
    try:
        from iler.notify import conversation_link

        data = {"handover": {
            "conversation_id": conversation_id, "phone": phone or "", "name": name or "",
            "kind": handover_kind(summary), "summary": summary, "dialog_url": await conversation_link(conversation_id),
        }}
        await enqueue("handover.created", data, f"handover.created:{key}")
    except Exception:  # noqa: BLE001
        log.exception("handover webhook failed")
