-- What a messenger shows next to the text: delivery ticks of our messages, reactions, "last seen".
ALTER TABLE messages ADD COLUMN IF NOT EXISTS status text;       -- out only: sent | delivered | read | error
ALTER TABLE messages ADD COLUMN IF NOT EXISTS reactions jsonb;   -- {"client": "<emoji>", "me": "<emoji>"}
UPDATE messages SET status = 'sent' WHERE direction = 'out' AND evo_message_id IS NOT NULL AND status IS NULL;

ALTER TABLE conversations ADD COLUMN IF NOT EXISTS lid text;     -- WhatsApp's hidden id of the chat (…@lid)
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS last_seen_at timestamptz;
CREATE INDEX IF NOT EXISTS conversations_lid_idx ON conversations (lid) WHERE lid IS NOT NULL;
