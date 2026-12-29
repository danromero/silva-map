-- Cloudflare Access is now the only login, so the email sign-in's tables go.
DROP TRIGGER IF EXISTS end_sessions_of_removed_email;
DROP TABLE login_requests;
DROP TABLE sessions;
DROP TABLE rate_limits;

-- A device with an Access service token, and the person it acts for. client_id isn't secret.
CREATE TABLE device_tokens (
	client_id TEXT PRIMARY KEY,
	email TEXT NOT NULL,
	name TEXT NOT NULL,
	added_at INTEGER NOT NULL
);

CREATE TRIGGER remove_devices_of_removed_email AFTER DELETE ON allowed_emails
BEGIN
	DELETE FROM device_tokens WHERE email = OLD.email;
END;
