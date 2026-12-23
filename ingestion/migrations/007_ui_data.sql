-- Data the UI's screens show (#130; docs/design/README.md, approved 23 Dec).

-- A display name ("Manas S.") and a label ("associate"). The label grants nothing: is_admin does.
ALTER TABLE users ADD COLUMN name text;
ALTER TABLE users ADD COLUMN title text;

ALTER TABLE matters ADD COLUMN client text;
ALTER TABLE matters ADD COLUMN description text;
ALTER TABLE matters ADD COLUMN status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'on_hold', 'closed'));

-- Pages to check, worked out once from the chunks: {"ocr_pages": [...], "ai_text_pages": [...]}.
-- NULL until first worked out; a re-ingested document is a new row, so it starts NULL again.
ALTER TABLE documents ADD COLUMN flags jsonb;
