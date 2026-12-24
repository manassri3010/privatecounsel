# UI design

Manas's design for the v1.0 web UI. It drives issues #87–#91.

- **`app-v3/*.html` (current, 24 Dec 2026):** black and blue, matching the marketing site. Screens: login, matters, documents, chat, audit log. They replace the cream-and-orange look below (#137).
- **`*.png` and `source/*.html` (23 Dec 2026):** the first design, cream and orange. Its **layout and behaviour notes under "Screens" still apply**; only the look changed.
- **Both are visual reference only.**
  - **Don't copy their runtime:** the `support.js` script they load (it isn't in this folder) and the `x-dc` tags.
  - **Don't copy their Google Fonts links:** the app self-hosts its fonts and makes no request outside the firm's server.
  - **The names, matters and documents in them are invented.** No client data.

The UI is built in React + Vite, in `web/` (#87).

## Design tokens (app-v3)

Taken from `app-v3/`. The UI defines each one once, as a CSS variable in `web/src/tokens.css` (decision 031).

**Colours:**
- **Surfaces:** page `#000`; panels `#0a0a0a`; cards and inputs `#0d0d0d`; the selected nav item `#121212`.
- **Lines:** `#161616`, `#131313` between table rows, `#262626` for ghost buttons and the drop zone.
- **Accent `#4c8dff`:** the focus ring, progress bars, the selected matter's dot. On a tint, `#6aa8ff` on `#0f1f3d` (blue chips, the drop zone's icon tile).
- **Text:** `#f5f5f4`; body `#d4d4d4`; secondary `#a1a1a1` and `#8a8a8a`; muted `#858585`.
  - **Changed from the mockups for contrast:** their greys `#5c5c5c`, `#6b6b6b` and `#7a7a7a` are under 4.5:1 on these surfaces. All three become `#858585`, which is 5.3:1 or more on every surface the UI uses.
- **Primary buttons and pressed filters** are white with black text. White text on the blue accent would be 3.2:1, so the accent is never a button background.
- **Status chips** (tinted background, light text, each above 7:1): green `#6ee7a0` on `#0f2418` (Active, Ready); blue (Processing, "Text for AI removed"); grey `#bdbdbd` on `#151515` (On hold, Closed, "Read by OCR"); red `#ff8a7a` on `#2a1210` (Failed). Online dot `#4ade80`.

**Type:** **Inter** 400, 500 and 600, self-hosted from `@fontsource/inter` (latin and latin-ext). 14px body, 13px controls, 12–12.5px labels; headings 600 with tight tracking.

**Shape:**
- the screen's panel and the sign-in card have a 22px radius;
- cards and the drop zone have an 18px radius;
- inputs and tiles have a 12px radius, nav items 10px;
- every button, filter and chip is a pill (999px).

**Focus:** one rule for everything, a 2px `#4c8dff` outline 2px outside the element. Inputs use the accent border and a soft ring instead, as in the login mockup.

## Screens

### Login (`login.png`, #87)
- **Two panels.**
  - **Left (dark):** the logo, the headline "Ask your case files. Get answers that cite the page.", and three promises: documents never leave the server; each matter is walled off; every answer is checked against the page it cites.
  - **Right:** "Sign in", with email, password and an orange button. Under it: "Forgot your password? Ask your firm's admin…", because there's no email reset.
- **Footer:** "Secure connection · office network".
- **API:**
  - `POST /login`, then `GET /me`.
  - The errors `invalid_credentials` and `rate_limited` (with `Retry-After`) are shown above the button.
  - `dev_mode_local_only` is shown as is.

### Shell: the navigation sidebar (on every screen after login)
- **Logo, then nav:** Dashboard, Matters, Documents, Audit log (admins only), Settings.
- **At the bottom:** the user (initials and name), and a status card: "Private server online · Qwen3-8B · runs on your hardware".
- **API:**
  - `GET /me` for the user;
  - `GET /health` for the status card: `status` and `model`. It shows "offline" when the request fails or returns 503.

### Matters (`matters.png`, #88)
- **Header:** "Matters, N matters you have access to", a search box, and "+ New matter".
- **Filter pills:** All, Active, On hold, Closed, each with a count.
- **One card per matter:**
  - its name and a one-line description;
  - its status and document count;
  - the members' initials;
  - the client, and the last activity.
- **Footer:** "Only matters you're a member of appear here."
- **API:** `GET /matters`. The description, status, client, members and last activity are new (see below).

### Chat (`chat.png`, #89)
- **Three panels:** nav, chat, details.
- **Chat header:** the matter, "Export chat", and a ⋮ menu.
- **The user's message** is an orange bubble on the right.
- **The answer** is a card. It's built from the `sentence` events of `POST /ask/stream` as they arrive, keeping paragraphs (`starts_line`).
  - **Citation numbers** like `[1]` are links.
  - **"Sources":** one chip per citation, "1 Leave and Licence Agreement · p. 4".
  - **Notes** under the sources:
    - **Prompt injection** (`warnings`, and `removed` events): "A passage on p. 7 was written to AI systems… removed before answering. See page 7".
    - **Grounding flags** (`flag` events): the flagged sentence is marked, with the reason.
    - **A partial answer** (`partial`): "The documents only partly answer this".
- **Suggested follow-ups:** pills under the answer (#121).
- **A progress line** while the answer streams: "Checking citations · 2 s".
- **The composer:**
  - a chip with the matter;
  - "Private · nothing leaves your server";
  - a paperclip, which opens the upload;
  - the input and an orange send button.
- **The details panel:**
  - client, description, status, last activity;
  - "Documents · N": pages, an "OCR" flag, and a progress bar for an upload still running, plus "+ Upload document";
  - "People with access": each person with a role, plus "+ Add person".

### Citation viewer (`citation.png`, #90)
- **Clicking a citation** (a number or a source chip) **swaps the details panel** for the cited page.
- **Header:** the document's title, "Page 4 of 9 · source [1]", the previous and next page, and a close button (‹ ›).
- **Tabs** for the answer's sources: `[1] p. 4`, `[2] p. 5`, `[3] p. 6`.
- **The page,** with the passage that supports the sentence highlighted in orange.
- **Under the page:** "Highlighted: the passage that supports sentence 1 of the answer. Every number in that sentence (30 days) appears on this page."
  - When the sentence has a grounding flag, this says which value isn't on the page instead.
- **Opening a page** is audit-logged by the document route (#82).

### Documents (`documents.png`, #88)
- **The matter's page,** with tabs: Chat · Documents N · People N.
- **A drop zone:** "Drop PDFs here… PDF only, up to 50 MB each. Scanned pages are read with OCR. Files stay on your server.", with "Choose files".
- **The table:** document, pages, status, flags, added by, added, and actions.
  - **Status:**
    - "Ready";
    - "Processing · page 9 of 14", with a bar;
    - "Failed · not a valid PDF", with Retry.
  - **Flags:**
    - "Text for AI removed · p. 7";
    - "Read by OCR · pp. 1 to 5";
    - "Checking", while it runs;
    - "None".
- **A legend** under the table explains the two flags.
- **API:**
  - `GET /matters/{id}/documents`;
  - `POST /matters/{id}/documents`;
  - `GET /matters/{id}/uploads/{upload_id}` every 2 seconds while one is running;
  - `POST …/retry`.
- **A file refused at upload** (413 `too_large`, 415 `not_a_pdf`) is never stored. Its "Failed" row exists only in the browser, until the page is reloaded, with the server's message. Retry then means choosing the file again.

### Audit log (`audit-log.png`, #91, admins only)
- **Header:** "Every question, document opened, sign-in and access change. Admins only.", and "Export CSV".
- **Filters:** person, matter, action (All, Questions, Documents opened, Sign-ins), From, To, and Apply.
- **The table:** when, person, action (a coloured pill), matter, detail.
  - An `ask` shows the question and "cited pp. 4, 5, 6". Its entries are grouped by `request_id`.
- **Footer:** "Entries can't be edited or deleted. They're kept for 365 days, then removed automatically." It shows `AUDIT_RETENTION_DAYS`. There are Previous and Next buttons.
- **API:** `GET /admin/audit`. "Previous" goes back through the `before` cursors already seen.

## API data the screens need that doesn't exist yet

Each item is proposed here and goes into `docs/api.md` with the issue that builds it.

**People:**
1. **A display name.** "Manas S.", the initials in the sidebar, the people lists and the audit log's Person column all need one. Today a user has only an email. Proposed: a `name` field on users, set with the admin command line, and returned by `GET /me`, the people lists, and the audit entries (`user_name`). It falls back to the email.
2. **A role label per person.** "admin" or "associate" in "People with access", and "as associate" in the audit log. `is_admin` covers "admin". Proposed: an optional `title` on users (for example "associate" or "partner"), shown as text and granting no permissions.

**Matters:**

3. **Matter details:**
   - `client`, `description` and `status` (`active`, `on_hold` or `closed`) on matters, for the matter cards, the filter pills and the details panel;
   - `last_activity_at`, the time of the latest question, upload or document opened in the matter;
   - `members`, as `[{name, initials, title}]`.

   They're added to `GET /matters`. Matters today have only an ID and a name.
4. **Creating matters and adding people from the UI.** The mockups have "+ New matter", "+ Add person" (in the details panel), and the People tab. Today matters and members are managed only from the command line (decision 018). Proposed, for admins:
   - `POST /matters`;
   - `GET /matters/{id}/members`, `POST /matters/{id}/members`, and `DELETE /matters/{id}/members/{user}`.

   Adding and removing members is already audit-logged. Admins still see only the matters they're members of, so the person who creates a matter is added to it.
5. **A user list for admins,** for the audit log's Person filter and for "+ Add person": `GET /admin/users`.
6. **Matter names in the audit log.** The table shows "Mehta Traders", but audit entries hold `matter_id` only. Admins see only their own matters, so the UI can't always look a name up. Proposed: `matter_name` on each audit entry.

**Documents and citations:**

7. **Flags and uploader on the documents list.** The table and the details panel show flags, "Added by" and progress for every row. Today flags are only in an upload's status. Proposed, on each item of `GET /matters/{id}/documents`:
   - `added_by`;
   - `flags`, as `{"ocr_pages": [1, 2, 3, 4, 5], "ai_text_pages": [7]}`;
   - `pages_done`, while running;
   - `error`, when failed.

   Documents added with the ingest command have no upload row. Their flags come from the chunks (`ocr`, and the injection detector), so they're computed for every document.
8. **The cited passage, for the highlight.** The citation viewer highlights the passage that supports the sentence. Today a Citation has the document, pages and heading, but not the passage. Proposed: add `chunk_id` and `passage` to Citation, where `passage` is the chunk's text as stored, not the redacted prompt text.
   - **The page itself** is rendered from the PDF in the browser with pdf.js, self-hosted, so it's the original page. The highlight is drawn over the text that matches the passage. The mockup shows the page's text set in type. The real page is the stronger proof, and it's what the user would check.
   - The "Every number in that sentence appears on this page" note needs no new data. A sentence with no `flag` event passed the grounding check.

**Audit log:**

9. **Sign-in details.**
   - **"Office network" on a sign-in:** proposed, the client IP on `login` and `login_failed` entries (`ip`). The network name would be a label the firm sets for its own address ranges, which is later work, so v1.0 shows the IP.
   - **"3 attempts, then locked for 15 min" on a failed sign-in:** the rate limit's own refusals aren't logged today (decision 019). Proposed: the UI groups consecutive `login_failed` entries for one email. A `login_locked` action is recorded when the limit first refuses an email, with the wait in seconds.
10. **CSV export.** Proposed: `GET /admin/audit.csv`, with the same filters, for up to 50,000 rows. Exporting in the browser would page through the API and break for a long period.

**Chat:**

11. **Export chat.** Built with #116: `GET /matters/{matter_id}/conversations/{id}/export` returns Markdown with the sources listed, and each export is audit-logged (`chat_export`).
12. **Suggested follow-ups:** #121, a stream event before `done`.

**Screens not in the mockups:** Dashboard and Settings are in the nav, but they have no design. Proposed: both are left out of v1.0's nav until they have one.
