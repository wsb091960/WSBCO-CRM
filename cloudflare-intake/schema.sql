CREATE TABLE IF NOT EXISTS registrations (
    response_id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL UNIQUE,
    fingerprint TEXT NOT NULL,
    first_name TEXT NOT NULL,
    last_name TEXT NOT NULL,
    email TEXT NOT NULL,
    contact_id INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending', 'sending', 'sent', 'review')),
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS registration_queue ON registrations(state, created_at);
