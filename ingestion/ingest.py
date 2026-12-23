"""Parse, chunk, embed and store documents in PostgreSQL + pgvector.

Usage: python -m ingestion.ingest [--matter public-corpus] [--kinds act,judgment]
                                  [--manifest data/corpus/manifest.json]

Reads the corpus manifest written by corpus/fetch_corpus.py. Unchanged documents are skipped, and a
changed one replaces its old chunks, so the command can be re-run safely.
"""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

from ingestion import db
from ingestion.chunk import CHUNKER_VERSION, chunk_pages
from ingestion.embed import CHUNK_TOKENS, Embedder, passage_text
from ingestion.instructions import find_instructions
from ingestion.parse import parse_pdf

DEFAULT_MANIFEST = db.ROOT / "data" / "corpus" / "manifest.json"


def ingest_document(conn, embedder, *, matter_id, source_key, title, path, progress=None):
    """Store one PDF and its chunks. Returns the number of chunks, or None if it was unchanged.

    Unchanged means the same file, embedding model and chunking; a change to any of them re-ingests.
    progress(stage, done, total, ocr), if given, is called with stage "page" before each page (see
    parse.parse_pdf), then once with "embedding" (#85).
    """
    path = Path(path)
    sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
    chunking = f"v{CHUNKER_VERSION}/{CHUNK_TOKENS} tokens"
    stored = conn.execute(
        "SELECT sha256, embedding_model, chunking FROM documents WHERE matter_id = %s AND source_key = %s",
        (matter_id, source_key)).fetchone()
    if stored == (sha256, embedder.name, chunking):
        return None

    # The slow work (OCR, embedding) happens before the transaction, so it isn't held open for minutes.
    if progress:
        pages = parse_pdf(path, on_page=lambda done, total, ocr: progress("page", done, total, ocr))
    else:
        pages = parse_pdf(path)
    if progress:
        progress("embedding", len(pages), len(pages), False)
    chunks = chunk_pages(pages, max_tokens=CHUNK_TOKENS, count_tokens=embedder.count_tokens)
    vectors = embedder.embed_passages([passage_text(title, c.heading, c.text) for c in chunks]) if chunks else []
    ocr_pages = {p.number for p in pages if p.ocr}

    # Replace the old version in one transaction: a search never sees half a document.
    with conn.transaction():
        db.ensure_matter(conn, matter_id)
        conn.execute("DELETE FROM documents WHERE matter_id = %s AND source_key = %s", (matter_id, source_key))
        document_id = conn.execute(
            """INSERT INTO documents (matter_id, source_key, title, file_path, sha256, pages, embedding_model,
                                     chunking)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (matter_id, source_key, title, str(path), sha256, len(pages), embedder.name, chunking)).fetchone()[0]
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO chunks (document_id, matter_id, chunk_index, heading, text, page_start, page_end,
                                       ocr, contents, embedding)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [(document_id, matter_id, i, c.heading, c.text, c.page_start, c.page_end,
                  any(n in ocr_pages for n in range(c.page_start, c.page_end + 1)), c.contents, vector)
                 for i, (c, vector) in enumerate(zip(chunks, vectors))])
    return len(chunks)


def flagged_pages(conn, matter_id, source_key):
    """(page, phrases) for each stored chunk of a document that addresses an AI system (see instructions.py)."""
    rows = conn.execute(
        """SELECT c.page_start, c.text FROM chunks c JOIN documents d ON d.id = c.document_id
           WHERE d.matter_id = %s AND d.source_key = %s ORDER BY c.chunk_index""", (matter_id, source_key))
    return [(page, phrases) for page, text in rows if (phrases := find_instructions(text))]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--matter", default="public-corpus", help="matter ID to store the documents under")
    parser.add_argument("--kinds", default="act,judgment", help="manifest kinds to ingest, e.g. 'scan'")
    args = parser.parse_args(argv)

    kinds = set(args.kinds.split(","))
    entries = [e for e in json.loads(args.manifest.read_text())["documents"] if e["kind"] in kinds]
    conn = db.connect()
    db.migrate(conn)
    embedder = Embedder()

    for entry in entries:
        started = time.time()
        count = ingest_document(conn, embedder, matter_id=args.matter, source_key=entry["id"],
                                title=entry["title"], path=args.manifest.parent / entry["file"])
        status = "unchanged" if count is None else f"{count:4} chunks"
        print(f"{status:>12}  {time.time() - started:5.1f}s  {entry['id']}")
        for page, phrases in flagged_pages(conn, args.matter, entry["id"]):
            print(f"{'':>12}  warning: p. {page} has text addressed to AI systems: {'; '.join(phrases)}")

    documents, chunks = conn.execute(
        """SELECT (SELECT count(*) FROM documents WHERE matter_id = %(m)s),
                  (SELECT count(*) FROM chunks WHERE matter_id = %(m)s)""", {"m": args.matter}).fetchone()
    print(f"\nmatter '{args.matter}': {documents} documents, {chunks} chunks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
