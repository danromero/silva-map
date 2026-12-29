-- Notes on trails and places, one per person per feature. A cleared note keeps its row, so its version still guards a stale save.
CREATE TABLE notes (
	owner TEXT NOT NULL,
	feature_id TEXT NOT NULL,
	text TEXT NOT NULL,
	updated_at INTEGER NOT NULL,
	version INTEGER NOT NULL,
	PRIMARY KEY (owner, feature_id)
);
