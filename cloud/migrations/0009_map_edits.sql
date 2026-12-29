-- Map edits made on the hosted map, waiting for the Mac that builds new map revisions. See scripts/map_edit_worker.py.
CREATE TABLE map_edits (
	id TEXT PRIMARY KEY,
	owner TEXT NOT NULL,
	kind TEXT NOT NULL,
	payload TEXT NOT NULL,
	status TEXT NOT NULL,
	detail TEXT,
	revision TEXT,
	created_at INTEGER NOT NULL,
	updated_at INTEGER NOT NULL
);
CREATE INDEX map_edits_status ON map_edits (status, created_at);
