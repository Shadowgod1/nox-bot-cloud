-- Outgoing webhooks (iler.webhooks): booking and handover events for the owner's CRM.
--
-- One row per event. The body is frozen at enqueue time, so every retry sends the same bytes and the same
-- delivery_id (the receiver drops repeats by it). `dedupe_key` makes a repeated enqueue of one event a no-op.
-- Delivery is strictly one at a time (shared hosting on the receiver side cannot take a burst).
CREATE TABLE IF NOT EXISTS webhook_outbox (
  id           bigserial PRIMARY KEY,
  delivery_id  uuid NOT NULL UNIQUE,
  dedupe_key   text NOT NULL UNIQUE,
  event        text NOT NULL,
  body         text NOT NULL,                  -- the exact JSON sent (signed as is)
  status       text NOT NULL DEFAULT 'pending', -- pending | sent | failed (dead letter)
  attempts     int  NOT NULL DEFAULT 0,
  next_at      timestamptz NOT NULL DEFAULT now(),
  last_status  int,                            -- last HTTP status, null for a network error
  last_error   text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  sent_at      timestamptz
);

CREATE INDEX IF NOT EXISTS webhook_outbox_due_idx ON webhook_outbox (next_at, id) WHERE status = 'pending';
