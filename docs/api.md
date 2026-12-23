# API reference

**Version 0.4.0** · 23 Dec 2026 · [changelog](#changelog)

What the API sends and accepts: the contract between the backend and the UI (#87–#91). Each part has one of three statuses:

- **Built:** in `main`, with tests.
- **Agreed:** the format was approved on 22 Dec 2026 but isn't built yet. The issue that builds it must match this page, or change this page in the same PR.
- **Proposed:** a detail the approval didn't cover, such as an exact path. It's fixed when the issue is built.

The agreed formats may change once the UI design is shared.

**Rules for changing this page:**
- A PR that changes a request, a response, an error or an event updates this page in the same PR, bumps the version and adds a changelog line.
- **Version numbers:** a new field or endpoint bumps the minor number (0.1 → 0.2). Removing or renaming anything bumps it too, and the changelog line starts with **Breaking**. The major number becomes 1 at the v1.0 release (#97).
- `tests/test_api_doc.py` fails if the app has a route that this page doesn't list.

## Conventions

- **JSON, UTF-8.** Field names are `snake_case`.
- **Pages are 1-based,** as printed in the PDF viewer. `page_start` and `page_end` are inclusive.
- **Errors (built, #80):** every error response has this body:

  ```json
  {"error": {"code": "not_found", "message": "Document not found"}}
  ```

  `code` is stable, for the UI to branch on. `message` is for people and may change: show it as it is.

  | Status | `code` | When |
  | ---: | --- | --- |
  | 400 | `invalid_request` | The body or a parameter is malformed. `message` names the field. |
  | 401 | `invalid_credentials` | `POST /login`: wrong email or password, or a disabled account (one answer for all three) |
  | 401 | `not_logged_in` | No session, or it has expired. The UI shows the login form and keeps what the user typed. |
  | 403 | `csrf_failed` | A POST, PUT, PATCH or DELETE without the session's `X-CSRF-Token` |
  | 403 | `dev_mode_local_only` | `POST /login` from another machine while `DEV_INSECURE_COOKIES` is on |
  | 404 | `not_found` | Not found, **or a matter the user can't see** (#81) |
  | 413 | `too_large` | Upload over the size limit (#85) |
  | 415 | `not_a_pdf` | Upload whose content isn't a PDF (#85) |
  | 415 | `invalid_request` | `POST /login` sent as anything but `application/json` |
  | 429 | `rate_limited` | Too many failed logins. The `Retry-After` header gives the seconds to wait. |
  | 503 | `unavailable` | The database or the model can't be reached |

  The 400, 401, 403, 404, 429 and 503 rows are **built**. The 413 and 415 upload rows are **proposed** (#85).
- **Login:** every endpoint except `GET /health`, `GET /` and `POST /login` needs a session cookie. A POST, PUT, PATCH or DELETE also needs the `X-CSRF-Token` header (see `GET /me`).

## Shared objects

### Citation (built)

One source the answer cites. `number` is the `[n]` in the answer text.

```json
{"number": 1, "document_id": 12, "title": "Indian Contract Act, 1872", "heading": "Section 74",
 "page_start": 31, "page_end": 32}
```

To open the cited page, use `GET /matters/{matter_id}/documents/{document_id}/file#page={page_start}`.

### Source warning (built)

A source the model read that contains text addressed to an AI system, which may be a prompt injection. `phrases` are the matched phrases.

```json
{"number": 2, "document_id": 15, "title": "...", "page_start": 4, "page_end": 4,
 "phrases": ["ignore previous instructions"]}
```

### Removed sentence (built)

A sentence taken out of the answer because it copied text addressed to AI systems in this source. **The sentence itself is never sent.** Showing it would deliver what the planted text asked for. It's written to the server log instead.

```json
{"number": 2, "document_id": 15, "title": "...", "page_start": 4, "page_end": 4}
```

### Grounding flag (built)

A sentence states a value (an amount, date, period or section) that its cited source doesn't support (decision 011). The sentence stays in the answer, and the UI marks it.

```json
{"sentence": "The limitation period is 90 days [1].", "value": "90 days",
 "reason": "source [1] says 30 days"}
```

## Endpoints

### `GET /health` (built)

No login needed. The compose healthcheck uses it.

- **200:** `{"status": "ok", "database": "ok", "model": "Qwen/Qwen3-8B-AWQ"}`
- **503:** `{"status": "error", "database": "unreachable", "model": "..."}`

### `GET /` (built)

The current single-page UI, `api/app/static/index.html`. The UI issues (#87–#91) replace it.

### `POST /ask` (built)

Answers a question from one matter's documents, all at once. The streaming version is `POST /ask/stream`.

Request:

```json
{"question": "What is the penalty for breach under section 74?", "matter_id": "public-corpus"}
```

Response:

```json
{
  "answer": "Under section 74, ... [1].",
  "found": true,
  "cited": true,
  "citations": [Citation],
  "warnings": [SourceWarning],
  "removed_sentences": [RemovedSentence],
  "grounding_flags": [GroundingFlag],
  "model": "Qwen/Qwen3-8B-AWQ"
}
```

- `found` is false when the matter's documents don't answer the question.
- `cited` is false when the answer cites no source, so it can't be checked.

Needs a login and the `X-CSRF-Token` header (#80). A `matter_id` the user isn't a member of returns **404 `not_found`** (#81), before any search or model call.

### `GET /matters/{matter_id}/documents/{document_id}/file` (built)

Returns the original PDF, shown inline. Add `#page=N` to open it at a page. A document that isn't in that matter returns 404. Needs a login: the cookie goes with a link opened in a new tab.

A matter the user isn't a member of also returns 404 (#81). Opening a document is audit-logged (#82).

### `POST /login` (built, #80)

Request, as `application/json` only: `{"email": "advocate@firm.example", "password": "..."}`. The email isn't case-sensitive.

- **204:** sets the session cookie. It's named `__Host-pc_session` and is `HttpOnly; Secure; SameSite=Lax; Path=/`, with `Max-Age` set to the absolute session length.
  - **In dev mode** (`DEV_INSECURE_COOKIES=1`), it's `pc_session`, without `Secure`.
  - **A new login always gets a new session.** The browser's old session, if any, is ended.
- **401 `invalid_credentials`:** the same answer, taking the same time, for a wrong password, an unknown email or a disabled account.
- **429 `rate_limited`,** with `Retry-After`: after 5 failed logins for an email within an hour, or 20 from one address, each further try waits 1 minute, then 2, 4 and so on, up to 30. While waiting, even the right password gets 429.
- **415:** not JSON. **403 `dev_mode_local_only`:** dev mode, and the request comes from another machine.

**Session expiry:** a session ends after 4 hours without a request, or 12 hours after login, whichever comes first (`SESSION_IDLE_MINUTES`, `SESSION_HOURS`). It also ends at once when an admin disables the user or resets their password. After that, every endpoint answers 401 `not_logged_in`.

### `POST /logout` (built, #80)

Needs `X-CSRF-Token`. It ends the session on the server and clears the cookie. Returns 204.

### `GET /me` (built, #80)

```json
{"email": "advocate@firm.example", "is_admin": false, "csrf_token": "..."}
```

- **The CSRF token:** the UI reads it here and sends it back in an `X-CSRF-Token` header on every `POST`, `PUT`, `PATCH` and `DELETE`. It stays the same for the whole session.
- **When the session expires,** any endpoint returns **401** `not_logged_in`. The UI goes back to the login page and keeps the question the user had typed.

### `GET /matters` (built, #81)

The matters the logged-in user is a member of, sorted by name. Admins see only the matters they're members of too.

```json
[{"id": "sharma-v-gupta", "name": "Sharma v. Gupta", "document_count": 14}]
```

### `GET /matters/{matter_id}/documents` (built, #81)

The documents in a matter, sorted by title. A matter the user isn't a member of returns 404.

```json
[{"id": 12, "title": "Lease deed", "pages": 14, "uploaded_at": "2026-12-23T10:15:00Z", "status": "done"}]
```

`status` is one of the upload states below. Until uploads are built (#85), every document is `done`, and `uploaded_at` is when it was ingested.

### `POST /matters/{matter_id}/documents` (agreed states; path proposed, #85)

Uploads one PDF, as `multipart/form-data` with the file in a field named `file`.

- **The checks:**
  - There is a size limit.
  - The file must be a PDF by its content, not just by its name or `Content-Type`.
  - It's stored outside anything the web server serves.
- **202:** `{"upload_id": 31, "state": "queued"}`
- **413** `too_large`, **415** `not_a_pdf`

### `GET /matters/{matter_id}/uploads/{upload_id}` (agreed, #85)

The UI polls this **every 2 seconds** until `state` is `done` or `failed`.

```json
{"upload_id": 31, "document_id": null, "state": "ocr", "pages_done": 3, "pages_total": 12,
 "error": null, "flagged_pages": []}
```

- **`state`** moves through `queued` → `parsing` → `ocr` → `embedding`, and ends at either `done` or `failed`. A document whose pages all have text skips `ocr`.
- **`error`** is a message for people, set only when the state is `failed`.
- **`flagged_pages`** lists the pages that OCR read with low confidence, for someone to check.
- **`document_id`** is set once the state is `done`.

### `POST /ask/stream` (agreed events; path proposed, #86)

It takes the same request as `POST /ask`. The answer arrives as server-sent events (`text/event-stream`). Each event's `data` is JSON.

**The guarantee:** the server sends each sentence only after the copied-text check (decision 009) and the grounding check (decision 011) have both run on it.
- **A sentence that the copy check removes is never sent,** not even in part. The browser gets a `removed` event in its place.
- **A test proves it:** it plants text addressed to AI systems in a source and makes the model copy it, then asserts that the planted words appear in no event of the stream.

Events, in the order they can arrive:

| Event | `data` | When |
| --- | --- | --- |
| `sentence` | `{"index": 0, "text": "Under section 74, ... [1].", "citations": [Citation]}` | One per sentence that passed the copy check. `index` counts sent sentences from 0. `citations` are the sources that this sentence cites. |
| `flag` | `{"sentence_index": 0, "value": "90 days", "reason": "source [1] says 30 days"}` | Straight after the `sentence` it flags. The sentence stays; the UI marks it. |
| `removed` | RemovedSentence | In place of a sentence that the copy check removed. No text. |
| `done` | `{"found": true, "cited": true, "citations": [Citation], "warnings": [SourceWarning], "model": "..."}` | Last, once. `citations` is the full list for the answer. |
| `error` | `{"error": {"code": "unavailable", "message": "..."}}` | Last, instead of `done`, if the answer can't be finished. Sentences sent before it stand. |

- **A "not found" answer:** a single `sentence` event with the not-found text, then `done` with `found: false`.
- **Agreed vs proposed:** the event names and their fields were agreed. The `index` field, the order rules and `model` in `done` are **proposed**.

## Audit log (built, #82)

Insert-only: entries can't be changed, and are deleted only by the admin command `purge-audit` (decision 019). Every entry has these fields:

```json
{"id": 4182, "time": "2026-12-22T10:31:04Z", "request_id": "6f1c…", "user_email": "advocate@firm.example",
 "matter_id": "sharma-v-gupta", "action": "ask", "question": "...", "document_id": 12, "title": "Lease deed",
 "pages": [31, 32], "target_email": null, "change": null}
```

`action` is one of the values below. A field that doesn't apply to the action is `null`.

| `action` | Fields set besides `id`, `time`, `request_id`, `user_email` |
| --- | --- |
| `ask` | `matter_id`, `question`, plus `document_id`, `title` and `pages` of a cited source |
| `open_document` | `matter_id`, `document_id`, `title` (`pages` is null: the whole PDF is sent, and the `#page` in the link never reaches the server) |
| `upload` | `matter_id`, `document_id`, `title` (#85) |
| `login` | none |
| `login_failed` | none; `user_email` is the email that was tried |
| `membership_change` | `matter_id`, `target_email` (who was added or removed), `change` (`added` or `removed`). `user_email` is null: changes are made with the admin command line. |

- **One entry per cited source.** An `ask` citing three sources is three entries with the same `request_id` and `question`. An `ask` citing nothing (or whose model call failed) is one entry with no document. The UI groups by `request_id`.
- **`pages`** is `[first, last]`, 1-based and inclusive.
- **Not recorded:** a request to a matter the user isn't a member of (it's refused before anything happens), and a login refused by the rate limit (the failures that caused it are recorded).

### `GET /admin/audit` (built, #82)

Admins only. **Anyone else gets 404 `not_found`,** as if the endpoint didn't exist.

Query parameters, all optional:

| Parameter | Meaning |
| --- | --- |
| `user` | entries by this email (not case-sensitive) |
| `matter_id` | entries in this matter |
| `action` | one of the actions above |
| `since`, `until` | ISO 8601 times: `since` ≤ time < `until`. A time without a zone is read as UTC. |
| `limit` | entries per page, 1–200, default 50 |
| `before` | the `next_before` of the previous page |

```json
{"entries": [AuditEntry], "next_before": 4133}
```

Newest first. `next_before` is null on the last page. Pages are cut by `id` (keyset pagination), so entries arriving while an admin reads don't shift the next page.

## Changelog

- **0.4.0** (23 Dec 2026, #82): the audit log.
  - **New endpoint:** `GET /admin/audit`.
  - **Added to the entry agreed in 0.1.0:** `id` and `request_id` (for paging and for grouping an ask's sources), and `target_email` and `change` for membership changes. `pages` is `[first, last]`.
- **0.3.0** (23 Dec 2026, #81): per-matter access.
  - **New endpoints:** `GET /matters` and `GET /matters/{matter_id}/documents`.
  - **Breaking:** `POST /ask` and the document file answer 404 `not_found` for a matter the user isn't a member of. `POST /ask` used to answer "not found" in the body, with status 200.
- **0.2.0** (22 Dec 2026, #80): login.
  - **New endpoints:** `POST /login`, `POST /logout` and `GET /me`.
  - **Breaking: login now required.** `POST /ask` and the document file need a session, and `POST /ask` also needs `X-CSRF-Token`.
  - **Breaking: errors.** Every error is now `{"error": {"code", "message"}}`, where it was FastAPI's `{"detail"}`. Validation errors are 400 `invalid_request`, where they were 422.
  - **Changed from the 0.1.0 proposal:**
    - `SameSite=Lax`, not `Strict`, so a link from an email opens logged in;
    - a wrong login is `invalid_credentials`, not `not_logged_in`;
    - the login cookie is named `__Host-pc_session`.
- **0.1.0** (22 Dec 2026, #104): first version. It documents the built endpoints, and the formats agreed for #80, #81, #82, #85 and #86.
