-- Staff roles: admin (every action, as before) and viewer (sees applications, bots and coin spend, changes
-- nothing) for a shared managers' account. Additive only: existing staff stay admins.

ALTER TABLE staff
  ADD COLUMN role text NOT NULL DEFAULT 'admin' CHECK (role IN ('admin', 'viewer'));
