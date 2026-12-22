-- Login sessions and failed logins (#80, decision 017).

-- One row per logged-in browser. The cookie holds a random token; only its SHA-256 is stored, so a copy of
-- the database (a backup, say) can't be used to take over a session. Deleting the row logs that browser
-- out at once, which is why sessions are kept here and not in signed tokens (decision 017).
CREATE TABLE sessions (
    token_hash   bytea PRIMARY KEY,
    user_id      bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    csrf_token   text NOT NULL,                      -- sent back by the page in X-CSRF-Token
    created_at   timestamptz NOT NULL DEFAULT now(),  -- for the absolute expiry
    last_seen_at timestamptz NOT NULL DEFAULT now()   -- for the idle expiry
);
CREATE INDEX sessions_user ON sessions (user_id);

-- Failed logins, for the rate limit. The email is stored whether or not an account has it, so the limit
-- behaves the same for both and doesn't reveal which emails exist.
CREATE TABLE login_failures (
    id     bigserial PRIMARY KEY,
    email  text NOT NULL,
    ip     text NOT NULL,
    at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX login_failures_email ON login_failures (email, at);
CREATE INDEX login_failures_ip ON login_failures (ip, at);
