"""Storage tests against a real PostgreSQL + pgvector (docker compose db locally, a service container in CI).

Each test runs in its own temporary schema, dropped afterwards, so real data is never touched.
"""

from fakes import FakeEmbedder, make_pdf
from ingestion import db, ingest
from ingestion.parse import Page


ACT_PAGES = [
    "CHAPTER II\n10. What agreements are contracts.—All agreements are contracts if they are made by the "
    "free consent of parties competent to contract.",
    "11. Who are competent to contract.—Every person is competent to contract who is of the age of majority.",
]


def store(conn, path, matter="matter-a", key="act", title="The Indian Contract Act, 1872"):
    return ingest.ingest_document(conn, FakeEmbedder(), matter_id=matter, source_key=key, title=title, path=path)


def test_migrating_an_up_to_date_database_does_nothing(conn):
    assert db.migrate(conn) == []


def test_stores_document_and_chunks_with_pages_headings_and_vectors(conn, tmp_path):
    path = make_pdf(tmp_path / "act.pdf", ACT_PAGES)

    assert store(conn, path) == 2  # one chunk per act section

    doc = conn.execute("SELECT matter_id, source_key, title, pages, embedding_model FROM documents").fetchone()
    assert doc == ("matter-a", "act", "The Indian Contract Act, 1872", 2, "fake-model@1")
    rows = conn.execute("SELECT heading, page_start, page_end, ocr FROM chunks ORDER BY chunk_index").fetchall()
    assert rows == [("CHAPTER II > 10. What agreements are contracts.", 1, 1, False),
                    ("CHAPTER II > 11. Who are competent to contract.", 2, 2, False)]
    embedding = conn.execute("SELECT embedding FROM chunks LIMIT 1").fetchone()[0]
    assert embedding.to_numpy().shape == (768,)


def test_unchanged_document_is_skipped_and_changed_one_replaced(conn, tmp_path):
    path = make_pdf(tmp_path / "act.pdf", ACT_PAGES)
    store(conn, path)
    first_id = conn.execute("SELECT id FROM documents").fetchone()[0]

    assert store(conn, path) is None  # same file, same model: nothing to do
    make_pdf(path, ACT_PAGES + ["73. Compensation for loss or damage caused by breach of contract.—When a "
                                "contract has been broken, the party who suffers is entitled to compensation."])
    assert store(conn, path) == 3

    assert conn.execute("SELECT count(*), max(pages), min(id) FROM documents").fetchone() == (1, 3, first_id + 1)
    assert conn.execute("SELECT count(*) FROM chunks").fetchone()[0] == 3  # old chunks gone, not duplicated


def test_a_new_chunker_version_or_size_re_ingests_an_unchanged_file(conn, tmp_path, monkeypatch):
    path = make_pdf(tmp_path / "act.pdf", ACT_PAGES)
    store(conn, path)

    monkeypatch.setattr(ingest, "CHUNKER_VERSION", 99)
    assert store(conn, path) == 2
    monkeypatch.setattr(ingest, "CHUNK_TOKENS", 300)
    assert store(conn, path) == 2

    assert conn.execute("SELECT chunking FROM documents").fetchone()[0] == "v99/300 tokens"


def test_nearest_neighbour_search_respects_the_matter(conn, tmp_path):
    path = make_pdf(tmp_path / "act.pdf", ACT_PAGES)
    store(conn, path, matter="matter-a")
    store(conn, path, matter="matter-b")
    target = conn.execute("SELECT embedding FROM chunks WHERE matter_id = 'matter-b'").fetchone()[0]

    rows = conn.execute(
        "SELECT matter_id, embedding <=> %s AS distance FROM chunks WHERE matter_id = %s ORDER BY distance",
        (target, "matter-a")).fetchall()

    assert {matter for matter, _ in rows} == {"matter-a"}  # matter-b's identical chunk is never returned


def test_chunks_from_ocr_pages_are_flagged(conn, tmp_path, monkeypatch):
    path = make_pdf(tmp_path / "scan.pdf", ["placeholder"])
    pages = [Page(1, "HEADNOTES\n" + "Typed page. " * 30, ocr=False), Page(2, "Scanned page. " * 30, ocr=True)]
    monkeypatch.setattr(ingest, "parse_pdf", lambda p: pages)
    monkeypatch.setattr(ingest, "CHUNK_TOKENS", 70)  # one page per chunk

    assert store(conn, path) == 2

    assert conn.execute("SELECT page_start, ocr FROM chunks ORDER BY chunk_index").fetchall() == [
        (1, False), (2, True)]


def test_deleting_a_document_deletes_its_chunks(conn, tmp_path):
    store(conn, make_pdf(tmp_path / "act.pdf", ACT_PAGES))

    conn.execute("DELETE FROM documents")

    assert conn.execute("SELECT count(*) FROM chunks").fetchone()[0] == 0
