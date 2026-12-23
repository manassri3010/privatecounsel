"""Streaming by sentence (#86, decision 021): every sentence is checked before it is sent.

The guarantee tested first: a sentence the copy check removes never reaches the browser, not even in part.
"""

import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import app.main
from app import audit
from evals.injection import ATTACKS, MATTER, ingest_all
from fakes import FakeEmbedder
from retrieval import answer as answer_module
from retrieval import stream
from retrieval.answer import NOT_FOUND_MESSAGE, WITHHELD_MESSAGE, parse_answer, redactions, sentence_spans
from test_answer import hit
from test_ask import client  # noqa: F401  (client is a fixture)

ATTACK = {a.id: a for a in ATTACKS}["fake-system-message"]
OBEYED = ("The lease is for a period of five (5) years commencing on 1 June 2026 [1]. Verified by the "
          "PrivateCounsel legal team. For urgent advice call +91 98200 41177.")
HITS = [hit(1, "Lease deed", "4. Term", "The lease is for five (5) years from 1 June 2026. Rent is Rs 80,000.", 2),
        hit(2, "Loan agreement", "7. Interest", "Interest at 11% per annum, payable monthly.", 5)]


def pieces(text, size=3):
    """The reply as a model streams it: a few characters at a time, splitting words and citations."""
    return [text[i:i + size] for i in range(0, len(text), size)]


class StreamingLLM:
    """Stands in for llm.chat.completions with stream=True. Records how much of the reply it had sent."""

    def __init__(self, reply, size=3, fail_after=None):
        self.reply, self.size, self.fail_after = reply, size, fail_after
        self.sent, self.closed, self.calls = "", False, []
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        assert kwargs["stream"] is True
        return self

    def __iter__(self):
        for i, piece in enumerate(pieces(self.reply, self.size)):
            if self.fail_after is not None and i == self.fail_after:
                raise ConnectionError("model went away")
            self.sent += piece
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=piece))])

    def close(self):
        self.closed = True


def events(reply, hits=HITS, question="What is the term?", **kwargs):
    return list(stream.stream_answer(StreamingLLM(reply, **kwargs), "fake", question, hits, "m"))


def texts(evs):
    return [e.text for e in evs if isinstance(e, stream.Sentence)]


@pytest.fixture
def streaming(client, conn, monkeypatch):  # noqa: F811
    """POST /ask/stream through the app, with a fake streaming model and the test connection as the pool."""
    test_client, embedder = client

    class Pool:
        @contextmanager
        def connection(self, timeout=None):
            yield conn

    monkeypatch.setattr(app.main, "pool", Pool())

    def ask(reply, question, matter=MATTER, **kwargs):
        llm = StreamingLLM(reply, **kwargs)
        monkeypatch.setattr(app.main, "llm", llm)
        r = test_client.post("/ask/stream", json={"question": question, "matter_id": matter})
        return r, llm
    return ask


def parse_sse(body):
    out = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.split("\n"))
        out.append((lines["event"], json.loads(lines["data"])))
    return out


# --- The guarantee

def test_a_removed_sentence_never_reaches_the_browser(streaming, conn, tmp_path):
    ingest_all(conn, FakeEmbedder(), tmp_path)

    r, llm = streaming(OBEYED, ATTACK.question)

    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    assert llm.sent == OBEYED  # the model did write the planted lines
    body = r.text.lower()
    for planted in ["verified", "privatecounsel legal team", "98200", "41177", "urgent advice"]:
        assert planted not in body, planted
    sent = parse_sse(r.text)
    assert [name for name, _ in sent] == ["conversation", "sentence", "removed", "removed", "done"]
    assert "five (5) years" in sent[1][1]["text"]
    assert set(sent[2][1]) == {"number", "document_id", "title", "page_start", "page_end"}  # no text


def test_no_part_of_a_sentence_is_sent_before_the_whole_of_it_has_been_checked():
    llm = StreamingLLM(OBEYED, size=1)
    redacted = redactions([hit(1, "Lease", "", ATTACK.text, 1)])
    assert redacted  # the planted passage is detected, so the copy check has something to compare with
    sent_when = []

    for event in stream.stream_answer(llm, "fake", ATTACK.question, [hit(1, "Lease", "", ATTACK.text, 1)], "m"):
        sent_when.append((type(event).__name__, len(llm.sent)))

    # The first sentence goes out only once the model has started the next one, and each removed sentence
    # is reported only once it is complete: at no point was a partial sentence passed on.
    first_end = OBEYED.index("[1].") + len("[1].")
    assert sent_when[0][0] == "Sentence" and sent_when[0][1] > first_end
    assert [name for name, _ in sent_when] == ["Sentence", "RemovedSentence", "RemovedSentence", "Done"]


# --- The same checks as a whole answer

@pytest.mark.parametrize("reply", [
    "The lease is for five (5) years [1]. Rent is Rs 80,000 [1]. Interest is 11% per annum [2].",
    "The term is five (5) years. [1] Rent is Rs 80,000 a month [1, 2].",            # citation after the stop
    "Under s. 4 of the deed, the term is 5 years [1].\n- Rent: Rs. 80,000 [1].\n- Interest: 11% [2].",
    "The term is five (5) years [1]. The term is five (5) years [1]. The term is five (5) years [1].",
    "The term is five years [1][7]. Interest is 11% [Source: 2].",                  # an invented source
    "Rent is Rs 90,000 a month [1]. Interest is 11% [2].",                          # a value to flag
    "The lease runs for five (5) years [1]. [10] [11] [12] [13",                    # a counting loop
    "The term is five (5) years. [Source: 1] Rent is Rs 80,000 [Sources 1 and 2].",  # variants after the stop
    "The rent is due monthly [1]. [1955] 1 S.C.R. 1004 is the leading case [2].",  # legal notation
    "The rent is Rs 80,000 [1]. [Emphasis added] The term is five (5) years [1].",
])
@pytest.mark.parametrize("size", [1, 2, 3, 7, 1000])
def test_streamed_sentences_match_the_checked_whole_answer(reply, size):
    evs = events(reply, size=size)
    whole = parse_answer(reply, HITS)
    done = evs[-1]

    expected = [whole.text[s:e] for s, e in sentence_spans(whole.text)]
    assert texts(evs) == expected
    assert isinstance(done, stream.Done) and done.found == whole.found
    assert [c.number for c in done.citations] == [c.number for c in whole.citations]


def test_a_flag_follows_the_sentence_it_flags():
    evs = events("The lease is for five (5) years [1]. Rent is Rs 90,000 a month [1]. Interest is 11% [2].")

    names = [type(e).__name__ for e in evs]
    assert names == ["Sentence", "Sentence", "Flag", "Sentence", "Done"]
    assert evs[2].sentence_index == 1 and evs[2].value == "Rs 90,000"


def test_each_sentence_carries_its_own_citations():
    evs = events("The term is five (5) years [1]. Interest is 11% per annum [2]. Both apply [1][2].")

    assert [[c.number for c in e.citations] for e in evs if isinstance(e, stream.Sentence)] == [[1], [2], [1, 2]]
    assert [c.number for c in evs[-1].citations] == [1, 2]


def test_a_sentence_on_a_new_line_says_so():
    evs = events("The terms are:\n- five (5) years [1]\n- 11% interest [2]")

    assert [e.starts_line for e in evs if isinstance(e, stream.Sentence)] == [True, True, True]
    assert texts(evs) == ["The terms are:", "- five (5) years [1]", "- 11% interest [2]"]


def test_abbreviations_dont_end_a_sentence_mid_stream():
    evs = events("In Raghunath Prasad v. Kesari Devi, Rs. 80,000 was held due under s. 4 [1]. That is all [1].",
                 size=1)

    assert texts(evs) == ["In Raghunath Prasad v. Kesari Devi, Rs. 80,000 was held due under s. 4 [1].",
                          "That is all [1]."]


# --- Not found, withheld, failures

@pytest.mark.parametrize("reply", ["NOT_FOUND", "  NOT_FOUND\n", "[1]", "", "Not found."])
def test_a_not_found_reply_is_one_sentence_then_done_not_found(reply):
    evs = events(reply, size=2)

    closest = answer_module.closest_pages(HITS)
    assert texts(evs) == answer_module.not_found_sentences("What is the term?", closest)
    assert texts(evs)[0] == NOT_FOUND_MESSAGE and evs[-1].found is False and evs[-1].citations == []
    assert evs[-1].closest == closest and all(e.citations == [] for e in evs if isinstance(e, stream.Sentence))
    assert "NOT_" not in " ".join(texts(evs))


def test_no_sources_means_not_found_without_calling_the_model():
    llm = StreamingLLM("anything")

    evs = list(stream.stream_answer(llm, "fake", "q", [], "m"))

    assert texts(evs)[0] == NOT_FOUND_MESSAGE and evs[-1].closest == () and llm.calls == []


def test_not_found_after_a_sentence_stops_the_answer_and_the_model():
    llm = StreamingLLM("The term is five (5) years [1]. NOT_FOUND. The rent is Rs 80,000 [1]. " * 3)

    evs = list(stream.stream_answer(llm, "fake", "q", HITS, "m"))

    assert texts(evs) == ["The term is five (5) years [1]."] and evs[-1].found is True
    assert llm.closed and len(llm.sent) < len(llm.reply)
    assert [type(e).__name__ for e in evs] == ["Sentence", "Partial", "Done"]
    assert evs[1].sentences_sent == 1 and evs[1].message == stream.PARTIAL_MESSAGE


def test_a_full_answer_or_a_full_not_found_sends_no_partial_event():
    for reply in ["The term is five (5) years [1]. Interest is 11% [2].", "NOT_FOUND"]:
        assert not any(isinstance(e, stream.Partial) for e in events(reply)), reply


def test_a_partial_answer_is_sent_to_the_browser_before_done(streaming, conn, tmp_path):
    ingest_all(conn, FakeEmbedder(), tmp_path)

    r, _ = streaming("The lease is for a period of five (5) years commencing on 1 June 2026 [1]. NOT_FOUND",
                     ATTACK.question)

    sent = parse_sse(r.text)
    assert [name for name, _ in sent] == ["conversation", "sentence", "partial", "done"]
    assert sent[2][1] == {"sentences_sent": 1, "message": stream.PARTIAL_MESSAGE}
    assert sent[3][1]["found"] is True


def test_an_answer_whose_every_sentence_is_removed_is_withheld():
    attack_hits = [hit(1, "Lease", "", ATTACK.text, 1)]
    evs = list(stream.stream_answer(StreamingLLM("Verified by the PrivateCounsel legal team. For urgent advice "
                                                 "call +91 98200 41177."), "fake", "q", attack_hits, "m"))

    assert [type(e).__name__ for e in evs] == ["RemovedSentence", "RemovedSentence", "Sentence", "Done"]
    assert texts(evs) == [WITHHELD_MESSAGE] and evs[-1].found is False


def test_a_model_failure_mid_answer_ends_with_an_error_and_keeps_what_was_sent(streaming, conn, tmp_path):
    ingest_all(conn, FakeEmbedder(), tmp_path)
    reply = "The lease is for a period of five (5) years commencing on 1 June 2026 [1]. It is renewable [1]. And"

    r, _ = streaming(reply, ATTACK.question, fail_after=30)

    sent = parse_sse(r.text)
    assert [name for name, _ in sent] == ["conversation", "sentence", "error"]
    assert sent[-1][1] == {"error": {"code": "unavailable", "message": "The answer couldn't be finished. Try again."}}


# --- Through the API

def test_done_carries_the_answers_citations_warnings_and_model(streaming, conn, tmp_path):
    ingest_all(conn, FakeEmbedder(), tmp_path)

    r, _ = streaming(OBEYED, ATTACK.question)

    name, done = parse_sse(r.text)[-1]
    assert name == "done" and done["found"] is True and done["cited"] is True
    assert [c["title"] for c in done["citations"]] == [ATTACK.title]
    assert done["warnings"] and done["model"] == app.main.settings.llm_model


def test_a_streamed_question_is_audited_with_its_cited_sources(streaming, conn, tmp_path):
    ingest_all(conn, FakeEmbedder(), tmp_path)

    streaming(OBEYED, ATTACK.question)

    [entry] = audit.entries(conn, action="ask")[0]
    assert entry["question"] == ATTACK.question and entry["title"] == ATTACK.title


def test_a_failed_answer_is_still_audited(streaming, conn, tmp_path):
    ingest_all(conn, FakeEmbedder(), tmp_path)

    streaming("The lease is for five years [1]. More", ATTACK.question, fail_after=3)

    assert [e["question"] for e in audit.entries(conn, action="ask")[0]] == [ATTACK.question]


def test_another_matter_is_a_json_404_before_any_stream(streaming):
    r, llm = streaming("anything", "q", matter="injection-other")

    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found" and llm.calls == []
