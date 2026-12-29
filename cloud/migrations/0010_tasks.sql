-- Work on the property. People who assign it see everything; a worker sees what's assigned to them and what they reported; a guest sees none of it.
ALTER TABLE allowed_emails ADD COLUMN role TEXT NOT NULL DEFAULT 'guest';
ALTER TABLE allowed_emails ADD COLUMN name TEXT;
-- Everyone is a guest until given a role: scripts/cloud_add_person.py.

-- One task. A report is a task a worker found, waiting as 'reported' until someone who assigns work accepts or dismisses it.
-- A routine task stays open and moves its due date on each time it's done.
CREATE TABLE tasks (
	id TEXT PRIMARY KEY,
	title TEXT NOT NULL,
	detail TEXT NOT NULL,
	kind TEXT NOT NULL,
	every_days INTEGER,
	due_on TEXT,
	assignee TEXT,
	status TEXT NOT NULL,
	place_kind TEXT,
	place_id TEXT,
	place_name TEXT,
	latitude REAL,
	longitude REAL,
	photo_hash TEXT,
	photo_by TEXT,
	created_at INTEGER NOT NULL,
	created_by TEXT NOT NULL,
	updated_at INTEGER NOT NULL,
	updated_by TEXT NOT NULL,
	deleted_at INTEGER,
	seq INTEGER NOT NULL UNIQUE
);
CREATE INDEX tasks_assignee ON tasks (assignee, status);

-- Each time a task was done. Phones make these offline, so the phone chooses the ID and sending one twice changes nothing.
CREATE TABLE task_completions (
	id TEXT PRIMARY KEY,
	task_id TEXT NOT NULL,
	done_at INTEGER NOT NULL,
	done_on TEXT NOT NULL,
	done_by TEXT NOT NULL,
	note TEXT NOT NULL,
	photo_hash TEXT,
	was_due_on TEXT,
	undone_at INTEGER,
	seq INTEGER NOT NULL UNIQUE
);
CREATE INDEX task_completions_task ON task_completions (task_id, done_at);
