-- Who may sign in. Add or remove people with the commands in cloud/README.md.
CREATE TABLE allowed_emails (
	email TEXT PRIMARY KEY,
	added_at INTEGER NOT NULL
);

-- One emailed link and code. Only keyed hashes are stored.
CREATE TABLE login_requests (
	id TEXT PRIMARY KEY,
	email TEXT NOT NULL,
	token_hash TEXT NOT NULL UNIQUE,
	code_hash TEXT NOT NULL,
	expires_at INTEGER NOT NULL,
	consumed_at INTEGER,
	attempts INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX login_requests_email ON login_requests (email, expires_at);

CREATE TABLE sessions (
	token_hash TEXT PRIMARY KEY,
	email TEXT NOT NULL,
	created_at INTEGER NOT NULL,
	last_seen_at INTEGER NOT NULL,
	expires_at INTEGER NOT NULL
);
CREATE INDEX sessions_email ON sessions (email);

CREATE TRIGGER end_sessions_of_removed_email AFTER DELETE ON allowed_emails
BEGIN
	DELETE FROM sessions WHERE email = OLD.email;
	DELETE FROM login_requests WHERE email = OLD.email;
END;

CREATE TABLE rate_limits (
	key TEXT PRIMARY KEY,
	window_ends_at INTEGER NOT NULL,
	count INTEGER NOT NULL
);
