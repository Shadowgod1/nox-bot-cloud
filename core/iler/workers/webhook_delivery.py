"""Outgoing webhooks: send due events from webhook_outbox one at a time (iler.webhooks)."""

import logging

from iler import webhooks

log = logging.getLogger("iler.workers.webhook_delivery")

INTERVAL_SECONDS = 15


async def run(app) -> None:
    while True:
        try:
            await webhooks.deliver_due()
        except Exception:  # noqa: BLE001
            log.exception("webhook delivery tick failed")
        await webhooks.wait_for_work(INTERVAL_SECONDS)
