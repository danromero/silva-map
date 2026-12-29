-- Each person sees only their own records.
ALTER TABLE waypoints ADD COLUMN owner TEXT NOT NULL DEFAULT '';
ALTER TABLE waypoint_history ADD COLUMN owner TEXT NOT NULL DEFAULT '';
CREATE INDEX waypoints_owner_seq ON waypoints (owner, seq);
