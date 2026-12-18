"""Outgoing webhooks to the owner's CRM (iler.webhooks): outbox, signature, retries, dead letter, API."""

import hashlib
import hmac
import json
from datetime import UTC, datetime

import httpx
import pytest
from engine_fakes import ADMIN_PHONE, CLIENT_JID, env, make_msg  # noqa: F401
from httpx import AsyncClient
from pydantic import SecretStr

from iler import settings_store, webhooks
from iler.bookings import service
from iler.engine import handler
from iler.settings_models import BotSettings, WebhookSettings
from iler.tools import registry
from iler.tools.base import ToolContext

URL = "https://crm.example.kz/api/bot-event"
SECRET = "test-webhook-secret-123"
OWNER = {"email": "owner@club.kz", "password": "owner-pass-123", "name": "Owner"}


class Receiver:
    """A fake CRM: answers with the queued statuses (then 200) and keeps every request."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.statuses: list[int | Exception] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status = self.statuses.pop(0) if self.statuses else 200
        if isinstance(status, Exception):
            raise status
        return httpx.Response(status, json={"ok": status < 300})

    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests]


@pytest.fixture
async def crm(env):  # noqa: F811
    r = Receiver()
    webhooks.set_transport(httpx.MockTransport(r.handler))
    await settings_store.put("webhook", WebhookSettings(url=URL, secret=SecretStr(SECRET)))
    yield r
    webhooks.set_transport(None)


async def _conv(pool) -> int:
    return await pool.fetchval(
        "INSERT INTO conversations(chat_jid, phone, name) VALUES ($1, '77010000001', 'Айдар') RETURNING id",
        CLIENT_JID,
    )


async def _due_now(pool):
    await pool.execute("UPDATE webhook_outbox SET next_at = now() WHERE status = 'pending'")


async def test_new_booking_is_sent_signed(crm, pool):
    cid = await _conv(pool)
    b = await service.create(cid, {"date": "2026-12-21", "time": "11:00", "service": "Чистка ноутбука",
                                   "comment": "шумит"})
    assert await webhooks.deliver_due() == 1
    req = crm.requests[0]
    assert str(req.url) == URL and req.headers["X-ILER-Event"] == "booking.created"
    expected = "sha256=" + hmac.new(SECRET.encode(), req.content, hashlib.sha256).hexdigest()
    assert req.headers["X-ILER-Signature"] == expected
    body = json.loads(req.content)
    assert body["delivery_id"] == req.headers["X-ILER-Delivery"] and body["source"] == "whatsapp-bot"
    assert body["booking"] == {
        "id": b.id, "status": "pending", "phone": "77010000001", "name": "Айдар", "service": "Чистка ноутбука",
        "date": "2026-12-21", "time": "11:00", "when": "21 декабря в 11:00", "comment": "шумит",
        "admin_note": "", "dialog_url": body["booking"]["dialog_url"],
    }
    assert "Чистка" in req.content.decode("utf-8")  # UTF-8, not \\u escapes
    assert await pool.fetchval("SELECT status FROM webhook_outbox") == "sent"


async def test_admin_decision_sends_update_once(crm, pool):
    await env_notify(ADMIN_PHONE)
    cid = await _conv(pool)
    b = await service.create(cid, {"date": "2026-12-21", "time": "11:00"})
    await handler.handle_incoming(make_msg(f"-{b.id} мастер занят", phone=ADMIN_PHONE))
    await handler.handle_incoming(make_msg(f"-{b.id} мастер занят", phone=ADMIN_PHONE))  # repeated reply
    await webhooks.deliver_due()
    events = [(x["event"], x["booking"]["status"], x["booking"]["admin_note"]) for x in crm.bodies()]
    assert events == [("booking.created", "pending", ""), ("booking.updated", "rejected", "мастер занят")]


async def env_notify(phone):
    from iler.settings_models import NotifySettings

    await settings_store.put("notify", NotifySettings(admin_phones=[phone]))


async def test_handover_is_sent_with_kind(crm, pool):
    cid = await _conv(pool)
    ctx = ToolContext(conversation_id=cid, phone="77010000001", settings=BotSettings(),
                      now=datetime.now(UTC), dry_run=False)
    await registry.get("handover_to_operator").run(ctx, {"reason": "Продажи: ТОО Восток | КП на 10 ноутбуков"})
    await registry.get("handover_to_operator").run(ctx, {"reason": "Продажи: ТОО Восток | ещё раз"})  # same episode
    await webhooks.deliver_due()
    bodies = crm.bodies()
    assert len(bodies) == 1 and bodies[0]["event"] == "handover.created"
    assert bodies[0]["handover"]["kind"] == "sales" and bodies[0]["handover"]["conversation_id"] == cid
    assert webhooks.handover_kind("СРОЧНО: сервер лежит") == "urgent"
    assert webhooks.handover_kind("Заявка: чистка") == "service"


async def test_server_error_retries_with_the_same_body_then_succeeds(crm, pool):
    crm.statuses = [502, httpx.ConnectTimeout("slow")]
    cid = await _conv(pool)
    await service.create(cid, {"date": "2026-12-21", "time": "11:00"})
    await service.create(cid, {"date": "2026-12-22", "time": "12:00"})
    assert await webhooks.deliver_due() == 1  # a failure stops the round: the rest waits, nothing is hammered
    row = await pool.fetchrow("SELECT * FROM webhook_outbox ORDER BY id LIMIT 1")
    assert row["status"] == "pending" and row["attempts"] == 1 and row["last_status"] == 502
    await _due_now(pool)
    await webhooks.deliver_due()  # timeout
    await _due_now(pool)
    await webhooks.deliver_due()  # both go
    first = [r.content for r in crm.requests if json.loads(r.content)["booking"]["date"] == "2026-12-21"]
    assert len(first) == 3 and len(set(first)) == 1  # identical bytes on every retry
    assert await pool.fetchval("SELECT count(*) FROM webhook_outbox WHERE status = 'sent'") == 2


async def test_client_error_is_dead_lettered_and_can_be_retried(crm, pool):
    crm.statuses = [422]
    cid = await _conv(pool)
    await service.create(cid, {"date": "2026-12-21", "time": "11:00"})
    await webhooks.deliver_due()
    row = await pool.fetchrow("SELECT status, last_status, last_error FROM webhook_outbox")
    assert row["status"] == "failed" and row["last_status"] == 422 and "422" in row["last_error"]
    assert await webhooks.retry_failed() == 1
    await webhooks.deliver_due()
    assert await pool.fetchval("SELECT status FROM webhook_outbox") == "sent"


async def test_retries_stop_after_the_backoff_runs_out(crm, pool):
    crm.statuses = [503] * (len(webhooks.BACKOFF) + 1)
    cid = await _conv(pool)
    await service.create(cid, {"date": "2026-12-21", "time": "11:00"})
    for _ in range(len(webhooks.BACKOFF) + 1):
        await _due_now(pool)
        await webhooks.deliver_due()
    row = await pool.fetchrow("SELECT status, attempts FROM webhook_outbox")
    assert row["status"] == "failed" and row["attempts"] == len(webhooks.BACKOFF) + 1


async def test_nothing_is_queued_when_off_or_event_not_selected(crm, pool):
    await settings_store.put("webhook", WebhookSettings(url=URL, secret=SecretStr(SECRET), events=["handover.created"]))
    cid = await _conv(pool)
    await service.create(cid, {"date": "2026-12-21", "time": "11:00"})
    await settings_store.put("webhook", WebhookSettings())
    await service.create(cid, {"date": "2026-12-22", "time": "11:00"})
    assert await pool.fetchval("SELECT count(*) FROM webhook_outbox") == 0


async def test_private_targets_are_refused(monkeypatch):
    monkeypatch.delenv("ILER_WEBHOOK_ALLOW_PRIVATE", raising=False)
    for url in ("http://127.0.0.1:8111/x", "http://10.0.0.5/x", "http://100.117.13.19/x", "http://[::1]/x"):
        with pytest.raises(webhooks.WebhookBlocked):
            await webhooks.check_target(url)
    assert not webhooks.retryable(None, "адрес вебхука ведёт во внутреннюю сеть — нужен публичный адрес")
    assert webhooks.retryable(None, "таймаут") and webhooks.retryable(429, "x") and not webhooks.retryable(401, "x")


def csrf(c: AsyncClient) -> dict:
    return {"X-ILER-CSRF": c.cookies.get("iler_csrf", "")}


async def test_settings_api_keeps_the_secret_write_only(crm, client):
    r = await client.post("/api/setup/owner", json=OWNER, headers={"X-ILER-Setup-Token": "test-setup-token"})
    assert r.status_code == 200, r.text
    r = await client.get("/api/settings/webhook")
    assert r.status_code == 200 and r.json()["url"] == URL and r.json()["secret"] == "••••"
    assert SECRET not in r.text
    r = await client.put("/api/settings/webhook", json={"url": URL, "secret": "••••", "events": ["booking.created"]},
                         headers=csrf(client))
    assert r.status_code == 200, r.text
    stored = await settings_store.get("webhook", WebhookSettings)
    assert stored.secret.get_secret_value() == SECRET and stored.events == ["booking.created"]
    r = await client.put("/api/settings/webhook", json={"url": "ftp://x"}, headers=csrf(client))
    assert r.status_code == 422
    r = await client.post("/api/settings/webhook/test", headers=csrf(client))
    assert r.json() == {"ok": True, "status": 200, "error": None}
    assert crm.bodies()[-1]["event"] == "ping"
    assert (await client.get("/api/settings/webhook/deliveries")).json() == {"items": []}
