-- Conversations (#116, decision 025): each user's chats in a matter, kept for CONVERSATION_RETENTION_DAYS after
-- the last message (90 by default), and deletable by their owner. They're client data: backed up with the rest.

CREATE TABLE conversations (
    id             bigserial PRIMARY KEY,
    user_id        bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    matter_id      text NOT NULL REFERENCES matters (id) ON DELETE CASCADE,
    title          text NOT NULL,                 -- the first question, shortened
    created_at     timestamptz NOT NULL DEFAULT now(),
    last_active_at timestamptz NOT NULL DEFAULT now()  -- retention counts from here
);
CREATE INDEX conversations_owner ON conversations (user_id, matter_id, last_active_at DESC);
CREATE INDEX conversations_last_active ON conversations (last_active_at);

CREATE TABLE messages (
    id              bigserial PRIMARY KEY,
    conversation_id bigint NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    role            text NOT NULL CHECK (role IN ('user', 'assistant')),
    text            text NOT NULL,                -- for an answer: only what reached the user
    found           boolean,                      -- assistant only
    partial         boolean NOT NULL DEFAULT false,  -- the model stopped with "not found" after some sentences
    failed          boolean NOT NULL DEFAULT false,  -- the answer couldn't be finished
    citations       jsonb NOT NULL DEFAULT '[]',  -- [Citation], as in docs/api.md
    warnings        jsonb NOT NULL DEFAULT '[]',  -- [SourceWarning]
    removed         jsonb NOT NULL DEFAULT '[]',  -- [RemovedSentence]: where a sentence was removed, never its text
    flags           jsonb NOT NULL DEFAULT '[]',  -- [{sentence_index, value, reason}]
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX messages_conversation ON messages (conversation_id, id);

-- Exporting a conversation is audited (Manas, 23 Dec).
ALTER TABLE audit_log DROP CONSTRAINT audit_log_action_check;
ALTER TABLE audit_log ADD CONSTRAINT audit_log_action_check CHECK (action IN
    ('ask', 'open_document', 'upload', 'login', 'login_failed', 'membership_change', 'chat_export'));
ALTER TABLE audit_log ADD COLUMN conversation_id bigint;  -- no foreign key: entries outlive the conversation
