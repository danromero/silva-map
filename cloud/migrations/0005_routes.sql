-- Routes built on the hosted map. Each belongs to one person, and segments keep the trails' geometry as saved.
CREATE TABLE routes (
	id TEXT PRIMARY KEY,
	owner TEXT NOT NULL,
	name TEXT NOT NULL,
	map_revision TEXT NOT NULL,
	segments TEXT NOT NULL,
	created_at INTEGER NOT NULL,
	updated_at INTEGER NOT NULL,
	deleted_at INTEGER,
	version INTEGER NOT NULL
);
CREATE INDEX routes_owner ON routes (owner, deleted_at);
