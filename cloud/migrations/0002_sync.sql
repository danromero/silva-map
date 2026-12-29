-- Every accepted write takes the next number, which is how devices ask for what they've missed.
CREATE TABLE sync_sequence (
	id INTEGER PRIMARY KEY CHECK (id = 1),
	value INTEGER NOT NULL
);
INSERT INTO sync_sequence (id, value) VALUES (1, 0);

CREATE TABLE waypoints (
	id TEXT PRIMARY KEY,
	name TEXT NOT NULL,
	latitude REAL NOT NULL,
	longitude REAL NOT NULL,
	accuracy REAL,
	photo_hash TEXT,
	thumb_hash TEXT,
	created_at INTEGER NOT NULL,
	created_by TEXT NOT NULL,
	updated_at INTEGER NOT NULL,
	updated_by TEXT NOT NULL,
	deleted_at INTEGER,
	seq INTEGER NOT NULL UNIQUE
);
CREATE INDEX waypoints_deleted ON waypoints (deleted_at);

-- Versions that were overwritten, so a lost conflict can be recovered.
CREATE TABLE waypoint_history (
	history_id INTEGER PRIMARY KEY AUTOINCREMENT,
	waypoint_id TEXT NOT NULL,
	name TEXT NOT NULL,
	latitude REAL NOT NULL,
	longitude REAL NOT NULL,
	accuracy REAL,
	photo_hash TEXT,
	thumb_hash TEXT,
	updated_at INTEGER NOT NULL,
	updated_by TEXT NOT NULL,
	deleted_at INTEGER,
	seq INTEGER NOT NULL,
	replaced_at INTEGER NOT NULL,
	replaced_by TEXT NOT NULL
);
CREATE INDEX waypoint_history_waypoint ON waypoint_history (waypoint_id);
