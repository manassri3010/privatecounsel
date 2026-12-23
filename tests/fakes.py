"""Test doubles shared by the ingestion and retrieval tests."""

import hashlib

import numpy as np
import pymupdf

from ingestion import db


class FakeEmbedder:
    """Deterministic stand-in for BGE: one token per word, and a fixed unit vector per text.

    A query embeds to the same vector as an identical passage, so tests can aim at a chunk exactly.
    """

    name = "fake-model@1"

    def count_tokens(self, text):
        return len(text.split())

    def vector(self, text):
        seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:4], "little")
        v = np.random.default_rng(seed).standard_normal(768)
        return v / np.linalg.norm(v)

    def embed_passages(self, passages):
        return np.array([self.vector(p) for p in passages])

    def embed_query(self, question):
        return self.vector(question)


def make_pdf(path, pages):
    with pymupdf.open() as doc:
        for text in pages:
            page = doc.new_page()
            page.insert_htmlbox(page.rect + (72, 72, -72, -72), text.replace("\n", "<br>"))  # Unicode font
        doc.save(path)
    return path


def add_document(conn, matter, title, chunks, path="data/corpus/doc.pdf", contents=False):
    """Insert a document and its chunks directly; each chunk is (text, page, vector).

    contents=True marks them all as an act's table of contents (ingestion/chunk.py).
    """
    db.ensure_matter(conn, matter)
    document_id = conn.execute(
        """INSERT INTO documents (matter_id, source_key, title, file_path, sha256, pages, embedding_model)
           VALUES (%s, %s, %s, %s, 'x', 99, 'fake') RETURNING id""", (matter, title, title, path)).fetchone()[0]
    for i, (text, page, vector) in enumerate(chunks):
        conn.execute(
            """INSERT INTO chunks (document_id, matter_id, chunk_index, heading, text, page_start, page_end, ocr,
                                   contents, embedding) VALUES (%s, %s, %s, 'HEADING', %s, %s, %s, false, %s, %s)""",
            (document_id, matter, i, text, page, page, contents, vector))
    return document_id


def nearby(vector, noise, seed):
    """A unit vector close to `vector`: the larger the noise, the further away."""
    v = vector + noise * np.random.default_rng(seed).standard_normal(768)
    return v / np.linalg.norm(v)



def member_of(conn, *matters, email="advocate@firm.example"):
    """A real user who is a member of these matters (created if need be), as the session current_user gives.

    For API tests about something other than login (dependency_overrides[current_user]): the membership
    check (#81) reads the database, so the user and the memberships must be in it.
    """
    from app.auth import Session
    user_id = conn.execute(
        """INSERT INTO users (email, password_hash) VALUES (%s, 'not-a-hash')
           ON CONFLICT (email) DO UPDATE SET email = excluded.email RETURNING id""", (email,)).fetchone()[0]
    for matter in matters:
        db.ensure_matter(conn, matter)
        conn.execute("INSERT INTO matter_members (user_id, matter_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                     (user_id, matter))
    return Session(user_id=user_id, email=email, is_admin=False, csrf_token="test-csrf")
