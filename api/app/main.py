"""PrivateCounsel API.

/ask answers a question from one matter's documents only, with citations to document and page.
/ serves a minimal page for asking questions; citations open the PDF at the cited page.
"""
import logging
import time
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

import psycopg
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from openai import OpenAI
from psycopg_pool import ConnectionPool, PoolTimeout
from pydantic import BaseModel

from ingestion import db
from retrieval.answer import answer_question

from .config import settings

STATIC = Path(__file__).with_name("static")
# Redactions and removed sentences (retrieval/answer.py) are logged as warnings, with the time, for review.
logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

log = logging.getLogger(__name__)
DB_WAIT_SECONDS = 60  # how long startup waits for the database, which may still be starting in compose


def migrate_on_start(url=None, wait=DB_WAIT_SECONDS):
    """Bring the database up to date before serving (#78). Fails, stopping startup, if it can't."""
    deadline = time.monotonic() + wait
    while True:
        try:
            conn = db.connect(url)
            break
        except psycopg.OperationalError:
            if time.monotonic() > deadline:
                raise
            time.sleep(2)
    try:
        for name in db.migrate(conn):
            log.warning("Applied migration %s", name)
    finally:
        conn.close()


def open_pool(url=None):
    """A pool of open connections, so a request doesn't pay for connecting to Postgres each time (#83)."""
    pool = ConnectionPool(url or db.Settings().database_url, min_size=settings.db_pool_min,
                          max_size=settings.db_pool_max, timeout=settings.db_pool_timeout,
                          configure=db.configure, kwargs={"connect_timeout": 5}, open=False)
    pool.open()
    return pool


pool: ConnectionPool | None = None  # opened at startup, after the migrations


@asynccontextmanager
async def lifespan(app):
    global pool
    migrate_on_start(settings.database_url or None)
    pool = open_pool(settings.database_url or None)
    try:
        yield
    finally:
        pool.close()
        pool = None


app = FastAPI(title="PrivateCounsel API", version="0.1.0", lifespan=lifespan)
llm = OpenAI(base_url=settings.llm_base_url, api_key=settings.vllm_api_key)


def get_db():
    """A connection from the pool for the length of one request, then back to the pool."""
    if pool is None:
        raise HTTPException(status_code=503, detail="The API is still starting")
    with pool.connection() as conn:
        yield conn


@lru_cache
def get_embedder():
    """The embedding model, loaded on the first question rather than at startup."""
    from ingestion.embed import Embedder

    return Embedder()


class AskRequest(BaseModel):
    question: str
    # No permission check yet: login and per-matter access control come in Phase 4.
    matter_id: str


class Citation(BaseModel):
    number: int  # the [n] used in the answer
    document_id: int
    title: str
    heading: str
    page_start: int
    page_end: int


class SourceWarning(BaseModel):
    """A source the model read that contains text addressed to an AI system (possible prompt injection)."""
    number: int
    document_id: int
    title: str
    page_start: int
    page_end: int
    phrases: list[str]


class RemovedSentence(BaseModel):
    """A sentence removed from the answer because it copied text addressed to AI systems in this source.
    The sentence itself is logged, not returned: showing it would deliver what the planted text asked for."""
    number: int
    document_id: int
    title: str
    page_start: int
    page_end: int


class GroundingFlag(BaseModel):
    """A sentence stating a value (amount, date, period, section) that its cited source doesn't support."""
    sentence: str
    value: str
    reason: str


class AskResponse(BaseModel):
    answer: str
    found: bool  # False when the matter's documents don't answer the question
    cited: bool  # False when the answer cites no source, so it can't be checked
    citations: list[Citation]
    warnings: list[SourceWarning]
    removed_sentences: list[RemovedSentence]
    grounding_flags: list[GroundingFlag]
    model: str


HEALTH_DB_TIMEOUT = 3.0  # seconds: a healthcheck should answer quickly, not wait out the pool's timeout


def database_reachable():
    if pool is None:
        return False
    try:
        with pool.connection(timeout=HEALTH_DB_TIMEOUT) as conn:
            conn.execute("SELECT 1")
        return True
    except (PoolTimeout, psycopg.Error):
        return False


@app.get("/health")
def health():
    """Up and able to reach the database: what the compose healthcheck asks (#83).

    When the database can't be reached it answers 503, so the service is reported unhealthy, not "up".
    """
    if not database_reachable():
        return JSONResponse({"status": "error", "database": "unreachable", "model": settings.llm_model},
                            status_code=503)
    return {"status": "ok", "database": "ok", "model": settings.llm_model}


@app.post("/ask", response_model=AskResponse)
def ask(req: AskRequest, conn=Depends(get_db), embedder=Depends(get_embedder)) -> AskResponse:
    result = answer_question(conn, embedder, llm, settings.llm_model, req.question, req.matter_id)
    return AskResponse(
        answer=result.text,
        found=result.found,
        cited=result.cited,
        citations=[Citation(**vars(c)) for c in result.citations],
        warnings=[SourceWarning(**vars(w)) for w in result.warnings],
        removed_sentences=[RemovedSentence(number=r.number, document_id=r.document_id, title=r.title,
                                           page_start=r.page_start, page_end=r.page_end)
                           for r in result.removed_sentences],
        grounding_flags=[GroundingFlag(sentence=f.sentence, value=f.value, reason=f.reason)
                         for f in result.grounding_flags],
        model=settings.llm_model,
    )


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/matters/{matter_id}/documents/{document_id}/file")
def document_file(matter_id: str, document_id: int, conn=Depends(get_db)) -> FileResponse:
    """The original PDF, shown in the browser; add #page=N to the URL to open it at a page.

    Only returned for the matter it belongs to, so a document can't be fetched by guessing its ID from
    another matter. (Whether the user may see the matter at all is checked once logins exist, Phase 4.)
    """
    row = conn.execute("SELECT title, file_path FROM documents WHERE id = %s AND matter_id = %s",
                       (document_id, matter_id)).fetchone()
    if row is None or not Path(row[1]).is_file():
        raise HTTPException(status_code=404, detail="Document not found")
    title, file_path = row
    return FileResponse(file_path, media_type="application/pdf", filename=f"{title}.pdf",
                        content_disposition_type="inline")

