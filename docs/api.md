# API reference

**Version 0.13.0** · 23 Dec 2026 · [changelog](#changelog)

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
  | 409 | `duplicate` | Upload of a file already in the matter (#85) |
  | 409 | `not_failed` | Retry of an upload that hasn't failed (#85) |
  | 413 | `too_large` | Upload over the size limit (#85) |
  | 415 | `not_a_pdf` | Upload whose content isn't a usable PDF (#85) |
  | 415 | `invalid_request` | `POST /login` sent as anything but `application/json` |
  | 429 | `rate_limited` | Too many failed logins. The `Retry-After` header gives the seconds to wait. |
  | 503 | `unavailable` | The database or the model can't be reached |

  Every row is **built**.
- **Login:** every endpoint except `GET /health`, `GET /`, the UI's files under `/app/` and `POST /login` needs a session cookie. A POST, PUT, PATCH or DELETE also needs the `X-CSRF-Token` header (see `GET /me`).

## Shared objects

### Citation (built)

One source the answer cites. `number` is the `[n]` in the answer text.

```json
{"number": 1, "document_id": 12, "title": "Indian Contract Act, 1872", "heading": "Section 74",
 "page_start": 31, "page_end": 32}
```

To open the cited page, use `GET /matters/{matter_id}/documents/{document_id}/file#page={page_start}`.

### Closest page (built, #119)

A page that search ranked closest to a question the documents don't answer. It is **not a citation**: nothing on it was found to answer the question. Show it apart from the sources, under a label such as "Closest pages (they don't answer it)", and link it the same way as a citation.

```json
{"document_id": 12, "title": "Indian Contract Act, 1872", "page_start": 31, "page_end": 32}
```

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

The current single-page UI, `api/app/static/index.html`. The UI issues (#87–#91) replace it. Once the new UI has the chat (#89), `/` redirects to `/app/`.

### `GET /app`, `GET /app/{path:path}` (built, #87)

The React UI, built from `web/` (decision 024).
- **A built file** is served as it is. Files under `/app/assets/` have a hash of their content in the name, so they're cached for a year (`immutable`). Everything else is `no-cache`.
- **Any other path** gets `index.html`, so the UI's own routes (`/app/matters/...`) work on reload. A missing file under `/app/assets/` is 404.
- **No login:** the files hold no data. The UI calls `GET /me` first and shows the sign-in form on 401.
- **503 `unavailable`:** the UI hasn't been built (`npm ci && npm run build` in `web/`). The Docker image always has it.
- `GET /app` redirects to `/app/` (308).

### `POST /ask` (built)

Answers a question from one matter's documents, all at once. The streaming version is `POST /ask/stream`.

Request:

```json
{"question": "What is the penalty for breach under section 74?", "matter_id": "public-corpus",
 "conversation_id": 7}
```

- **`conversation_id`** (#116) is optional. Without it, a new conversation is started, titled by the question. With it, the question and its answer are added to that conversation. It must be one of the user's own conversations in this matter, or the answer is 404 `not_found`.
- **Every question is stored in a conversation,** with its answer as the user saw it. See [Conversations](#conversations-built-116).
- **Follow-ups** ("And a pledge?", #118, decision 028) are written out as a standalone question from the conversation's last few turns ("What is a pledge under the Contract Act?"). That question is what's searched and answered, and it's returned as `searched_for` so the UI can show "Searching for: ...". The answer still cites only this turn's sources. If the rewrite fails, the follow-up is searched as written and `searched_for` is null.
- **Not every message is searched** (#117, decision 027). The server first decides what kind of message it is: see [Intents](#intents-built-117).

Response:

```json
{
  "conversation_id": 7,
  "intent": "question",
  "searched_for": null,
  "answer": "Under section 74, ... [1].",
  "found": true,
  "cited": true,
  "citations": [Citation],
  "warnings": [SourceWarning],
  "removed_sentences": [RemovedSentence],
  "grounding_flags": [GroundingFlag],
  "closest": [ClosestPage],
  "model": "Qwen/Qwen3-8B-AWQ"
}
```

- `found` is false when the matter's documents don't answer the question. Then `answer` says what was searched and how to ask again, and `closest` lists up to three of the top-ranked pages (#119). Both are fixed text and search results: the model writes none of it, and nothing in it is a citation. `closest` is empty for every other answer, and for a not-found answer with no passage at all.
- `cited` is false when the answer cites no source, so it can't be checked. Only show the "can't be checked" warning when `intent` is `question` or `follow_up`: the other replies never cite.
- `intent`: see [Intents](#intents-built-117).
- `searched_for`: for a follow-up, the standalone question that was searched and answered. Show it above the answer ("Searching for: ..."), so a wrong rewrite can be seen. Null for every other message, and for a follow-up whose rewrite failed.

Needs a login and the `X-CSRF-Token` header (#80). A `matter_id` the user isn't a member of returns **404 `not_found`** (#81), before any search or model call.

### Intents (built, #117)

Before anything is searched, each message is sorted into one of five intents (decision 027). Rules decide first; a small model call, constrained to JSON, decides only when the rules can't (a message after earlier turns that may lean on them). A message neither can place is a `question`.

| `intent` | Example | The reply |
| --- | --- | --- |
| `question` | "Can a minor enter into a contract?" | Searched and answered from the documents, as before. |
| `follow_up` | "And a pledge?" | Searched and answered. Only possible after an earlier turn in the conversation. |
| `about_matter` | "Which judgments do you have here?" | From the database: the matter's document titles and page counts. Not searched, no model, no citations. |
| `greeting` | "Thanks!", "What can you do?" | Fixed text that says what the assistant can do. No model, no citations. |
| `out_of_scope` | "Draft a notice", "Will we win?", another matter | Fixed text that says what the assistant can't do and what it can. No model, no citations. |

For the last three, `found` is true, `cited` is false, and `citations`, `warnings`, `removed_sentences` and `grounding_flags` are empty. Each is still stored in the conversation and audit-logged as an `ask`.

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
{"user_id": 4, "email": "advocate@firm.example", "name": "A. Iyer", "initials": "AI", "title": "associate",
 "is_admin": false, "csrf_token": "..."}
```

- **`name`** (#130) is the display name the admin set, or the email when there's none. **`initials`** are two letters for the avatar. **`title`** is a label such as "associate", or null. It grants no permissions: `is_admin` does.

- **The CSRF token:** the UI reads it here and sends it back in an `X-CSRF-Token` header on every `POST`, `PUT`, `PATCH` and `DELETE`. It stays the same for the whole session.
- **When the session expires,** any endpoint returns **401** `not_logged_in`. The UI goes back to the login page and keeps the question the user had typed.

### Person (built, #130)

A user as the UI shows them.

```json
{"user_id": 4, "email": "advocate@firm.example", "name": "A. Iyer", "initials": "AI", "title": "associate",
 "is_admin": false}
```

### `GET /matters` (built, #81, #130)

The matters the logged-in user is a member of, sorted by name. Admins see only the matters they're members of too.

```json
[{"id": "sharma-v-gupta", "name": "Sharma v. Gupta", "client": "Sharma Traders",
  "description": "Early exit from a shop licence, Thane.", "status": "active", "document_count": 14,
  "last_activity_at": "2026-12-23T10:31:04Z", "members": [Person]}]
```

- **`status`** is `active`, `on_hold` or `closed`. **`client`** and **`description`** may be null.
- **`last_activity_at`:** the latest question, upload, document opened or membership change in the matter, from the audit log. It's when the matter was created if the audit log has nothing left for it.
- **`members`:** everyone with access, by name. Disabled users are left out.

### `GET /matters/{matter_id}` (built, #130)

One matter, in the same shape. 404 for a non-member.

### `POST /matters` (built, #130)

Admins only; anyone else gets 404. Needs `X-CSRF-Token`.

```json
{"name": "Rao Constructions: arbitration", "client": "Rao Constructions", "description": "Delay claims.", "id": null}
```

- **201,** with the new Matter.
- **The admin who creates it is its first member.** That's audit-logged as a `membership_change`.
- **`id`** is made from the name when it's left out (`rao-constructions-arbitration`, then `-2` and so on if taken). A given `id` must be lower-case letters, digits and hyphens. **409 `duplicate`** if it's taken. **400** for a blank name or a bad ID.

### `PATCH /matters/{matter_id}` (built, #130)

Admins who are members of the matter; anyone else gets 404. Needs `X-CSRF-Token`. Send any of `name`, `client`, `description` and `status`. An empty `client` or `description` clears it. Returns the Matter.

### `GET /matters/{matter_id}/members`, `POST /matters/{matter_id}/members`, `DELETE /matters/{matter_id}/members/{user_id}` (built, #130)

- **`GET`:** every member sees who has access: `[Person]`.
- **`POST`** with `{"user_id": 7}`, and **`DELETE`:** admins who are members of the matter only; anyone else gets 404. Both need `X-CSRF-Token`.
  - `POST` returns 201 with the members. Adding someone already in the matter changes nothing.
  - `DELETE` returns 204.
  - An unknown or disabled user, or removing someone who isn't a member, is 404.
- **Each change is audit-logged** as a `membership_change`, with the admin as `user_email`.
- **An admin can remove themselves.** The matter then disappears from their list, like anyone else's.

### `GET /admin/users` (built, #130)

Admins only; anyone else gets 404. Every user, by name, for the audit log's Person filter and for "+ Add person": `[Person]`, each with `"disabled": false`.

### `GET /matters/{matter_id}/documents` (built, #81 and #85)

The documents in a matter, and its uploads that aren't done yet, sorted by title. A matter the user isn't a member of returns 404.

```json
[{"id": 12, "upload_id": 31, "title": "Lease deed", "pages": 14, "uploaded_at": "2026-12-23T10:15:00Z", "status": "done",
  "added_by": "A. Iyer", "flags": {"ocr_pages": [1, 2], "ai_text_pages": [7]}, "pages_done": null, "error": null},
 {"id": null, "upload_id": 32, "title": "Sale deed", "pages": 12, "uploaded_at": "2026-12-23T10:16:02Z", "status": "ocr",
  "added_by": "A. Iyer", "flags": null, "pages_done": 3, "error": null}]
```

- **`added_by`** (#130): the uploader's name, or their email without one. It's null for a document added with the ingest command.
- **`flags`** (#130), once the document is done:
  - **`ocr_pages`:** pages read by OCR, so check names and numbers against the original;
  - **`ai_text_pages`:** pages with text addressed to AI systems, which is kept out of answers.

  They're worked out from the stored chunks the first time the list is asked for, then kept with the document. They're null while an upload runs or has failed.
- **`pages_done`** while an upload runs, and **`error`**, the reason a failed upload gives. Both are null otherwise.

- **`status`** is one of the upload states below. Only a `done` document can be searched or opened.
- **`id`** is null until the upload is done. **`upload_id`** is null for a document added with the ingest command, and **`uploaded_at`** is then when it was ingested.
- **`pages`** is null until the upload has been opened.
- **A failed upload stays listed,** so it can be retried.

### `POST /matters/{matter_id}/documents` (built, #85)

Uploads one PDF, as `multipart/form-data` with the file in a field named `file`. Members only. Needs `X-CSRF-Token`.

- **The checks, in order:**
  - **Size:** at most `UPLOAD_MAX_MB` (50 by default). It's counted while the body streams in, so an oversized upload is cut off, not received in full first.
  - **A PDF by its content:** `%PDF-` in the first 1024 bytes, then PyMuPDF must open it, find pages and need no password. The filename and `Content-Type` are ignored.
  - **Not already in the matter:** the same file (by SHA-256) can't be added twice.
- **Stored** as `<UPLOAD_DIR>/<matter>/<sha256>.pdf`, outside anything the web server serves. The user's filename becomes the title only.
- **202:** `{"upload_id": 31, "state": "queued"}`. Then poll the upload's status.

| Status | `code` | When |
| ---: | --- | --- |
| 400 | `invalid_request` | Not `multipart/form-data`, or no field named `file` |
| 404 | `not_found` | Not a member of the matter |
| 409 | `duplicate` | The same file is in the matter already, or is being uploaded. `message` names the document. |
| 413 | `too_large` | Over the size limit |
| 415 | `not_a_pdf` | Not a PDF, empty, damaged, without pages, or password-protected. `message` says which. |

### `GET /matters/{matter_id}/uploads/{upload_id}` (built, #85)

The UI polls this **every 2 seconds** until `state` is `done` or `failed`.

```json
{"upload_id": 31, "document_id": null, "title": "Lease deed", "state": "ocr", "pages_done": 3, "pages_total": 12,
 "error": null, "flagged_pages": []}
```

- **`state`** moves through `queued` → `parsing` → `ocr` → `embedding`, and ends at either `done` or `failed`.
  - A document whose pages all have text skips `ocr`.
  - Once a page has needed OCR, the state stays `ocr` until embedding, even for later text pages.
  - **If the API restarts mid-way,** the upload goes back to `queued`, with `pages_done` at 0, and is finished after the restart. After 3 such interruptions it's `failed` instead, with an `error` saying so. A retry starts the count again.
- **`pages_done`** of **`pages_total`** pages have been read. `pages_total` is null until the file is opened.
- **`error`** is a message for people, set only when the state is `failed`. The details go to the server log.
- **`flagged_pages`** lists pages for someone to check, once the state is `done`:

  ```json
  [{"page": 2, "reason": "ocr", "phrases": []},
   {"page": 5, "reason": "ai_instructions", "phrases": ["ignore all previous instructions"]}]
  ```

  - **`ocr`:** the page was read by OCR, so its text may have errors.
  - **`ai_instructions`:** the page has text addressed to AI systems (possible prompt injection). The page given is the first page of the passage that holds it.
- **`document_id`** is set once the state is `done`.
- An upload in another matter returns 404.

### `POST /matters/{matter_id}/uploads/{upload_id}/retry` (built, #85)

Queues a failed upload again. Needs `X-CSRF-Token`. Returns **202** `{"upload_id": 31, "state": "queued"}`. Answers **409 `not_failed`** if the upload hasn't failed, and **409 `duplicate`** if the same file has been uploaded again since.

### `POST /ask/stream` (built, #86)

It takes the same request as `POST /ask`, with the same login, CSRF and membership rules. The answer arrives as server-sent events (`text/event-stream`). Each event's `data` is one line of JSON. Errors found before the stream starts (401, 403, 404, 503) are ordinary JSON errors.

**The guarantee:** the server sends each sentence only after the copied-text check (decision 009) and the grounding check (decision 011) have both run on it (decision 021).
- **A sentence that the copy check removes is never sent,** not even in part. The browser gets a `removed` event in its place.
- **A test proves it** (`tests/test_stream.py`): it plants text addressed to AI systems in a source and makes the model copy it, then asserts that the planted words appear in no event of the stream.

Events, in the order they can arrive:

| Event | `data` | When |
| --- | --- | --- |
| `conversation` | `{"conversation_id": 7}` | First, once (#116). The conversation the question and answer are stored in: the one named in the request, or a new one. |
| `searched` | `{"question": "What is a pledge under the Contract Act?"}` | Second, before any sentence, only for a follow-up that was rewritten (#118). Show it as "Searching for: ...". |
| `sentence` | `{"index": 0, "text": "Under section 74, ... [1].", "starts_line": true, "citations": [Citation]}` | One per sentence that passed the copy check. `index` counts sent sentences from 0. `citations` are the sources that this sentence cites. `starts_line` is true when the model began it on a new line (a list item or a new paragraph), so the UI can keep the layout. |
| `flag` | `{"sentence_index": 0, "value": "90 days", "reason": "90 days isn't in the cited source"}` | Straight after the `sentence` it flags. The sentence stays; the UI marks it. |
| `removed` | RemovedSentence | In place of a sentence that the copy check removed. No text. |
| `partial` | `{"sentences_sent": 2, "message": "The documents in this matter only partly answer this question."}` | Just before `done`, when the model stopped with "not found" after some sentences. The sentences sent stand; the UI says the documents only partly answer the question. Never sent with a full answer or a full "not found". |
| `done` | `{"found": true, "cited": true, "citations": [Citation], "warnings": [SourceWarning], "closest": [ClosestPage], "model": "...", "intent": "question"}` | Last, once. `citations` is the full list for the answer. `closest` is filled for a not-found or a partial answer (#119). `intent` is the message's [intent](#intents-built-117). |
| `error` | `{"error": {"code": "unavailable", "message": "..."}}` | Last, instead of `done`, if the answer can't be finished. Sentences sent before it stand. |

- **When a sentence is sent:** once the model has started the next one (so a `[1]` written after the full stop stays with its sentence), at a line break, or at the end of the reply. The first sentence therefore arrives a sentence's worth of tokens after the model starts writing.
- **A "not found" answer (#119):** `sentence` events, none with citations: the not-found sentence ("The documents in this matter don't answer this question."), then what was searched, then a line saying the closest pages are listed below if there are any, then one or two tips on asking again. Then `done` with `found: false` and the closest pages in `closest`. The first sentence starts a line; the rest follow it.
- **A withheld answer** (every sentence removed by the copy check): a single `sentence` saying the answer was withheld, then `done` with `found: false` and no closest pages.
- **A partial answer:** `closest` in `done` lists the top-ranked pages it didn't cite, as places to look for the rest.
- **If the model writes `NOT_FOUND` after some sentences,** the answer stops there and the model is stopped. The sentences already sent stand, a `partial` event follows, and `found` is true in `done`. `POST /ask`, which sees the whole reply, answers "not found" in that case. This is the one difference between the two.
- **A reply that isn't searched** (`about_matter`, `greeting`, `out_of_scope`) arrives the same way: its `sentence` events, without citations, then `done`. A list's items each start a line.
- **The audit log** records the question and the sources the sent sentences cite, also when the answer fails or the browser goes away mid-answer.
- **The conversation stores what was sent:** the sentences, flags and `removed` events, never a removed sentence's text. An answer that failed or that the browser left mid-way is stored as far as it got, with `failed: true`.

## Conversations (built, #116)

Each user's conversations in a matter (decision 025). Only the owner sees a conversation, and only while they're a member of its matter. Anyone else gets 404 `not_found`, as for matters.
- **Kept for `CONVERSATION_RETENTION_DAYS`** after the last message, 90 by default, then deleted by the daily housekeeping. `0` keeps them.
- **Deleting a conversation doesn't delete its audit entries:** the audit log keeps each question for `AUDIT_RETENTION_DAYS` (decision 022).
- **Conversations are in every backup.**

### `GET /matters/{matter_id}/conversations` (built, #116)

The user's own conversations in the matter, the most recently active first.

```json
[{"id": 7, "title": "What is the penalty for breach under section 74?", "created_at": "2026-12-23T10:02:11Z",
  "last_active_at": "2026-12-23T10:09:40Z", "message_count": 4}]
```

`title` is the first question, on one line, cut at a word to 80 characters at most.

### `GET /matters/{matter_id}/conversations/{conversation_id}` (built, #116)

One conversation with its messages, oldest first.

```json
{"id": 7, "matter_id": "public-corpus", "title": "...", "created_at": "...", "last_active_at": "...",
 "messages": [
   {"id": 31, "role": "user", "text": "What is the penalty ...?", "intent": "question", "searched_for": null, "found": null, "partial": false, "failed": false,
    "citations": [], "warnings": [], "removed": [], "flags": [], "closest": [], "created_at": "..."},
   {"id": 32, "role": "assistant", "text": "Under section 74, ... [1].", "intent": null, "searched_for": null, "found": true, "partial": false,
    "failed": false, "citations": [Citation], "warnings": [SourceWarning], "removed": [RemovedSentence],
    "flags": [GroundingFlag], "closest": [ClosestPage], "created_at": "..."}]}
```

- **`text`** of an answer is what the user saw. Sentences are joined by a space, or by a line break where `starts_line` was true.
- **`searched_for`** of a follow-up is its standalone rewrite, as searched (#118). Null otherwise.
- **`intent`** of a question is what the router decided it was (#117). It's null on answers, and on questions asked before the router.
- **`partial`:** the model stopped with "not found" after some sentences (the `partial` event).
- **`failed`:** the answer couldn't be finished. `text` holds what was sent before that, which may be empty.
- **`flags`** are GroundingFlags, with the flagged sentence's text.

### `DELETE /matters/{matter_id}/conversations/{conversation_id}` (built, #116)

Needs `X-CSRF-Token`. Deletes the conversation and its messages, and returns 204. It's 404 if the conversation isn't the user's in this matter.

### `GET /matters/{matter_id}/conversations/{conversation_id}/export` (built, #116)

The conversation as a Markdown file, for "Export chat": `text/markdown`, with `Content-Disposition: attachment; filename="conversation-7.md"`.
- **The file:** each question, then each answer with its numbered sources, followed by notes for grounding flags, removed sentences, source warnings, and partial or unfinished answers.
- **Audit:** each export is logged as `chat_export`.

## Audit log (built, #82)

Insert-only: entries can't be changed. They're deleted only once they're older than `AUDIT_RETENTION_DAYS` (decision 022), by the daily housekeeping or the admin command `purge-audit`. Every entry has these fields:

```json
{"id": 4182, "time": "2026-12-22T10:31:04Z", "request_id": "6f1c…", "user_email": "advocate@firm.example",
 "matter_id": "sharma-v-gupta", "action": "ask", "question": "...", "document_id": 12, "title": "Lease deed",
 "pages": [31, 32], "target_email": null, "change": null, "conversation_id": 7}
```

`action` is one of the values below. A field that doesn't apply to the action is `null`.

| `action` | Fields set besides `id`, `time`, `request_id`, `user_email` |
| --- | --- |
| `ask` | `matter_id`, `question`, `conversation_id`, plus `document_id`, `title` and `pages` of a cited source |
| `open_document` | `matter_id`, `document_id`, `title` (`pages` is null: the whole PDF is sent, and the `#page` in the link never reaches the server) |
| `upload` | `matter_id`, `title`. `document_id` is null: the entry is made when the file is accepted, before it's ingested, so a failed upload is recorded too. |
| `login` | none |
| `login_failed` | none; `user_email` is the email that was tried |
| `chat_export` | `matter_id`, `conversation_id` (#116) |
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

Each entry also has **`matter_name`** and **`user_name`** (#130): the matter's and the user's names now, or null if there's no such matter, or no name is set.

Newest first. `next_before` is null on the last page. Pages are cut by `id` (keyset pagination), so entries arriving while an admin reads don't shift the next page.

## Changelog

- **0.13.0** (23 Dec 2026, #119): helpful not-found.
  - **New object:** ClosestPage.
  - **New fields:** `closest` in the `POST /ask` response, in the stream's `done` event, and on stored answers.
  - **Changed text:** a not-found answer now says what was searched and how to ask again, over several `sentence` events instead of one. The UI should still branch on `found`, never on the text.

- **0.12.0** (23 Dec 2026, #118): follow-ups.
  - **New fields:** `searched_for` in the `POST /ask` response and on a conversation's messages.
  - **New stream event:** `searched`, before any sentence, for a follow-up that was rewritten.
  - **Changed behaviour:** a follow-up is searched and answered as a standalone question written from the earlier turns. The export shows it as "Searched for: ...".

- **0.11.0** (23 Dec 2026, #117): the intent router.
  - **New fields:** `intent` in the `POST /ask` response, in the stream's `done` event, and on a conversation's messages.
  - **Changed behaviour:** greetings, out-of-scope messages and questions about the matter are no longer searched. They get fixed text, or a list of documents from the database.

- **0.10.0** (23 Dec 2026, #130): data for the UI's screens.
  - **New fields:** `GET /me` adds `user_id`, `name`, `initials` and `title`. `GET /matters` adds `client`, `description`, `status`, `last_activity_at` and `members`. The documents list adds `added_by`, `flags`, `pages_done` and `error`. Audit entries add `matter_name` and `user_name`.
  - **New endpoints:**
    - `GET /matters/{matter_id}`;
    - admins: `POST /matters`, `PATCH /matters/{matter_id}`, `POST` and `DELETE` on members, and `GET /admin/users`;
    - every member: `GET /matters/{matter_id}/members`.
- **0.9.0** (23 Dec 2026, #116): conversations.
  - **New endpoints:** list, read, delete and export your own conversations (`/matters/{matter_id}/conversations/...`).
  - **`POST /ask` and `POST /ask/stream`:** an optional `conversation_id` in the request. `POST /ask` returns `conversation_id`, and the stream sends a first `conversation` event.
  - **Audit:** a `chat_export` action, and a `conversation_id` field on entries.
- **0.8.0** (23 Dec 2026, #87): the React UI is served at `GET /app/{path:path}`, where `path` can contain slashes.
- **0.7.0** (23 Dec 2026): a `partial` stream event, before `done`, for an answer the model stopped with "not found" after some sentences.
- **0.6.0** (23 Dec 2026, #86): streaming.
  - **New endpoint:** `POST /ask/stream`, with the events agreed in 0.1.0.
  - **Added:** `starts_line` on `sentence` events. The proposed `index`, order rules and `model` in `done` are now built.
- **0.5.0** (23 Dec 2026, #85): uploads.
  - **New endpoints:** `POST /matters/{matter_id}/documents`, `GET /matters/{matter_id}/uploads/{upload_id}` and `POST /matters/{matter_id}/uploads/{upload_id}/retry`.
  - **New errors:** 409 `duplicate` and 409 `not_failed`.
  - **`GET /matters/{matter_id}/documents`** also lists unfinished uploads, and gains `upload_id`. `id` and `pages` may be null.
  - **Changed from the agreed format:**
    - each `flagged_pages` entry is an object, `{page, reason, phrases}`, not a page number, because it covers two reasons: OCR, and text addressed to AI;
    - the upload status gains `title`;
    - the `upload` audit entry has no `document_id` (see the audit log).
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
