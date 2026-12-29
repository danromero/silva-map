-- The maintenance zones drawn on the hosted map: one record for everyone, which only Dan can change.
CREATE TABLE zones (
	id INTEGER PRIMARY KEY CHECK (id = 1),
	document TEXT NOT NULL,
	version INTEGER NOT NULL,
	updated_at INTEGER NOT NULL,
	updated_by TEXT NOT NULL
);

-- Versions that were replaced, so a bad edit can be undone.
CREATE TABLE zones_history (
	version INTEGER PRIMARY KEY,
	document TEXT NOT NULL,
	updated_at INTEGER NOT NULL,
	updated_by TEXT NOT NULL
);
