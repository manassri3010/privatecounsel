# API reference

**Version 0.1.0** · 22 Dec 2026 · [changelog](#changelog)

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
- **Errors (agreed, #80):** every error response has this body:

  ```json
  {"error": {"code": "not_found", "message": "Document not found"}}
  ```

  `code` is stable, for the UI to branch on. `message` is for people and may change. Until #80, the built endpoints return FastAPI's default `{"detail": "..."}`.

  | Status | `code` | When |
  | ---: | --- | --- |
  | 400 | `invalid_request` | The body or a parameter is malformed |
  | 401 | `not_logged_in` | No session, or it has expired |
  | 403 | `csrf_failed` | A state-changing request without a valid `X-CSRF-Token` |
  | 404 | `not_found` | Not found, **or a matter the user can't see** (#81) |
  | 413 | `too_large` | Upload over the size limit (#85) |
  | 415 | `not_a_pdf` | Upload whose content isn't a PDF (#85) |
  | 429 | `rate_limited` | Too many login attempts (#80) |
  | 503 | `unavailable` | The database or the model can't be reached |

  The `code` values and the 403, 413, 415 and 429 rows are **proposed**.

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

**Not built yet:** a login (#80) and a membership check on `matter_id` (#81). Until #81, an unknown or forbidden matter returns an empty "not found" answer, not a 404.

### `GET /matters/{matter_id}/documents/{document_id}/file` (built)

Returns the original PDF, shown inline. Add `#page=N` to open it at a page. A document that isn't in that matter returns 404.

**Agreed:** from #81 on, a matter the user isn't a member of also returns 404, and opening a document is audit-logged (#82).

### `POST /login`, `POST /logout` (proposed, #80)

- **`POST /login`:** `{"email": "...", "password": "..."}`.
  - **204:** sets an `HttpOnly`, `SameSite=Strict` session cookie. It's also `Secure`, except in dev mode.
  - **401** `not_logged_in` when the email or password is wrong. The response doesn't say which.
  - **429** `rate_limited` when there are too many attempts.
- **`POST /logout`:** ends the session. Returns 204.

### `GET /me` (agreed, #80)

```json
{"email": "advocate@firm.example", "is_admin": false, "csrf_token": "..."}
```

- **The CSRF token:** the UI reads it here and sends it back in an `X-CSRF-Token` header on every `POST`, `PUT`, `PATCH` and `DELETE`.
- **When the session expires,** any endpoint returns **401**. The UI goes back to the login page and keeps the question the user had typed.

### `GET /matters` (agreed, #81)

The matters the logged-in user is a member of.

```json
[{"id": "sharma-v-gupta", "name": "Sharma v. Gupta", "document_count": 14}]
```

### `GET /matters/{matter_id}/documents` (proposed, #85 and #88)

The documents in a matter: `[{"id", "title", "pages", "uploaded_at", "status"}]`, where `status` is one of the upload states below.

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

## Audit log (agreed, #82)

Every entry has the same fields, whether it's read through an admin command or an endpoint (proposed in #82):

```json
{"time": "2026-12-22T10:31:04Z", "user_email": "advocate@firm.example", "matter_id": "sharma-v-gupta",
 "action": "ask", "question": "...", "document_id": null, "title": null, "pages": null}
```

`action` is one of the values below. A field that doesn't apply to the action is `null`.

| `action` | Fields set besides `time`, `user_email` |
| --- | --- |
| `ask` | `matter_id`, `question`, plus `document_id`, `title` and `pages` for each cited source |
| `open_document` | `matter_id`, `document_id`, `title`, `pages` |
| `upload` | `matter_id`, `document_id`, `title` |
| `login` | none |
| `login_failed` | none; `user_email` is the email that was tried |
| `membership_change` | `matter_id`, plus who was added or removed |

## Changelog

- **0.1.0** (22 Dec 2026, #104): first version. It documents the built endpoints, and the formats agreed for #80, #81, #82, #85 and #86.
