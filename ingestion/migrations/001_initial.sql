-- 001: tables for ingested documents and their chunks (the schema before migrations, #78).
-- Every statement is safe to re-run, so applying it to a database made before #78 only records it as applied.
-- Later migrations don't need to be: each one runs once, in order (ingestion/db.py, decision 015).

CREATE TABLE IF NOT EXISTS documents (
    id              bigserial PRIMARY KEY,
    matter_id       text NOT NULL,          -- the case or client file the document belongs to
    source_key      text NOT NULL,          -- stable name within the matter, e.g. the corpus id
    title           text NOT NULL,
    file_path       text NOT NULL,
    sha256          text NOT NULL,          -- re-ingesting an unchanged file is skipped
    pages           integer NOT NULL,
    embedding_model text NOT NULL,          -- vectors from different models can't be compared
    chunking        text NOT NULL DEFAULT '',  -- chunker version and size, e.g. "v2/400 tokens"
    ingested_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (matter_id, source_key)
);

CREATE TABLE IF NOT EXISTS chunks (
    id          bigserial PRIMARY KEY,
    document_id bigint NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    matter_id   text NOT NULL,              -- copied from documents so search can filter without a join
    chunk_index integer NOT NULL,           -- order within the document
    heading     text NOT NULL,
    text        text NOT NULL,
    page_start  integer NOT NULL,           -- 1-based PDF pages, for citations (file.pdf#page=N)
    page_end    integer NOT NULL,
    ocr         boolean NOT NULL,           -- some of the text came from OCR, so may contain errors
    contents    boolean NOT NULL DEFAULT false,  -- an act's table of contents: kept, but not searched
    embedding   vector(768) NOT NULL,       -- bge-base-en-v1.5 (decision 005)
    -- Words for keyword search (decision 006), kept in sync by Postgres. Heading words weigh more.
    tsv         tsvector GENERATED ALWAYS AS (
                    setweight(to_tsvector('english', heading), 'A') || setweight(to_tsvector('english', text), 'B')
                ) STORED,
    UNIQUE (document_id, chunk_index)
);

-- Columns added after the first version, for databases created before them.
ALTER TABLE documents ADD COLUMN IF NOT EXISTS chunking text NOT NULL DEFAULT '';
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS contents boolean NOT NULL DEFAULT false;
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS tsv tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('english', heading), 'A') || setweight(to_tsvector('english', text), 'B')
) STORED;

-- Approximate nearest-neighbour index for cosine distance (the <=> operator).
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunks_matter_id ON chunks (matter_id);
-- Inverted index for keyword search: finds the chunks containing given words without reading them all.
CREATE INDEX IF NOT EXISTS chunks_tsv_gin ON chunks USING gin (tsv);
