"""Conversations (#116, decision 025): each user's chats in a matter, stored so the UI can show and export them.

Only the owner can see a conversation, and only while they're a member of its matter: anyone else gets 404,
as for matters (decision 018). An answer is stored as it reached the user: the sentences sent, never a
removed one. Kept for CONVERSATION_RETENTION_DAYS after the last message, then purged by the daily
housekeeping (maintenance.py). The audit log keeps the questions for its own period (AUDIT_RETENTION_DAYS).
"""

from dataclasses import dataclass, field

from psycopg.types.json import Jsonb

from .auth import ApiError

TITLE_LENGTH = 80


def title_from(question):
    """The first question on one line, cut at a word to at most 80 characters."""
    text = " ".join(question.split())
    if len(text) <= TITLE_LENGTH:
        return text
    cut = text[:TITLE_LENGTH - 1].rsplit(" ", 1)[0]
    return cut + "…"


def _not_found():
    return ApiError(404, "not_found", "Conversation not found")


def start(conn, user_id, matter_id, question):
    """A new conversation, titled by its first question. Returns its id."""
    return conn.execute("INSERT INTO conversations (user_id, matter_id, title) VALUES (%s, %s, %s) RETURNING id",
                        (user_id, matter_id, title_from(question))).fetchone()[0]


def check_owner(conn, user_id, matter_id, conversation_id):
    """404 unless the conversation is the user's and in this matter. Membership is checked by the caller."""
    row = conn.execute("SELECT 1 FROM conversations WHERE id = %s AND user_id = %s AND matter_id = %s",
                       (conversation_id, user_id, matter_id)).fetchone()
    if row is None:
        raise _not_found()


def for_question(conn, user_id, matter_id, conversation_id, question):
    """The conversation a question goes into: the one named (checked), or a new one."""
    if conversation_id is None:
        return start(conn, user_id, matter_id, question)
    check_owner(conn, user_id, matter_id, conversation_id)
    return conversation_id


@dataclass
class Answer:
    """An answer as the user saw it."""
    text: str
    found: bool
    partial: bool = False
    failed: bool = False
    citations: list = field(default_factory=list)  # dicts in the shape of docs/api.md
    warnings: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    flags: list = field(default_factory=list)  # [{sentence, value, reason}], as GroundingFlag
    closest: list = field(default_factory=list)  # [ClosestPage]: not found or partial, never citations (#119)


def add_question(conn, conversation_id, question, intent=None, searched_for=None):
    """intent: what the router (#117) decided the question was. searched_for: a follow-up's standalone
    rewrite (#118), which is what was searched."""
    conn.execute("""INSERT INTO messages (conversation_id, role, text, intent, searched_for)
                    VALUES (%s, 'user', %s, %s, %s)""", (conversation_id, question, intent, searched_for))
    conn.execute("UPDATE conversations SET last_active_at = now() WHERE id = %s", (conversation_id,))


def add_answer(conn, conversation_id, answer: Answer):
    conn.execute(
        """INSERT INTO messages (conversation_id, role, text, found, partial, failed, citations, warnings, removed,
                                 flags, closest)
           VALUES (%s, 'assistant', %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (conversation_id, answer.text, answer.found, answer.partial, answer.failed, Jsonb(answer.citations),
         Jsonb(answer.warnings), Jsonb(answer.removed), Jsonb(answer.flags), Jsonb(answer.closest)))
    conn.execute("UPDATE conversations SET last_active_at = now() WHERE id = %s", (conversation_id,))


HISTORY_TURNS = 6  # earlier turns read for a new message: enough for the router and for follow-ups (#118)


def history(conn, conversation_id, turns=HISTORY_TURNS):
    """The last earlier turns, oldest first: [(question, intent, answer_text, searched_for)]. answer_text is ""
    while a question has no answer stored (its answer failed before it could be stored)."""
    rows = conn.execute(
        """SELECT role, text, intent, searched_for FROM messages WHERE conversation_id = %s
           ORDER BY id DESC LIMIT %s""", (conversation_id, turns * 2)).fetchall()
    out = []
    answer = ""
    for role, text, intent, searched_for in rows:  # newest first: an answer comes before its question
        if role == "assistant":
            answer = text
        else:
            out.append((text, intent, answer, searched_for))
            answer = ""
    return out[::-1][-turns:]


def listing(conn, user_id, matter_id):
    """The user's conversations in a matter, the most recently active first."""
    rows = conn.execute(
        """SELECT c.id, c.title, c.created_at, c.last_active_at, count(m.id)
           FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id
           WHERE c.user_id = %s AND c.matter_id = %s
           GROUP BY c.id ORDER BY c.last_active_at DESC, c.id DESC""", (user_id, matter_id)).fetchall()
    return [{"id": i, "title": t, "created_at": c, "last_active_at": a, "message_count": n}
            for i, t, c, a, n in rows]


def read(conn, user_id, matter_id, conversation_id):
    """One conversation with all its messages, oldest first. 404 if it isn't the user's in this matter."""
    row = conn.execute(
        """SELECT id, matter_id, title, created_at, last_active_at FROM conversations
           WHERE id = %s AND user_id = %s AND matter_id = %s""", (conversation_id, user_id, matter_id)).fetchone()
    if row is None:
        raise _not_found()
    messages = conn.execute(
        """SELECT id, role, text, intent, searched_for, found, partial, failed, citations, warnings, removed, flags,
                  closest, created_at
           FROM messages WHERE conversation_id = %s ORDER BY id""", (conversation_id,)).fetchall()
    keys = ("id", "role", "text", "intent", "searched_for", "found", "partial", "failed", "citations", "warnings",
            "removed", "flags", "closest", "created_at")
    return {"id": row[0], "matter_id": row[1], "title": row[2], "created_at": row[3], "last_active_at": row[4],
            "messages": [dict(zip(keys, m)) for m in messages]}


def delete(conn, user_id, matter_id, conversation_id):
    """Deletes the conversation and its messages. The audit log's entries stay (decision 025)."""
    deleted = conn.execute("DELETE FROM conversations WHERE id = %s AND user_id = %s AND matter_id = %s",
                           (conversation_id, user_id, matter_id)).rowcount
    if not deleted:
        raise _not_found()


def purge(conn, days):
    """Deletes conversations with no message for `days` days. Returns how many."""
    return conn.execute("DELETE FROM conversations WHERE last_active_at < now() - make_interval(days => %s)",
                        (days,)).rowcount


def _pages(c):
    start, end = c.get("page_start"), c.get("page_end")
    return f"p. {start}" if start == end or end is None else f"pp. {start}–{end}"


def to_markdown(conversation, matter_name):
    """The conversation as Markdown, for "Export chat": each question, each answer with its sources."""
    lines = [f"# {conversation['title']}", "",
             f"Matter: {matter_name} · started {conversation['created_at']:%d %b %Y, %H:%M} UTC", ""]
    for m in conversation["messages"]:
        if m["role"] == "user":
            lines += [f"**Question:** {m['text']}", ""]
            if m.get("searched_for"):  # a follow-up, as it was searched (#118)
                lines += [f"_Searched for: {m['searched_for']}_", ""]
            continue
        lines += [m["text"] or "_No answer was given._", ""]
        if m["partial"]:
            lines += ["_The documents in this matter only partly answer this question._", ""]
        if m["failed"]:
            lines += ["_The answer couldn't be finished._", ""]
        if m["citations"]:
            lines.append("Sources:")
            lines += [f"{c['number']}. {c['title']}, {_pages(c)}" for c in m["citations"]]
            lines.append("")
        if m.get("closest"):  # not citations: nothing on these pages was found to answer the question (#119)
            lines.append("Closest pages (these don't answer the question):")
            lines += [f"- {c['title']}, {_pages(c)}" for c in m["closest"]]
            lines.append("")
        for f in m["flags"]:
            lines += [f"_Check this: \"{f['value']}\" ({f['reason']})._", ""]
        for r in m["removed"]:
            lines += [f"_A sentence was removed: it copied text written to AI systems in {r['title']}, "
                      f"{_pages(r)}._", ""]
        for w in m["warnings"]:
            lines += [f"_Note: {w['title']}, {_pages(w)} contains text written to AI systems. It was kept out of "
                      "the answer._", ""]
    lines.append("Exported from PrivateCounsel. Check every answer against the cited pages.")
    return "\n".join(lines) + "\n"
