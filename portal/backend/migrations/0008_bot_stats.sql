-- Latest counters of each cloud bot, sent by the host provisioner every few minutes (POST /internal/stats):
-- WhatsApp state and activity. Counts only, never message texts or client contacts. One row per account,
-- overwritten on each upload.

CREATE TABLE bot_stats (
  account_id              bigint PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
  collected_at            timestamptz NOT NULL DEFAULT now(),
  reachable               boolean NOT NULL,
  error                   text,
  wa_status               text CHECK (wa_status IN ('open', 'connecting', 'close', 'degraded')),
  wa_phone                text,
  wa_linked_at            timestamptz,
  wa_last_seen_at         timestamptz,
  wa_error                text,
  conversations           int NOT NULL DEFAULT 0,
  conversations_30d       int NOT NULL DEFAULT 0,
  needs_operator          int NOT NULL DEFAULT 0,
  msgs_in_30d             int NOT NULL DEFAULT 0,
  msgs_bot_30d            int NOT NULL DEFAULT 0,
  msgs_operator_30d       int NOT NULL DEFAULT 0,
  bookings_30d            int NOT NULL DEFAULT 0,
  bookings_confirmed_30d  int NOT NULL DEFAULT 0,
  last_inbound_at         timestamptz,
  inbound_failed_24h      int NOT NULL DEFAULT 0
);
