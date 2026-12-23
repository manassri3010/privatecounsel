"""Replies to messages that aren't searched (#117, decision 027): greetings, out-of-scope messages and
questions about the matter itself.

Greetings and out-of-scope replies are fixed text: they never come from the model, so they can't contain a
legal claim. Each says what the assistant can do. A question about the matter is answered from the database:
the documents' titles and page counts, never their contents, so it needs no citations and no checks.
"""

import re

from retrieval import intent as intents

CAN_DO = ("I answer questions from the documents in this matter, and cite the page each point comes from so "
          "you can check it.")

GREETINGS = {
    intents.HELLO: f"Hello. {CAN_DO} Ask about a clause, a section or a judgment, or ask which documents are "
                   "here.",
    intents.THANKS: "You're welcome. Ask another question about this matter whenever you like.",
    intents.CAPABILITIES: f"{CAN_DO} You can ask what a document says on a point, what a section provides, "
                          "what a judgment held, or which documents the matter contains. If the documents "
                          "don't answer a question, I say so rather than guess.",
}

OUT_OF_SCOPE = {
    intents.DRAFTING: f"I can't draft documents, notes or letters. {CAN_DO} You can use those answers in "
                      "your own draft.",
    intents.ADVICE: f"I can't advise on strategy or predict how a court will decide. {CAN_DO}",
    intents.OTHER_MATTER: "I can only see the documents in this matter. Open the other matter to ask about it.",
    intents.OFF_TOPIC: f"That's outside what I can help with. {CAN_DO}",
}


def fixed_reply(intent):
    """The fixed text for a greeting or an out-of-scope message."""
    if intent.kind == "greeting":
        return GREETINGS.get(intent.detail, GREETINGS[intents.HELLO])
    return OUT_OF_SCOPE.get(intent.detail, OUT_OF_SCOPE[intents.OFF_TOPIC])


# --- About the matter

JUDGMENT = re.compile(r"\sv(?:s)?\.?\s|\bINSC\b|\bS\.C\.R\b", re.I)
LISTED = 30  # documents listed at most; the Documents tab has the rest
_JUDGMENT_WORDS = re.compile(r"\b(?:judg(?:e)?ments?|cases?|rulings?|decisions?|precedents?)\b")
_STATUTE_WORDS = re.compile(r"\b(?:statutes?|acts?|bare\ acts?|laws?|legislation|codes?)\b", re.X)
_HAVE = re.compile(r"^(?:(?:do|does)\ (?:you|this\ matter|the\ matter|it)\ (?:have|contain|include|hold)|"
                   r"(?:is|are)\ (?:there\ )?)\s*(?P<what>.+?)\s*(?:in\ (?:this|the)\ matter|in\ here|here)?\s*[?.!]*$",
                   re.X | re.I)
_TOPIC = re.compile(r"\b(?:deal(?:s|ing)?\ with|about|on|concern(?:s|ing)?|relat(?:e|es|ing)\ to|mention(?:s|ing)?|"
                    r"cover(?:s|ing)?)\ (?P<topic>[\w '()-]{3,60}?)\s*[?.!]*$", re.X)
_BESIDES = re.compile(r"\b(?:besides|apart\ from|other\ than|except)\ (?P<what>[\w .,'()-]{3,80}?)\s*[?.!]*$", re.X)
_STOP = {"the", "a", "an", "of", "and", "any", "this", "that", "matter", "in", "here", "copy", "act", "s"}
TOPIC_MIN_MENTIONS = 2  # passages: a document mentioning the topic once in passing isn't about it


def documents(conn, matter_id):
    """(id, title, pages) of every searchable document in the matter, by title."""
    return conn.execute("SELECT id, title, pages FROM documents WHERE matter_id = %s ORDER BY lower(title)",
                        (matter_id,)).fetchall()


def _words(text):
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP and not re.fullmatch(r"\d{4}", w)}


def _line(title, pages):
    return f"- {title} ({pages} page{'' if pages == 1 else 's'})" if pages else f"- {title}"


def _listing(docs):
    lines = [_line(t, p) for _, t, p in docs[:LISTED]]
    if len(docs) > LISTED:
        lines.append(f"- and {len(docs) - LISTED} more: the Documents tab lists them all.")
    return "\n".join(lines)


def _kind(text):
    if _JUDGMENT_WORDS.search(text):
        return "judgment"
    if _STATUTE_WORDS.search(text):
        return "statute"
    return None


def _of_kind(docs, kind):
    if kind is None:
        return docs
    return [d for d in docs if bool(JUDGMENT.search(d[1])) == (kind == "judgment")]


def _plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def about_matter(conn, matter_id, message):
    """A reply to a question about the matter's documents, from the database."""
    docs = documents(conn, matter_id)
    if not docs:
        return "This matter has no documents yet. Add PDFs from the Documents tab, then ask about them."
    text = " ".join(message.lower().split())
    kind = _kind(text)
    noun = {"judgment": "judgment", "statute": "statute"}.get(kind, "document")

    if (have := _HAVE.match(" ".join(message.split()))) and not text.startswith(("are there", "is there")):
        wanted = _words(have.group("what"))
        matches = [d for d in docs if wanted and wanted <= _words(d[1])]
        what = have.group("what").strip(" ?.")
        if matches:
            return f"Yes. This matter has {_plural(len(matches), 'matching document')}:\n{_listing(matches)}"
        same_kind = _of_kind(docs, _kind(what.lower())) or docs
        listed = "documents" if len(same_kind) == len(docs) else f"{_kind(what.lower())}s"
        return (f"No. I couldn't find {what} among this matter's {_plural(len(docs), 'document')}. "
                f"These are the {listed} here:\n{_listing(same_kind)}")

    chosen = _of_kind(docs, kind)
    if besides := _BESIDES.search(text):
        excluded = _words(besides.group("what"))
        chosen = [d for d in chosen if not (excluded and excluded <= _words(d[1]))]
        if not chosen:
            return f"No. This matter has no other {noun}s. These are the documents here:\n{_listing(docs)}"
        return f"Yes. This matter also has {_plural(len(chosen), noun)}:\n{_listing(chosen)}"

    if topic := _TOPIC.search(text):
        word = topic.group("topic").strip()
        stem = re.sub(r"(?:ion|ions|al|s)$", "", word) if len(word) > 6 else word
        ids = [d[0] for d in chosen]
        counts = dict(conn.execute(
            """SELECT document_id, count(*) FROM chunks WHERE document_id = ANY(%s) AND text ILIKE %s
               GROUP BY document_id HAVING count(*) >= %s""",
            (ids, f"%{stem}%", TOPIC_MIN_MENTIONS)).fetchall()) if ids else {}
        hits = sorted((d for d in chosen if d[0] in counts), key=lambda d: -counts[d[0]])
        if not hits:
            return (f"None of this matter's {_plural(len(chosen), noun)} mention \"{word}\" more than in passing. "
                    "Try asking your question directly: I'll search every document for it.")
        return (f"These {_plural(len(hits), noun)} mention \"{word}\" most often, so they're the ones to ask "
                f"about:\n{_listing(hits)}")

    if text.startswith("how many"):
        return f"This matter has {_plural(len(chosen), noun)}:\n{_listing(chosen)}"
    if not chosen:
        return f"This matter has no {noun}s. These are the documents here:\n{_listing(docs)}"
    return f"This matter has {_plural(len(chosen), noun)} you can ask about:\n{_listing(chosen)}"
