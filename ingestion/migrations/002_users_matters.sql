-- 002: users, matters and who may see which matter (#79). Login itself comes in #80.

CREATE TABLE users (
    id            bigserial PRIMARY KEY,
    email         text NOT NULL,                 -- stored lower-case; the login name
    password_hash text NOT NULL,                 -- argon2id, in its standard encoded form ($argon2id$...)
    is_admin      boolean NOT NULL DEFAULT false,
    disabled      boolean NOT NULL DEFAULT false,  -- can't log in; kept, not deleted, for the audit log (#82)
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT users_email_lower CHECK (email = lower(email))
);
CREATE UNIQUE INDEX users_email ON users (email);

CREATE TABLE matters (
    id         text PRIMARY KEY,                 -- the matter ID already used by documents and chunks
    name       text NOT NULL,                    -- shown to users
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE matter_members (
    user_id   bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    matter_id text NOT NULL REFERENCES matters (id) ON DELETE CASCADE,
    added_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, matter_id)
);
CREATE INDEX matter_members_matter ON matter_members (matter_id);

-- Every matter that already has documents (e.g. "public-corpus") becomes a matter, named after its ID.
INSERT INTO matters (id, name) SELECT DISTINCT matter_id, matter_id FROM documents;

-- From now on, a document belongs to a matter that exists.
ALTER TABLE documents ADD CONSTRAINT documents_matter FOREIGN KEY (matter_id) REFERENCES matters (id);
