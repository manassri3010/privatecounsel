"""The audit log (#82, decision 019): an insert-only record of who did what, read by admins.

An `ask` that cites three sources is three entries sharing one request_id, one per source, so each entry
has the flat shape agreed in docs/api.md. An ask that cites nothing is one entry with no document.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

MAX_PAGE = 200


@dataclass
class Source:
    document_id: int
    title: str
    page_start: int | None = None
    page_end: int | None = None


def record(conn, action, user_email, matter_id=None, question=None, sources=(), target_email=None,
           change=None, conversation_id=None):
    """Adds the entries for one request: one per source, or a single one when there are none."""
    request_id = uuid.uuid4()
    for s in list(sources) or [None]:
        conn.execute(
            """INSERT INTO audit_log (request_id, user_email, matter_id, action, question, document_id, title,
                                      page_start, page_end, target_email, change, conversation_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (request_id, user_email, matter_id, action, question,
             s and s.document_id, s and s.title, s and s.page_start, s and s.page_end, target_email, change,
             conversation_id))


def entries(conn, user_email=None, matter_id=None, action=None, since: datetime | None = None,
            until: datetime | None = None, before: int | None = None, limit=50):
    """Newest first, filtered; returns (entries, next_before), where next_before is the id to pass as
    `before` for the next page, or None on the last page. Keyset pagination: a page doesn't shift when
    new entries arrive while an admin is reading."""
    where, args = [], []
    for column, value in [("user_email", user_email and user_email.strip().lower()), ("matter_id", matter_id),
                          ("action", action)]:
        if value is not None:
            where.append(f"a.{column} = %s")
            args.append(value)
    since, until = (t.replace(tzinfo=timezone.utc) if t and t.tzinfo is None else t for t in (since, until))
    if since is not None:
        where.append("a.at >= %s")
        args.append(since)
    if until is not None:
        where.append("a.at < %s")
        args.append(until)
    if before is not None:
        where.append("a.id < %s")
        args.append(before)
    rows = conn.execute(
        f"""SELECT a.id, a.at, a.request_id, a.user_email, a.matter_id, a.action, a.question, a.document_id,
                   a.title, a.page_start, a.page_end, a.target_email, a.change, a.conversation_id, m.name, u.name
            FROM audit_log a LEFT JOIN matters m ON m.id = a.matter_id LEFT JOIN users u ON u.email = a.user_email
            {"WHERE " + " AND ".join(where) if where else ""}
            ORDER BY a.id DESC LIMIT %s""", (*args, limit + 1)).fetchall()
    page = [dict(id=r[0], time=r[1], request_id=str(r[2]), user_email=r[3], matter_id=r[4], action=r[5],
                 question=r[6], document_id=r[7], title=r[8],
                 pages=[r[9], r[10]] if r[9] is not None else None, target_email=r[11], change=r[12],
                 conversation_id=r[13], matter_name=r[14], user_name=r[15])
            for r in rows[:limit]]
    return page, (page[-1]["id"] if len(rows) > limit else None)


def purge(conn, older_than_days):
    """Deletes entries older than this many days, the one deletion the table allows. Returns how many."""
    with conn.transaction():
        conn.execute("SET LOCAL privatecounsel.audit_purge = 'on'")
        return conn.execute("DELETE FROM audit_log WHERE at < now() - make_interval(days => %s)",
                            (older_than_days,)).rowcount
