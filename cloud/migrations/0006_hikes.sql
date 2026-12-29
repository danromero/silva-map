-- Finished hikes, each belonging to one person. The track is a file in R2, named by its hash. Only the name, the kind and deletion change after upload.
CREATE TABLE hikes (
	id TEXT PRIMARY KEY,
	owner TEXT NOT NULL,
	name TEXT NOT NULL,
	activity TEXT NOT NULL,
	map_revision TEXT NOT NULL,
	started_at INTEGER NOT NULL,
	ended_at INTEGER NOT NULL,
	distance_m REAL NOT NULL,
	active_seconds REAL NOT NULL,
	point_count INTEGER NOT NULL,
	segment_count INTEGER NOT NULL,
	track_hash TEXT,
	created_at INTEGER NOT NULL,
	created_by TEXT NOT NULL,
	updated_at INTEGER NOT NULL,
	updated_by TEXT NOT NULL,
	deleted_at INTEGER,
	seq INTEGER NOT NULL UNIQUE
);
CREATE INDEX hikes_owner_seq ON hikes (owner, seq);
CREATE INDEX hikes_deleted ON hikes (deleted_at);

-- Versions that were overwritten, so a lost conflict can be recovered.
CREATE TABLE hike_history (
	history_id INTEGER PRIMARY KEY AUTOINCREMENT,
	hike_id TEXT NOT NULL,
	owner TEXT NOT NULL,
	name TEXT NOT NULL,
	activity TEXT NOT NULL,
	updated_at INTEGER NOT NULL,
	updated_by TEXT NOT NULL,
	deleted_at INTEGER,
	seq INTEGER NOT NULL,
	replaced_at INTEGER NOT NULL,
	replaced_by TEXT NOT NULL
);
CREATE INDEX hike_history_hike ON hike_history (hike_id);
