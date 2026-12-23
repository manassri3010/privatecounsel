"""Matters, their members and the people in them, as the UI's screens show them (#130, docs/design/README.md).

Access is decision 018's: a matter is seen only by its members, admins included. Admins can also create
matters, change their details and manage their members, but only in matters they belong to.
"""

import re

import psycopg
from psycopg.types.json import Jsonb

from ingestion.instructions import find_instructions

from . import audit
from .auth import ApiError

STATUSES = ("active", "on_hold", "closed")
MATTER_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")


def initials(name, email):
    """Two letters for an avatar: "Manas S." -> "MS", "A. Iyer" -> "AI"; from the email without a name."""
    words = re.findall(r"[^\W\d_]+", name or "")
    if len(words) >= 2:
        return (words[0][0] + words[-1][0]).upper()
    if words:
        return words[0][:2].upper()
    return (re.sub(r"[^A-Za-z]", "", email.split("@")[0])[:2] or "?").upper()


def person(user_id, email, name, title, is_admin):
    """A user as the UI shows them: the name falls back to the email."""
    return {"user_id": user_id, "email": email, "name": name or email, "initials": initials(name, email),
            "title": title, "is_admin": is_admin}


def _require_admin(session):
    if not session.is_admin:
        raise ApiError(404, "not_found", "Not Found")  # as for GET /admin/audit: not there for others


def members(conn, matter_id):
    rows = conn.execute(
        """SELECT u.id, u.email, u.name, u.title, u.is_admin FROM matter_members mm JOIN users u ON u.id = mm.user_id
           WHERE mm.matter_id = %s AND NOT u.disabled ORDER BY coalesce(u.name, u.email), u.id""",
        (matter_id,)).fetchall()
    return [person(*r) for r in rows]


def listing(conn, user_id, matter_id=None):
    """The user's matters (or one of them) by name, with what the matter cards and the details panel show.

    last_activity_at is the latest audit entry for the matter (a question, upload, document opened or
    membership change), or when the matter was created if there's none left (AUDIT_RETENTION_DAYS).
    """
    rows = conn.execute(
        """SELECT m.id, m.name, m.client, m.description, m.status,
                  (SELECT count(*) FROM documents d WHERE d.matter_id = m.id),
                  greatest(m.created_at, (SELECT max(a.at) FROM audit_log a WHERE a.matter_id = m.id))
           FROM matter_members mm JOIN matters m ON m.id = mm.matter_id
           WHERE mm.user_id = %s AND (%s::text IS NULL OR m.id = %s)
           ORDER BY m.name, m.id""", (user_id, matter_id, matter_id)).fetchall()
    return [{"id": i, "name": n, "client": c, "description": d, "status": s, "document_count": count,
             "last_activity_at": at, "members": members(conn, i)} for i, n, c, d, s, count, at in rows]


def _slug(name):
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50].strip("-")
    return slug or "matter"


def create(conn, session, name, client=None, description=None, matter_id=None):
    """A new matter, admins only. The admin who creates it is its first member. Returns its id."""
    _require_admin(session)
    name = (name or "").strip()
    if not name:
        raise ApiError(400, "invalid_request", "name: give the matter a name.")
    if matter_id is not None and not MATTER_ID.fullmatch(matter_id):
        raise ApiError(400, "invalid_request", "id: lower-case letters, digits and hyphens, e.g. kapoor-v-mehta.")
    base = matter_id or _slug(name)
    for n in range(1, 100):
        candidate = base if n == 1 else f"{base}-{n}"
        try:
            with conn.transaction():
                conn.execute("INSERT INTO matters (id, name, client, description) VALUES (%s, %s, %s, %s)",
                             (candidate, name, _clean(client), _clean(description)))
            break
        except psycopg.errors.UniqueViolation:
            if matter_id is not None:
                raise ApiError(409, "duplicate", f"There's already a matter with the ID {matter_id}.") from None
    else:
        raise ApiError(409, "duplicate", "Too many matters with this name. Give it an ID.")
    _add(conn, session, candidate, session.user_id)
    return candidate


def _clean(text):
    text = (text or "").strip()
    return text or None


def update(conn, session, matter_id, changes):
    """Changes a matter's name, client, description or status. Admins who are members only."""
    _require_admin(session)
    sets, args = [], []
    for field in ("name", "client", "description", "status"):
        if field not in changes:
            continue
        value = changes[field]
        if field == "name" and not (value or "").strip():
            raise ApiError(400, "invalid_request", "name: a matter needs a name.")
        if field == "status" and value not in STATUSES:
            raise ApiError(400, "invalid_request", "status: one of active, on_hold, closed.")
        sets.append(f"{field} = %s")
        args.append(value.strip() if field in ("name", "status") else _clean(value))
    if sets:
        conn.execute(f"UPDATE matters SET {', '.join(sets)} WHERE id = %s", (*args, matter_id))


def _add(conn, session, matter_id, user_id):
    email = conn.execute("SELECT email FROM users WHERE id = %s AND NOT disabled", (user_id,)).fetchone()
    if email is None:
        raise ApiError(404, "not_found", "User not found")
    added = conn.execute("INSERT INTO matter_members (user_id, matter_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                         (user_id, matter_id)).rowcount
    if added:
        audit.record(conn, "membership_change", session.email, matter_id, target_email=email[0], change="added")


def add_member(conn, session, matter_id, user_id):
    _require_admin(session)
    _add(conn, session, matter_id, user_id)


def remove_member(conn, session, matter_id, user_id):
    _require_admin(session)
    row = conn.execute(
        """DELETE FROM matter_members mm USING users u WHERE mm.user_id = u.id AND mm.user_id = %s
           AND mm.matter_id = %s RETURNING u.email""", (user_id, matter_id)).fetchone()
    if row is None:
        raise ApiError(404, "not_found", "Not a member of this matter")
    audit.record(conn, "membership_change", session.email, matter_id, target_email=row[0], change="removed")


def users(conn, session):
    """Every user, for the audit log's Person filter and "+ Add person". Admins only."""
    _require_admin(session)
    rows = conn.execute("SELECT id, email, name, title, is_admin, disabled FROM users "
                        "ORDER BY coalesce(name, email), id").fetchall()
    return [{**person(i, e, n, t, a), "disabled": d} for i, e, n, t, a, d in rows]


def document_flags(conn, document_id):
    """{"ocr_pages", "ai_text_pages"} for a document: pages read by OCR, and pages with text addressed to AI
    systems. Worked out from its chunks the first time it's asked for, then kept on the document."""
    stored = conn.execute("SELECT flags FROM documents WHERE id = %s", (document_id,)).fetchone()
    if stored and stored[0] is not None:
        return stored[0]
    ocr, ai = set(), set()
    for start, end, is_ocr, text in conn.execute(
            "SELECT page_start, page_end, ocr, text FROM chunks WHERE document_id = %s", (document_id,)):
        if is_ocr:
            ocr.update(range(start, end + 1))
        if find_instructions(text):
            ai.add(start)  # as flagged_pages: the chunk's first page
    flags = {"ocr_pages": sorted(ocr), "ai_text_pages": sorted(ai)}
    conn.execute("UPDATE documents SET flags = %s WHERE id = %s", (Jsonb(flags), document_id))
    return flags
