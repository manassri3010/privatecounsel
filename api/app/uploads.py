"""Uploads (#85, decision 020): checked, stored outside anything served, then ingested in the background.

- **Checks, in order:** the size, while the body streams in; the `%PDF-` signature; PyMuPDF opening it, with
  pages and no password. The filename and Content-Type are never trusted.
- **Storage:** <UPLOAD_DIR>/<matter>/<sha256>.pdf, named by the file's hash, never by the user's filename.
  It's served only through the permission-checked document route.
- **The queue is the uploads table.** A worker thread in the API claims the oldest queued upload with
  SELECT ... FOR UPDATE SKIP LOCKED, so two workers never take the same one.
"""

import hashlib
import logging
import os
import re
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb
import pymupdf

from ingestion.ingest import flagged_pages, ingest_document

from . import audit
from .auth import ApiError
from .config import settings

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
CHUNK = 1024 * 1024
SIGNATURE_WITHIN = 1024  # the PDF spec lets "%PDF-" start anywhere in the first 1024 bytes
MULTIPART_OVERHEAD = 64 * 1024  # room for the multipart headers around the file
IN_PROGRESS = ("parsing", "ocr", "embedding")
IDLE_SECONDS = 2.0
FAILED_MESSAGE = "The document couldn't be processed. Try again, or ask your admin to check the server log."
# An upload interrupted this many times by the API stopping is failed, not queued again: a PDF that crashes
# the process (a MuPDF bug, or running out of memory) would otherwise crash it again at every start.
MAX_ATTEMPTS = 3
INTERRUPTED_MESSAGE = ("The server stopped while processing this document, several times. It may be too large "
                       "or damaged. Try again, or ask your admin to check the server log.")


def upload_dir():
    path = Path(settings.upload_dir)
    return path if path.is_absolute() else ROOT / path


def max_bytes():
    return settings.upload_max_mb * 1024 * 1024


def too_large():
    return ApiError(413, "too_large", f"The file is over the {settings.upload_max_mb} MB limit.")


def not_a_pdf(message="The file isn't a PDF."):
    return ApiError(415, "not_a_pdf", message)


def title_from(filename):
    """A document title from the user's filename: its stem, without control characters, at most 200 chars."""
    stem = Path((filename or "").replace("\\", "/")).stem
    stem = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", stem)).strip()
    return stem[:200] or "Untitled document"


def check_pdf(path):
    """Raises 415 not_a_pdf unless the file is a PDF that opens, has pages and needs no password."""
    with open(path, "rb") as f:
        if b"%PDF-" not in f.read(SIGNATURE_WITHIN):
            raise not_a_pdf()
    try:
        with pymupdf.open(path, filetype="pdf") as doc:
            if doc.needs_pass:
                raise not_a_pdf("The PDF is password-protected. Remove the password and upload it again.")
            if doc.page_count == 0:
                raise not_a_pdf("The PDF has no pages.")
            doc.load_page(0)
    except ApiError:
        raise
    except Exception:
        raise not_a_pdf("The PDF is damaged and can't be opened.") from None


def store(conn, user_email, matter_id, filename, source):
    """Checks the uploaded file (an open binary file), stores it and queues it. Returns the upload's id.

    The caller has already checked that the user is a member of the matter.
    """
    folder = upload_dir() / matter_id
    if folder.resolve().parent != upload_dir().resolve():  # a matter ID can't climb out of the folder
        raise ApiError(400, "invalid_request", "Bad matter ID")
    folder.mkdir(parents=True, exist_ok=True)
    partial = folder / f".partial-{uuid.uuid4().hex}"
    digest, size = hashlib.sha256(), 0
    try:
        with open(partial, "wb") as out:
            while chunk := source.read(CHUNK):
                size += len(chunk)
                if size > max_bytes():
                    raise too_large()
                digest.update(chunk)
                out.write(chunk)
        if size == 0:
            raise not_a_pdf("The file is empty.")
        check_pdf(partial)
        sha256 = digest.hexdigest()
        final = folder / f"{sha256}.pdf"
        existing = conn.execute("SELECT title FROM documents WHERE matter_id = %s AND sha256 = %s",
                                (matter_id, sha256)).fetchone()
        if existing:
            raise ApiError(409, "duplicate", f"This file is already in the matter, as \u201c{existing[0]}\u201d.")
        title = title_from(filename)
        try:
            with conn.transaction():
                upload_id = conn.execute(
                    """INSERT INTO uploads (matter_id, user_email, filename, sha256, file_path)
                       VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                    (matter_id, user_email, title, sha256, str(final))).fetchone()[0]
                audit.record(conn, "upload", user_email, matter_id, sources=[audit.Source(None, title)])
        except psycopg.errors.UniqueViolation:
            raise ApiError(409, "duplicate", "This file is already being uploaded to the matter.") from None
        os.replace(partial, final)
        return upload_id
    finally:
        partial.unlink(missing_ok=True)


def status(conn, matter_id, upload_id):
    row = conn.execute(
        """SELECT id, document_id, filename, state, pages_done, pages_total, error, flagged_pages
           FROM uploads WHERE id = %s AND matter_id = %s""", (upload_id, matter_id)).fetchone()
    if row is None:
        raise ApiError(404, "not_found", "Upload not found")
    keys = ("upload_id", "document_id", "title", "state", "pages_done", "pages_total", "error", "flagged_pages")
    return dict(zip(keys, row))


def retry(conn, matter_id, upload_id):
    """Queues a failed upload again. 409 unless it failed."""
    state = status(conn, matter_id, upload_id)["state"]
    if state != "failed":
        raise ApiError(409, "not_failed", "Only a failed upload can be retried.")
    try:
        conn.execute("""UPDATE uploads SET state = 'queued', error = NULL, pages_done = 0, attempts = 0,
                               updated_at = now() WHERE id = %s AND state = 'failed'""", (upload_id,))
    except psycopg.errors.UniqueViolation:
        raise ApiError(409, "duplicate", "This file has been uploaded to the matter again since.") from None


# --- The worker

def recover(conn):
    """At startup: each upload left mid-way by a stopped API is reset and queued again, unless it has been
    interrupted MAX_ATTEMPTS times, when it's failed. Returns (queued again, failed).

    Its progress is reset: ingesting starts again from the first page, and the document's rows are only
    written at the end, in one transaction, so nothing half-done is left. Assumes one API process does the
    work, as in compose (decision 020).
    """
    with conn.transaction():
        failed = conn.execute(
            """UPDATE uploads SET state = 'failed', error = %s, updated_at = now()
               WHERE state IN ('parsing', 'ocr', 'embedding') AND attempts >= %s""",
            (INTERRUPTED_MESSAGE, MAX_ATTEMPTS)).rowcount
        queued = conn.execute(
            """UPDATE uploads SET state = 'queued', pages_done = 0, updated_at = now()
               WHERE state IN ('parsing', 'ocr', 'embedding')""").rowcount
    if failed:
        log.warning("%s uploads were interrupted %s times and are marked failed", failed, MAX_ATTEMPTS)
    return queued, failed


def start(pool, get_embedder):
    """At API startup: recovers interrupted uploads, then starts the worker, which picks them up first."""
    with pool.connection() as conn:
        queued, _ = recover(conn)
    if queued:
        log.warning("Queued %s unfinished uploads again", queued)
    worker = Worker(pool, get_embedder)
    worker.start()
    return worker


@dataclass
class Job:
    id: int
    matter_id: str
    title: str
    sha256: str
    file_path: str


def claim(conn):
    row = conn.execute(
        """UPDATE uploads SET state = 'parsing', attempts = attempts + 1, pages_done = 0, updated_at = now()
           WHERE id = (SELECT id FROM uploads WHERE state = 'queued' ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
           RETURNING id, matter_id, filename, sha256, file_path""").fetchone()
    return Job(*row) if row else None


def run_once(conn, get_embedder):
    """Ingests the oldest queued upload, if there is one. Returns whether there was."""
    job = claim(conn)
    if job is None:
        return False
    ocr_pages, state = [], ["parsing"]

    def progress(stage, done, total, ocr):
        if stage == "page" and ocr:
            ocr_pages.append(done + 1)
        # parsing -> ocr -> embedding, never back: a text page after a scanned one stays "ocr"
        state[0] = "embedding" if stage == "embedding" else ("ocr" if ocr or state[0] == "ocr" else "parsing")
        conn.execute("UPDATE uploads SET state = %s, pages_done = %s, pages_total = %s, updated_at = now() "
                     "WHERE id = %s", (state[0], done, total, job.id))

    source_key = f"upload-{job.sha256}"
    try:
        ingest_document(conn, get_embedder(), matter_id=job.matter_id, source_key=source_key, title=job.title,
                        path=job.file_path, progress=progress)
        document_id = conn.execute("SELECT id FROM documents WHERE matter_id = %s AND source_key = %s",
                                   (job.matter_id, source_key)).fetchone()[0]
        flags = [{"page": p, "reason": "ocr", "phrases": []} for p in ocr_pages]
        flags += [{"page": p, "reason": "ai_instructions", "phrases": phrases}
                  for p, phrases in flagged_pages(conn, job.matter_id, source_key)]
        flags.sort(key=lambda f: (f["page"], f["reason"]))
        conn.execute("""UPDATE uploads SET state = 'done', document_id = %s, flagged_pages = %s,
                               pages_done = pages_total, updated_at = now() WHERE id = %s""",
                     (document_id, Jsonb(flags), job.id))
    except Exception:
        log.exception("Upload %s (matter %s) failed", job.id, job.matter_id)
        conn.execute("UPDATE uploads SET state = 'failed', error = %s, updated_at = now() WHERE id = %s",
                     (FAILED_MESSAGE, job.id))
    return True


class Worker(threading.Thread):
    """Runs queued uploads one at a time, with a pooled connection. wake() starts it at once on upload."""

    def __init__(self, pool, get_embedder):
        super().__init__(name="upload-worker", daemon=True)
        self.pool, self.get_embedder = pool, get_embedder
        self._wakeup, self._stopping = threading.Event(), threading.Event()

    def wake(self):
        self._wakeup.set()

    def stop(self):
        self._stopping.set()
        self._wakeup.set()

    def run(self):
        while not self._stopping.is_set():
            busy = False
            try:
                with self.pool.connection() as conn:
                    busy = run_once(conn, self.get_embedder)
            except Exception:
                log.exception("The upload worker couldn't reach the database")
            if not busy:
                self._wakeup.wait(IDLE_SECONDS)
                self._wakeup.clear()
