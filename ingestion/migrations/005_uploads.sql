-- 005: uploads, each one also the job that ingests it (#85, decision 020). The API's worker thread claims
-- queued rows with SELECT ... FOR UPDATE SKIP LOCKED: Postgres is the queue, no Celery or Redis.

CREATE TABLE uploads (
    id            bigserial PRIMARY KEY,
    matter_id     text NOT NULL REFERENCES matters (id),
    user_email    text NOT NULL,               -- who uploaded it, as it was then
    filename      text NOT NULL,               -- as the user named it: shown, never used as a path
    sha256        text NOT NULL,
    file_path     text NOT NULL,               -- <UPLOAD_DIR>/<matter>/<sha256>.pdf
    state         text NOT NULL DEFAULT 'queued' CHECK (state IN
                      ('queued', 'parsing', 'ocr', 'embedding', 'done', 'failed')),
    pages_done    integer NOT NULL DEFAULT 0,
    pages_total   integer,                      -- known once the PDF has been opened
    error         text,                         -- for people; set only when failed
    flagged_pages jsonb NOT NULL DEFAULT '[]',  -- [{"page", "reason", "phrases"}], see docs/api.md
    document_id   bigint REFERENCES documents (id) ON DELETE SET NULL,
    attempts      integer NOT NULL DEFAULT 0,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX uploads_queued ON uploads (id) WHERE state = 'queued';
CREATE INDEX uploads_matter ON uploads (matter_id, created_at DESC);
-- One live copy of a file per matter: a second upload of the same file is refused (a failed one may be
-- uploaded again).
CREATE UNIQUE INDEX uploads_one_per_file ON uploads (matter_id, sha256) WHERE state <> 'failed';
