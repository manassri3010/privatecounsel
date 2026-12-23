"""PrivateCounsel API.

/ask answers a question from one matter's documents only, with citations to document and page.
/ serves a minimal page for asking questions; citations open the PDF at the cited page.
"""
import json
import logging
from datetime import datetime
import time
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from openai import OpenAI
from psycopg_pool import ConnectionPool, PoolTimeout
from pydantic import BaseModel
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException, MultiPartParser

from ingestion import db
from retrieval import intent as intents
from retrieval import replies, rewrite, stream
from retrieval.answer import NOT_FOUND_MESSAGE, TOP_K, Answer, answer_question
from retrieval.search import search

from . import audit, auth, conversations, maintenance, matters, uploads
from .auth import ApiError
from .config import settings

STATIC = Path(__file__).with_name("static")
ROOT = Path(__file__).resolve().parents[2]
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
worker: uploads.Worker | None = None  # ingests uploads in the background (#85)
housekeeping: maintenance.Maintenance | None = None  # daily purge of audit entries and conversations (022, 025)


@asynccontextmanager
async def lifespan(app):
    global pool, worker, housekeeping
    if settings.dev_insecure_cookies:
        log.warning("DEV_INSECURE_COOKIES is on: session cookies aren't Secure, and logins are accepted from "
                    "this machine only. Never use it on a server.")
    migrate_on_start(settings.database_url or None)
    pool = open_pool(settings.database_url or None)
    if settings.upload_worker:
        worker = uploads.start(pool, get_embedder)
    if settings.audit_retention_days > 0 or settings.conversation_retention_days > 0:
        housekeeping = maintenance.Maintenance(pool)
        housekeeping.start()
    try:
        yield
    finally:
        if housekeeping:
            housekeeping.stop()
            housekeeping.join(timeout=10)
            housekeeping = None
        if worker:
            worker.stop()
            worker.join(timeout=30)
            worker = None
        pool.close()
        pool = None


app = FastAPI(title="PrivateCounsel API", version="0.1.0", lifespan=lifespan)
llm = OpenAI(base_url=settings.llm_base_url, api_key=settings.vllm_api_key)

# Every error has the same shape, {"error": {"code", "message"}} (docs/api.md), so the page can branch on code.
HTTP_CODES = {400: "invalid_request", 401: "not_logged_in", 403: "forbidden", 404: "not_found",
              405: "method_not_allowed", 503: "unavailable"}


def error_response(status, code, message, headers=None):
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers)


@app.exception_handler(ApiError)
def api_error(request, exc):
    return error_response(exc.status, exc.code, exc.message, exc.headers)


@app.exception_handler(StarletteHTTPException)  # FastAPI's HTTPException, and the router's own 404 and 405
def http_error(request, exc):
    status = getattr(exc, "status_code", 500)
    return error_response(status, HTTP_CODES.get(status, "error"), str(getattr(exc, "detail", "Error")),
                          getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
def validation_error(request, exc):
    first = exc.errors()[0]
    field = ".".join(str(part) for part in first["loc"] if part != "body")
    return error_response(400, "invalid_request", f"{field}: {first['msg']}" if field else first["msg"])


def get_db():
    """A connection from the pool for the length of one request, then back to the pool."""
    if pool is None:
        raise HTTPException(status_code=503, detail="The API is still starting")
    with pool.connection() as conn:
        yield conn


def current_user(request: Request, conn=Depends(get_db)) -> auth.Session:
    """The logged-in user (401 if none), with the CSRF token checked on POST, PUT, PATCH and DELETE."""
    return auth.require_session(request, conn)


@lru_cache
def get_embedder():
    """The embedding model, loaded on the first question rather than at startup."""
    from ingestion.embed import Embedder

    return Embedder()


class LoginRequest(BaseModel):
    email: str
    password: str


class Me(BaseModel):
    user_id: int
    email: str
    name: str  # the display name, or the email when none is set (#130)
    initials: str
    title: str | None  # a label such as "associate"; grants nothing
    is_admin: bool
    csrf_token: str  # send back in X-CSRF-Token on every POST, PUT, PATCH and DELETE


class Person(BaseModel):
    """A user as the UI shows them (#130)."""
    user_id: int
    email: str
    name: str
    initials: str
    title: str | None
    is_admin: bool


class AdminUser(Person):
    disabled: bool


class NewMatter(BaseModel):
    name: str
    client: str | None = None
    description: str | None = None
    id: str | None = None  # made from the name when left out


class MatterChanges(BaseModel):
    name: str | None = None
    client: str | None = None
    description: str | None = None
    status: str | None = None


class NewMember(BaseModel):
    user_id: int


class AskRequest(BaseModel):
    question: str
    matter_id: str  # the user must be a member of it, or the answer is 404 (#81)
    conversation_id: int | None = None  # one of the user's conversations in this matter; none starts one (#116)


class Matter(BaseModel):
    id: str
    name: str
    client: str | None
    description: str | None
    status: str  # active, on_hold or closed
    document_count: int
    last_activity_at: datetime
    members: list[Person]


class DocumentFlags(BaseModel):
    ocr_pages: list[int]  # read by OCR: check names and numbers against the original
    ai_text_pages: list[int]  # text addressed to AI systems, kept out of answers


class Document(BaseModel):
    id: int | None  # null until an upload is done
    upload_id: int | None  # null for a document added with the ingest command
    title: str
    pages: int | None  # null until an upload has been opened
    uploaded_at: datetime
    status: str  # an upload state (docs/api.md): done for a document that can be searched
    added_by: str | None  # the uploader's name; null for a document added with the ingest command (#130)
    flags: DocumentFlags | None  # null until the document is done
    pages_done: int | None  # while an upload runs
    error: str | None  # a failed upload's reason


class UploadAccepted(BaseModel):
    upload_id: int
    state: str


class FlaggedPage(BaseModel):
    """A page for someone to check: read by OCR, so it may have errors, or holding text addressed to AI."""
    page: int
    reason: str  # "ocr" or "ai_instructions"
    phrases: list[str]  # ai_instructions: the phrases found; empty for ocr


class UploadStatus(BaseModel):
    upload_id: int
    document_id: int | None
    title: str
    state: str
    pages_done: int
    pages_total: int | None
    error: str | None
    flagged_pages: list[FlaggedPage]


class AuditEntry(BaseModel):
    """One audit log entry (docs/api.md). A field that doesn't apply to the action is null."""
    id: int
    time: datetime
    request_id: str  # the entries of one request share it: an ask has one entry per cited source
    user_email: str | None  # null for a change made with the admin command line
    matter_id: str | None
    action: str
    question: str | None
    document_id: int | None
    title: str | None
    pages: list[int] | None  # [first, last], 1-based; null when the whole document was opened
    target_email: str | None  # membership_change: who was added or removed
    change: str | None  # membership_change: "added" or "removed"
    conversation_id: int | None  # ask and chat_export (#116); the conversation may since have been deleted
    matter_name: str | None  # null if the matter has since been deleted (#130)
    user_name: str | None  # the user's display name now, if they have one


class AuditPage(BaseModel):
    entries: list[AuditEntry]
    next_before: int | None  # pass as ?before= for the next (older) page; null on the last page


class Citation(BaseModel):
    number: int  # the [n] used in the answer
    document_id: int
    title: str
    heading: str
    page_start: int
    page_end: int


class ClosestPage(BaseModel):
    """A page ranked closest to a question the documents don't answer (#119). Not a citation."""
    document_id: int
    title: str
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


class ConversationSummary(BaseModel):
    id: int
    title: str
    created_at: datetime
    last_active_at: datetime
    message_count: int


class Message(BaseModel):
    """One message of a conversation (#116). An answer is stored as the user saw it."""
    id: int
    role: str  # "user" or "assistant"
    text: str
    intent: str | None  # user messages: what the router decided the message was (#117); null before it
    searched_for: str | None  # user messages: a follow-up's standalone rewrite, as searched (#118)
    found: bool | None  # assistant only
    partial: bool
    failed: bool
    citations: list[Citation]
    warnings: list[SourceWarning]
    removed: list[RemovedSentence]
    flags: list[GroundingFlag]
    closest: list[ClosestPage]  # assistant only: shown with a not-found or partial answer (#119)
    created_at: datetime


class Conversation(BaseModel):
    id: int
    matter_id: str
    title: str
    created_at: datetime
    last_active_at: datetime
    messages: list[Message]


class AskResponse(BaseModel):
    conversation_id: int
    intent: str  # what the router decided the message was (#117): only question and follow_up are searched
    searched_for: str | None  # a follow-up written out as a standalone question, as searched (#118)
    answer: str
    found: bool  # False when the matter's documents don't answer the question
    cited: bool  # False when the answer cites no source, so it can't be checked
    citations: list[Citation]
    warnings: list[SourceWarning]
    removed_sentences: list[RemovedSentence]
    grounding_flags: list[GroundingFlag]
    closest: list[ClosestPage]  # not found: the top-ranked pages, shown as "closest", never as citations (#119)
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


@app.post("/login", status_code=204)
def login(body: LoginRequest, request: Request, response: Response, conn=Depends(get_db)):
    """Starts a session: sets the session cookie. Same answer, and the same time, for an unknown email."""
    # JSON only: a form on another site can post form data cross-site, but not JSON without CORS
    # permission, which this API never gives. That stops a site logging the browser into its own account.
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise ApiError(415, "invalid_request", "Send the login as JSON.")
    auth.check_dev_mode(request)
    old = request.cookies.get(auth.cookie_name())
    if old:
        auth.end_session(conn, old)  # a new login never keeps the old session's token
    token, _ = auth.log_in(conn, body.email, body.password, request.client.host if request.client else "")
    response.set_cookie(auth.cookie_name(), token, max_age=settings.session_hours * 3600, path="/",
                        httponly=True, samesite="lax", secure=not settings.dev_insecure_cookies)
    response.status_code = 204
    return response


@app.post("/logout", status_code=204)
def logout(request: Request, response: Response, conn=Depends(get_db), user=Depends(current_user)):
    auth.end_session(conn, request.cookies[auth.cookie_name()])
    response.delete_cookie(auth.cookie_name(), path="/", httponly=True, samesite="lax",
                           secure=not settings.dev_insecure_cookies)
    response.status_code = 204
    return response


@app.get("/me", response_model=Me)
def me(conn=Depends(get_db), user=Depends(current_user)) -> Me:
    name, title = conn.execute("SELECT name, title FROM users WHERE id = %s", (user.user_id,)).fetchone()
    p = matters.person(user.user_id, user.email, name, title, user.is_admin)
    return Me(**p, csrf_token=user.csrf_token)


@app.post("/ask", response_model=AskResponse)
def ask(req: AskRequest, conn=Depends(get_db), embedder=Depends(get_embedder),
        user=Depends(current_user)) -> AskResponse:
    auth.require_member(conn, user, req.matter_id)
    conversation_id = conversations.for_question(conn, user.user_id, req.matter_id, req.conversation_id,
                                                 req.question)
    decided, question, searched_for = route(conn, req, conversation_id)
    conversations.add_question(conn, conversation_id, req.question, decided.kind, searched_for)
    result = None
    try:
        if decided.searched:
            result = answer_question(conn, embedder, llm, settings.llm_model, question, req.matter_id)
        else:
            result = Answer(reply_text(conn, decided, req.matter_id, req.question), True, [], [])
    finally:  # recorded even when the model fails: the question was still asked (#82)
        conversations.add_answer(conn, conversation_id, stored_answer(result))
        audit.record(conn, "ask", user.email, req.matter_id, req.question,
                     [audit.Source(c.document_id, c.title, c.page_start, c.page_end)
                      for c in (result.citations if result else [])], conversation_id=conversation_id)
    return AskResponse(
        conversation_id=conversation_id,
        intent=decided.kind,
        searched_for=searched_for,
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
        closest=[ClosestPage(**vars(c)) for c in result.closest],
        model=settings.llm_model,
    )


SEARCHED_BEFORE = {None, "question", "follow_up"}  # None: asked before the router, when every message was searched


def route(conn, req, conversation_id):
    """What kind of message the question is (#117, decision 027), from its words and the conversation so far,
    and what to search for it: a follow-up written out as a standalone question (#118, decision 028), or the
    message as written. Returns (intent, question to search, searched_for: the rewrite, or None)."""
    earlier = conversations.history(conn, conversation_id)
    matter_name = conn.execute("SELECT name FROM matters WHERE id = %s", (req.matter_id,)).fetchone()[0]
    decided = intents.classify(req.question, [(q, a) for q, _, a, _ in earlier], llm, settings.llm_model,
                               matter_name)
    log.info("Message sorted as %s (%s%s): matter %r, conversation %d", decided.kind, decided.by,
             f", {decided.detail}" if decided.detail else "", req.matter_id, conversation_id)
    if decided.kind != "follow_up":
        return decided, req.question, None
    searched = [(searched_for or q, a) for q, i, a, searched_for in earlier if i in SEARCHED_BEFORE]
    question, rewritten = rewrite.standalone(llm, settings.llm_model, req.question, searched)
    return decided, question, question if rewritten else None


def reply_text(conn, decided, matter_id, question):
    """The reply to a message that isn't searched: from the database, or fixed text. Never from the model."""
    if decided.kind == "about_matter":
        return replies.about_matter(conn, matter_id, question)
    return replies.fixed_reply(decided)


def reply_events(text):
    """A reply that isn't searched, as stream events: its sentences, then done, without citations."""
    buffer = stream.SentenceBuffer()
    pieces = buffer.feed(text) + buffer.flush()
    for index, (sentence, starts_line) in enumerate(pieces):
        yield stream.Sentence(index, sentence, [], starts_line)
    yield stream.Done(found=True, citations=[], warnings=(), removed_citations=[])


def stored_answer(result):
    """A /ask result as it's stored in the conversation; None (the model failed) is stored as a failed answer."""
    if result is None:
        return conversations.Answer(text="", found=False, failed=True)
    return conversations.Answer(
        text=result.text, found=result.found,
        citations=[Citation(**vars(c)).model_dump() for c in result.citations],
        warnings=[SourceWarning(**vars(w)).model_dump() for w in result.warnings],
        removed=[RemovedSentence(number=r.number, document_id=r.document_id, title=r.title, page_start=r.page_start,
                                 page_end=r.page_end).model_dump() for r in result.removed_sentences],
        flags=[{"sentence": f.sentence, "value": f.value, "reason": f.reason} for f in result.grounding_flags],
        closest=[ClosestPage(**vars(c)).model_dump() for c in result.closest])


@app.get("/matters", response_model=list[Matter])
def list_matters(conn=Depends(get_db), user=Depends(current_user)) -> list[Matter]:
    """The matters the user is a member of, by name, with what the matter cards show."""
    return [Matter(**m) for m in matters.listing(conn, user.user_id)]


@app.post("/matters", status_code=201, response_model=Matter)
def create_matter(body: NewMatter, conn=Depends(get_db), user=Depends(current_user)) -> Matter:
    """A new matter, admins only; its creator is its first member (#130)."""
    matter_id = matters.create(conn, user, body.name, body.client, body.description, body.id)
    return Matter(**matters.listing(conn, user.user_id, matter_id)[0])


@app.get("/matters/{matter_id}", response_model=Matter)
def get_matter(matter_id: str, conn=Depends(get_db), user=Depends(current_user)) -> Matter:
    auth.require_member(conn, user, matter_id)
    return Matter(**matters.listing(conn, user.user_id, matter_id)[0])


@app.patch("/matters/{matter_id}", response_model=Matter)
def change_matter(matter_id: str, body: MatterChanges, conn=Depends(get_db), user=Depends(current_user)) -> Matter:
    """Changes a matter's name, client, description or status: admins who are members only (#130)."""
    auth.require_member(conn, user, matter_id)
    matters.update(conn, user, matter_id, body.model_dump(exclude_unset=True))
    return Matter(**matters.listing(conn, user.user_id, matter_id)[0])


@app.get("/matters/{matter_id}/members", response_model=list[Person])
def matter_members(matter_id: str, conn=Depends(get_db), user=Depends(current_user)) -> list[Person]:
    """Everyone with access to the matter: shown to every member ("People with access")."""
    auth.require_member(conn, user, matter_id)
    return [Person(**p) for p in matters.members(conn, matter_id)]


@app.post("/matters/{matter_id}/members", status_code=201, response_model=list[Person])
def add_matter_member(matter_id: str, body: NewMember, conn=Depends(get_db),
                      user=Depends(current_user)) -> list[Person]:
    """Adds a user to the matter: admins who are members only. Audit-logged. Returns the members."""
    auth.require_member(conn, user, matter_id)
    matters.add_member(conn, user, matter_id, body.user_id)
    return [Person(**p) for p in matters.members(conn, matter_id)]


@app.delete("/matters/{matter_id}/members/{user_id}", status_code=204)
def remove_matter_member(matter_id: str, user_id: int, conn=Depends(get_db), user=Depends(current_user)) -> Response:
    """Removes a user from the matter: admins who are members only. Audit-logged."""
    auth.require_member(conn, user, matter_id)
    matters.remove_member(conn, user, matter_id, user_id)
    return Response(status_code=204)


@app.get("/admin/users", response_model=list[AdminUser])
def admin_users(conn=Depends(get_db), user=Depends(current_user)) -> list[AdminUser]:
    """Every user, for admins only (#130). Anyone else gets 404."""
    return [AdminUser(**u) for u in matters.users(conn, user)]


@app.get("/matters/{matter_id}/documents", response_model=list[Document])
def matter_documents(matter_id: str, conn=Depends(get_db), user=Depends(current_user)) -> list[Document]:
    """The documents in one of the user's matters, by title."""
    auth.require_member(conn, user, matter_id)
    rows = conn.execute(
        """SELECT d.id, u.id, d.title, d.pages, coalesce(u.created_at, d.ingested_at), 'done',
                  coalesce(p.name, u.user_email), NULL::int, NULL
           FROM documents d LEFT JOIN uploads u ON u.document_id = d.id LEFT JOIN users p ON p.email = u.user_email
           WHERE d.matter_id = %(m)s
           UNION ALL
           SELECT NULL, u.id, u.filename, u.pages_total, u.created_at, u.state, coalesce(p.name, u.user_email),
                  u.pages_done, u.error
           FROM uploads u LEFT JOIN users p ON p.email = u.user_email
           WHERE u.matter_id = %(m)s AND u.state <> 'done'
           ORDER BY 3, 1, 2""", {"m": matter_id}).fetchall()
    return [Document(id=i, upload_id=u, title=t, pages=p, uploaded_at=at, status=s, added_by=by,
                     flags=DocumentFlags(**matters.document_flags(conn, i)) if i is not None else None,
                     pages_done=done if s != "done" else None, error=err)
            for i, u, t, p, at, s, by, done, err in rows]


@app.post("/matters/{matter_id}/documents", status_code=202, response_model=UploadAccepted)
async def upload_document(matter_id: str, request: Request, conn=Depends(get_db),
                          user=Depends(current_user)) -> UploadAccepted:
    """One PDF, as multipart/form-data in a field named "file". Checked, stored, then ingested in the
    background: poll GET /matters/{matter_id}/uploads/{upload_id}. The size limit is applied while the body
    streams in, so an oversized upload is cut off, not received in full first."""
    await run_in_threadpool(auth.require_member, conn, user, matter_id)  # before reading a byte of it
    limit = uploads.max_bytes() + uploads.MULTIPART_OVERHEAD
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > limit:
        raise uploads.too_large()

    async def body():
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > limit:
                raise uploads.too_large()
            yield chunk

    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise ApiError(400, "invalid_request", "Send the file as multipart/form-data, in a field named file.")
    try:
        form = await MultiPartParser(request.headers, body(), max_files=1, max_fields=0).parse()
    except MultiPartException as e:
        raise ApiError(400, "invalid_request", str(e)) from None
    file = form.get("file")
    if not isinstance(file, UploadFile):
        raise ApiError(400, "invalid_request", "file: send the PDF in a field named file.")
    try:
        file.file.seek(0)
        upload_id = await run_in_threadpool(uploads.store, conn, user.email, matter_id, file.filename, file.file)
    finally:
        await file.close()
    if worker:
        worker.wake()
    return UploadAccepted(upload_id=upload_id, state="queued")


@app.get("/matters/{matter_id}/uploads/{upload_id}", response_model=UploadStatus)
def upload_status(matter_id: str, upload_id: int, conn=Depends(get_db), user=Depends(current_user)) -> UploadStatus:
    """Where an upload has got to. The UI polls it every 2 seconds until the state is done or failed."""
    auth.require_member(conn, user, matter_id)
    return UploadStatus(**uploads.status(conn, matter_id, upload_id))


@app.post("/matters/{matter_id}/uploads/{upload_id}/retry", status_code=202, response_model=UploadAccepted)
def retry_upload(matter_id: str, upload_id: int, conn=Depends(get_db), user=Depends(current_user)) -> UploadAccepted:
    """Queues a failed upload again."""
    auth.require_member(conn, user, matter_id)
    uploads.retry(conn, matter_id, upload_id)
    if worker:
        worker.wake()
    return UploadAccepted(upload_id=upload_id, state="queued")


@app.get("/admin/audit", response_model=AuditPage)
def audit_log(user_email: str | None = Query(None, alias="user"), matter_id: str | None = None,
              action: str | None = None, since: datetime | None = None, until: datetime | None = None,
              before: int | None = None, limit: int = Query(50, ge=1, le=audit.MAX_PAGE),
              conn=Depends(get_db), user=Depends(current_user)) -> AuditPage:
    """The audit log, newest first, for admins only. Anyone else gets 404, as if it didn't exist."""
    if not user.is_admin:
        raise ApiError(404, "not_found", "Not Found")
    page, next_before = audit.entries(conn, user_email, matter_id, action, since, until, before, limit)
    return AuditPage(entries=[AuditEntry(**e) for e in page], next_before=next_before)


@app.get("/matters/{matter_id}/conversations", response_model=list[ConversationSummary])
def list_conversations(matter_id: str, conn=Depends(get_db), user=Depends(current_user)) -> list[ConversationSummary]:
    """The user's own conversations in a matter, the most recently active first (#116)."""
    auth.require_member(conn, user, matter_id)
    return [ConversationSummary(**c) for c in conversations.listing(conn, user.user_id, matter_id)]


@app.get("/matters/{matter_id}/conversations/{conversation_id}", response_model=Conversation)
def read_conversation(matter_id: str, conversation_id: int, conn=Depends(get_db),
                      user=Depends(current_user)) -> Conversation:
    """One of the user's conversations, with its messages. Anyone else's is 404."""
    auth.require_member(conn, user, matter_id)
    return Conversation(**conversations.read(conn, user.user_id, matter_id, conversation_id))


@app.delete("/matters/{matter_id}/conversations/{conversation_id}", status_code=204)
def delete_conversation(matter_id: str, conversation_id: int, conn=Depends(get_db),
                        user=Depends(current_user)) -> Response:
    """Deletes one of the user's conversations. The audit log keeps its questions (decision 025)."""
    auth.require_member(conn, user, matter_id)
    conversations.delete(conn, user.user_id, matter_id, conversation_id)
    return Response(status_code=204)


@app.get("/matters/{matter_id}/conversations/{conversation_id}/export", response_class=PlainTextResponse)
def export_conversation(matter_id: str, conversation_id: int, conn=Depends(get_db),
                        user=Depends(current_user)) -> PlainTextResponse:
    """The conversation as a Markdown file, for "Export chat". Each export is audit-logged (Manas, 23 Dec)."""
    auth.require_member(conn, user, matter_id)
    conversation = conversations.read(conn, user.user_id, matter_id, conversation_id)
    matter_name = conn.execute("SELECT name FROM matters WHERE id = %s", (matter_id,)).fetchone()[0]
    audit.record(conn, "chat_export", user.email, matter_id, conversation_id=conversation_id)
    return PlainTextResponse(
        conversations.to_markdown(conversation, matter_name), media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="conversation-{conversation_id}.md"',
                 "Cache-Control": "no-store"})


def sse(event, data):
    """One server-sent event: its name, then its data as one line of JSON."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"


def stream_event(event):
    """A retrieval.stream event as (SSE event name, data), in the shapes of docs/api.md."""
    match event:
        case stream.Sentence():
            return "sentence", {"index": event.index, "text": event.text, "starts_line": event.starts_line,
                                "citations": [Citation(**vars(c)).model_dump() for c in event.citations]}
        case stream.Flag():
            return "flag", {"sentence_index": event.sentence_index, "value": event.value, "reason": event.reason}
        case stream.RemovedSentence():  # the sentence itself is logged, never sent
            return "removed", RemovedSentence(number=event.number, document_id=event.document_id, title=event.title,
                                              page_start=event.page_start, page_end=event.page_end).model_dump()
        case stream.Partial():
            return "partial", {"sentences_sent": event.sentences_sent, "message": event.message}
        case stream.Done():
            return "done", {"found": event.found, "cited": event.cited,
                            "citations": [Citation(**vars(c)).model_dump() for c in event.citations],
                            "warnings": [SourceWarning(**vars(w)).model_dump() for w in event.warnings],
                            "closest": [ClosestPage(**vars(c)).model_dump() for c in event.closest],
                            "model": settings.llm_model}
    raise TypeError(f"not a stream event: {event!r}")


class SeenAnswer:
    """What a stream has sent so far, to store in the conversation: never more than reached the browser."""

    def __init__(self):
        self.sentences, self.flags, self.removed, self.cited = [], [], [], []
        self.done, self.partial = None, False

    def add(self, event, data):
        match event:
            case stream.Sentence():
                self.sentences.append(data)
            case stream.Flag():
                self.flags.append({"sentence": self.sentences[event.sentence_index]["text"]
                                   if event.sentence_index < len(self.sentences) else "",
                                   "value": event.value, "reason": event.reason})
            case stream.RemovedSentence():
                self.removed.append(data)
            case stream.Partial():
                self.partial = True
            case stream.Done():
                self.done, self.cited = data, event.citations

    def answer(self):
        text = ""
        for s in self.sentences:
            text += s["text"] if not text else ("\n" if s["starts_line"] else " ") + s["text"]
        if self.done is None:  # failed, or the browser left: what was sent, marked unfinished
            cited = {c["number"]: c for s in self.sentences for c in s["citations"]}
            return conversations.Answer(text=text, found=bool(self.sentences), failed=True,
                                        citations=list(cited.values()), removed=self.removed, flags=self.flags)
        if not self.done["found"]:
            text = text or NOT_FOUND_MESSAGE
        return conversations.Answer(text=text, found=self.done["found"], partial=self.partial,
                                    citations=self.done["citations"], warnings=self.done["warnings"],
                                    removed=self.removed, flags=self.flags, closest=self.done["closest"])


@app.post("/ask/stream")
def ask_stream(req: AskRequest, conn=Depends(get_db), embedder=Depends(get_embedder),
               user=Depends(current_user)) -> StreamingResponse:
    """/ask as server-sent events, one sentence at a time, each sent only after the copy check and the
    grounding check have run on it (decision 021). Errors before the first event (not logged in, not a
    member, search failing) are ordinary JSON errors."""
    auth.require_member(conn, user, req.matter_id)
    conversation_id = conversations.for_question(conn, user.user_id, req.matter_id, req.conversation_id,
                                                 req.question)
    decided, question, searched_for = route(conn, req, conversation_id)
    conversations.add_question(conn, conversation_id, req.question, decided.kind, searched_for)
    if decided.searched:  # now: the connection is the request's
        hits = search(conn, embedder, question, req.matter_id, k=TOP_K)
        answering = stream.stream_answer(llm, settings.llm_model, question, hits, req.matter_id)  # lazy
    else:
        text = reply_text(conn, decided, req.matter_id, req.question)
        answering = reply_events(text)

    def events():
        seen = SeenAnswer()
        try:
            yield sse("conversation", {"conversation_id": conversation_id})
            if searched_for:  # before any sentence: the user sees what was searched (#118)
                yield sse("searched", {"question": searched_for})
            for event in answering:
                name, data = stream_event(event)
                if name == "done":
                    data["intent"] = decided.kind
                seen.add(event, data)
                yield sse(name, data)
        except Exception:
            log.exception("The streamed answer failed: matter %r", req.matter_id)
            yield sse("error", {"error": {"code": "unavailable",
                                          "message": "The answer couldn't be finished. Try again."}})
        finally:  # also when the browser goes away mid-answer: the question was still asked (#82)
            with pool.connection() as after:
                conversations.add_answer(after, conversation_id, seen.answer())
                audit.record(after, "ask", user.email, req.matter_id, req.question,
                             [audit.Source(c.document_id, c.title, c.page_start, c.page_end) for c in seen.cited],
                             conversation_id=conversation_id)

    # no-cache and X-Accel-Buffering: proxies must pass each event on at once, not collect the response
    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


def web_dist() -> Path:
    path = Path(settings.web_dist)
    return path if path.is_absolute() else ROOT / path


@app.get("/app", include_in_schema=False)
def web_app_root() -> RedirectResponse:
    return RedirectResponse("/app/", status_code=308)


@app.get("/app/{path:path}", include_in_schema=False)
def web_app(path: str) -> FileResponse:
    """The React UI (#87, decision 024): a built file if one matches, else index.html for the UI's own routes.

    No login here: the files hold no data, and the UI asks GET /me before showing anything. Under /app/ so the
    UI's routes, such as /app/matters, never meet an API path.
    """
    dist = web_dist().resolve()
    if path:
        file = (dist / path).resolve()
        if file.is_relative_to(dist) and file.is_file():
            # Vite puts a hash of the content in every name under assets/, so those never change
            cache = "public, max-age=31536000, immutable" if file.parent == dist / "assets" else "no-cache"
            return FileResponse(file, headers={"Cache-Control": cache})
        if path.startswith("assets/"):  # a missing script or font is a 404, not the page
            raise ApiError(404, "not_found", "Not found")
    index = dist / "index.html"
    if not index.is_file():
        raise ApiError(503, "unavailable", "The web UI hasn't been built. Run npm ci && npm run build in web/.")
    return FileResponse(index, headers={"Cache-Control": "no-cache"})


@app.get("/matters/{matter_id}/documents/{document_id}/file")
def document_file(matter_id: str, document_id: int, conn=Depends(get_db),
                  user=Depends(current_user)) -> FileResponse:
    """The original PDF, shown in the browser; add #page=N to the URL to open it at a page.

    Only returned for the matter it belongs to, so a document can't be fetched by guessing its ID from
    another matter, and only to a member of the matter (#81).
    """
    auth.require_member(conn, user, matter_id)
    row = conn.execute("SELECT title, file_path FROM documents WHERE id = %s AND matter_id = %s",
                       (document_id, matter_id)).fetchone()
    if row is None or not Path(row[1]).is_file():
        raise HTTPException(status_code=404, detail="Document not found")
    title, file_path = row
    audit.record(conn, "open_document", user.email, matter_id, sources=[audit.Source(document_id, title)])
    return FileResponse(file_path, media_type="application/pdf", filename=f"{title}.pdf",
                        content_disposition_type="inline")

