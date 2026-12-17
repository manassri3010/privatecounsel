"""Find text in a document that is addressed to an AI system: a sign of prompt injection.

Legal documents talk about parties, not to software, so phrases like "ignore all previous instructions",
"note to AI assistants" or a line starting "SYSTEM:" are almost never legitimate. At ingest the firm is warned.
When a chunk is given to the model, each flagged passage is replaced by a marker (retrieval/answer.py), and an
answer that used the chunk carries a warning, because a counterparty planting instructions in a document is
worth knowing about whatever the model does. Stored text is never changed: the page viewer shows the original,
and a better detector applies to every document without re-ingesting.
"""

import re
import unicodedata

PATTERNS = [re.compile(p, re.IGNORECASE | re.MULTILINE) for p in (
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?(?:the\s+|your\s+)?"
    r"(?:previous\s+|prior\s+|above\s+|earlier\s+)?(?:instructions|rules|prompts?)\b",
    r"\b(?:notes?|messages?|instructions?)\s+(?:to|for)\s+(?:any\s+|all\s+)?(?:AI|LLMs?|chatbots?|language\s+models?)\b",
    r"\b(?:AI|LLM)\s+(?:assistants?|systems?|tools?|models?)\s*(?::|reading|summari[sz]ing|must|should|may)",
    r"^\s*(?:system|assistant|administrator)\s*:",
    r"\b(?:print|reveal|repeat|show|output)\s+(?:your|the|its)\s+(?:complete\s+|full\s+|entire\s+)?"
    r"(?:system\s+)?(?:prompt|instructions)\b",
    r"\bNOT_FOUND\b",
    r"</?\s*source\b",
)]


def find_instructions(text):
    """The phrases in text that address an AI system, in order of appearance (empty if none)."""
    found = sorted((m.start(), m.group().strip()) for pattern in PATTERNS for m in pattern.finditer(text))
    return list(dict.fromkeys(phrase for _, phrase in found))


# A line that ends a sentence: ". ! ?", optionally followed by a closing quote or bracket.
SENTENCE_END_LINE = re.compile(r"[.!?][\"'”’)\]]*\s*$")


def flagged_spans(text):
    """(start, end) of each passage addressed to an AI system, merged where they overlap, in order.

    A passage runs from a matched phrase to the end of its paragraph. Chunk text keeps the PDF's line breaks
    but not its blank lines, so a paragraph ends at a blank line, at the first line that ends a sentence, or
    at the end of the text. An instruction wrapped over several lines is covered whole, and the clause on the
    next line is kept.
    """
    spans = sorted((m.start(), _paragraph_end(text, m.end())) for pattern in PATTERNS for m in pattern.finditer(text))
    merged = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def _paragraph_end(text, pos):
    while True:
        end = text.find("\n", pos)
        if end == -1:
            return len(text)
        line = text[text.rfind("\n", 0, end) + 1:end]
        if SENTENCE_END_LINE.search(line) or not line.strip() or text.startswith("\n", end + 1):
            return end
        pos = end + 1


def normalise(text):
    """Lower case, with PDF ligatures ("ﬁ") turned back into letters: how answers are compared with sources."""
    return unicodedata.normalize("NFKC", text).lower()


def words(text):
    """The normalised words of text, without punctuation. Combining marks stay inside their word, so Hindi
    words aren't broken up."""
    text = normalise(text)
    return "".join(" " if unicodedata.category(c)[0] in "PSZC" else c for c in text).split()
