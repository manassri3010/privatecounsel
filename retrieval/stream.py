"""Stream an answer sentence by sentence, each one checked before it is sent (#86, decision 021).

The model's tokens are buffered until a sentence is complete. Each complete sentence goes through the same
checks as a whole answer in retrieval/answer.py, in the same order:

1. citation variants rewritten ("[1, 2]" -> "[1][2]") and runs of bracketed numbers removed;
2. a repeat of an earlier sentence dropped;
3. **the copy check** (decision 009): a sentence copying text addressed to AI systems is never sent, and a
   `removed` event takes its place;
4. citations to sources that weren't given removed;
5. **the grounding check** (decision 011): values its cited sources don't support are sent as `flag`
   events, straight after the sentence.

Only then is the sentence sent. A sentence is complete when the next one has started (so "[1]" written
after the full stop still belongs to it), at a line break, or at the end of the reply.
"""

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass

from ingestion.instructions import words
from retrieval import grounding
from retrieval.answer import (CITATION, CITATION_VARIANT, MAX_ANSWER_TOKENS, NOT_FOUND_REPLY, ClosestPage,
                              closest_pages, not_found_sentences,
                              NUMBER_RUN, WITHHELD_MESSAGE, Citation, RemovedSentence, SourceWarning, Variant,
                              _runs, build_messages, redactions, sentence_spans, source_text, source_warnings)

log = logging.getLogger(__name__)

# After a sentence, the next one has begun once there follows, past spaces and complete citation markers,
# a character that isn't a bracket, or a complete bracket that isn't a number ("[Emphasis added]"); or a
# line break. An open bracket might still become a citation of the sentence before it ("... 2026. [1").
NEXT_STARTED = re.compile(r"[ \t]*(?:\[\d+\][ \t]*)*(?:[^\s\[]|\[(?!\d+\])[^\]\n]*\])|[ \t]*\n")


def normalise_citations(text):
    """[1, 2], [Source: 1] and the like as [1][2], as answer.parse_answer does before splitting sentences."""
    return CITATION_VARIANT.sub(lambda m: "".join(f"[{n}]" for n in re.findall(r"\d+", m.group(1))), text)


@dataclass(frozen=True)
class Sentence:
    index: int  # counts sent sentences from 0
    text: str
    citations: list[Citation]  # the sources this sentence cites
    starts_line: bool  # the model began it on a new line (a list item or a new paragraph)


@dataclass(frozen=True)
class Flag:
    sentence_index: int
    value: str
    reason: str


PARTIAL_MESSAGE = "The documents in this matter only partly answer this question."


@dataclass(frozen=True)
class Partial:
    """The model said NOT_FOUND after some sentences: what was sent stands, but the rest isn't answered."""
    sentences_sent: int
    message: str = PARTIAL_MESSAGE


@dataclass(frozen=True)
class Done:
    found: bool
    citations: list[Citation]  # every source the answer cites, in order of first appearance
    warnings: tuple[SourceWarning, ...]
    removed_citations: list[int]
    closest: tuple[ClosestPage, ...] = ()  # not found or partial: top-ranked pages not cited (#119)

    @property
    def cited(self):
        return bool(self.citations)


class SentenceBuffer:
    """Collects streamed text and hands out each sentence once it can't change any more."""

    def __init__(self):
        self.raw = ""
        self.text = ""  # raw, with citations normalised. Stable up to sent_upto: a citation still being
        self.sent_upto = 0  # written is after it, because a sentence waits while a bracket is open

    def feed(self, delta):
        self.raw += delta
        self.text = normalise_citations(self.raw)
        return self._complete(final=False)

    def flush(self):
        return self._complete(final=True)

    def _complete(self, final):
        out = []
        base = self.sent_upto
        spans = sentence_spans(self.text[base:])
        for i, (start, end) in enumerate(spans):
            start, end = base + start, base + end
            if not final and (i == len(spans) - 1 or not NEXT_STARTED.match(self.text, end)):
                break
            starts_line = start == 0 or "\n" in self.text[self.sent_upto:start] or self.text[start - 1] == "\n"
            out.append((self.text[start:end], starts_line))
            self.sent_upto = end
        return out


def stream_answer(llm, model, question, hits, matter_id, variant=Variant()) -> Iterator[object]:
    """Yields Sentence, Flag and RemovedSentence events as the model writes, then a Partial if the model
    stopped with NOT_FOUND after some sentences, then one Done.

    `hits` are the sources from search (retrieval.search), already restricted to the matter.
    """
    warnings = source_warnings(hits)
    if not hits:
        yield from _not_found(question, ())
        yield Done(False, [], warnings, [])
        return
    redacted = redactions(hits)
    for r in redacted:
        log.warning("Redacted text addressed to AI systems before it reached the model: matter %r, document %d "
                    "(%s), pages %d-%d, source [%d], %d characters, phrases %s",
                    matter_id, r.document_id, r.title, r.page_start, r.page_end, r.number, len(r.passage), r.phrases)
    passages = [(r, _runs(r.passage)) for r in redacted]
    sent, removed, cited, dropped_citations, seen = 0, [], {}, [], []
    stopped = False

    def check(raw, starts_line, last=False):
        """The events for one complete sentence, in order. Sets `stopped` on a NOT_FOUND reply.

        `last`: the reply's final sentence, which is dropped if it's the start of an earlier one cut off by
        the token limit, as in answer.remove_repeated_sentences."""
        nonlocal sent, stopped
        text = normalise_citations(raw.strip())
        dropped_citations.extend(int(n) for m in NUMBER_RUN.finditer(text) for n in re.findall(r"\d+", m.group()))
        text = NUMBER_RUN.sub("", text).strip()
        if NOT_FOUND_REPLY.search(text):
            stopped = True  # the model said the sources don't answer: nothing after it is sent
            return
        if not CITATION.sub("", text).strip(" ."):
            return  # only citation markers: says nothing a user can rely on
        key = tuple(words(CITATION.sub(" ", text)))
        if key in seen or (last and len(key) >= 3 and any(k[:len(key)] == key for k in seen)):
            return  # a repeat of an earlier sentence (a model stuck in a loop)
        seen.append(key)
        runs = _runs(CITATION.sub(" ", text))
        source = next((r for r, passage_runs in passages if runs & passage_runs), None)
        if source:  # the copy check: this sentence is never sent
            removed.append(source)
            log.warning("Removed a sentence of the answer that copies text addressed to AI systems: matter %r, "
                        "document %d (%s), pages %d-%d, source [%d]: %r", matter_id, source.document_id,
                        source.title, source.page_start, source.page_end, source.number, text)
            yield RemovedSentence(source.number, source.document_id, source.title, source.page_start,
                                  source.page_end, text)
            return
        numbers = list(dict.fromkeys(int(n) for n in CITATION.findall(text)))
        invalid = [n for n in numbers if not 1 <= n <= len(hits)]
        if invalid:
            dropped_citations.extend(invalid)
            text = CITATION.sub(lambda m: "" if int(m.group(1)) in invalid else m.group(0), text)
            text = re.sub(r" +([.,;:])", r"\1", text).strip()
        numbers = [n for n in numbers if n not in invalid]
        citations = [Citation(n, hits[n - 1].document_id, hits[n - 1].title, hits[n - 1].heading,
                              hits[n - 1].page_start, hits[n - 1].page_end) for n in numbers]
        for c in citations:
            cited.setdefault(c.number, c)
        checked = numbers or list(range(1, len(hits) + 1))
        problems = grounding.check(text, [source_text(hits[n - 1]) for n in checked], question)
        yield Sentence(sent, text, citations, starts_line)
        for p in problems:
            log.warning("Answer states a value its sources don't support: matter %r, sources %s, %s: %r",
                        matter_id, checked, p.reason, text)
            yield Flag(sent, p.value, p.reason)
        sent += 1

    buffer = SentenceBuffer()
    stream = llm.chat.completions.create(
        model=model, messages=build_messages(question, hits, variant), temperature=0, max_tokens=MAX_ANSWER_TOKENS,
        stream=True,
        **({"extra_body": {"repetition_penalty": variant.repetition_penalty}}
           if variant.repetition_penalty is not None else {}))
    for chunk in stream:
        delta = chunk.choices[0].delta.content if chunk.choices else None
        for raw, starts_line in buffer.feed(delta or ""):
            yield from check(raw, starts_line)
            if stopped:
                break
        if stopped:
            break
    if not stopped:
        rest = buffer.flush()
        for i, (raw, starts_line) in enumerate(rest):
            yield from check(raw, starts_line, last=i == len(rest) - 1)
            if stopped:
                break
    close = getattr(stream, "close", None)
    if close:
        close()  # stop generating: a stopped answer doesn't need the rest

    found = sent > 0
    if found and stopped:
        log.warning("The model said NOT_FOUND after %s sentences: matter %r, a partial answer", sent, matter_id)
        yield Partial(sent)
    closest = ()
    if not found and removed:
        yield Sentence(0, WITHHELD_MESSAGE, [], True)
    elif not found:
        closest = closest_pages(hits)
        yield from _not_found(question, closest)
    elif stopped:  # partial: the pages it might go on to, other than those already cited
        closest = closest_pages(hits, exclude=set(cited))
    yield Done(found, list(cited.values()) if found else [], warnings, list(dict.fromkeys(dropped_citations)),
               closest)


def _not_found(question, closest):
    """The not-found reply as sentences: the first starts a line, the rest follow it (#119)."""
    for i, text in enumerate(not_found_sentences(question, closest)):
        yield Sentence(i, text, [], i == 0)
