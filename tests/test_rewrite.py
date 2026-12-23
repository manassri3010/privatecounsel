"""Follow-ups rewritten into standalone questions before search (#118, decision 028)."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app.main
import retrieval.answer
from app import conversations
from evals.injection import MATTER
from fakes import add_document
from retrieval import rewrite
from test_ask import FakeCompletions, client  # noqa: F401  (client is a fixture)
from test_stream import parse_sse, streaming  # noqa: F401  (streaming is a fixture)

HISTORY = [("What is a bailment under the Contract Act?", "A bailment is the delivery of goods [1][2].")]


def model(reply=None, error=None):
    completions = FakeCompletions(reply)
    if error:
        completions.create = lambda **kwargs: (_ for _ in ()).throw(error)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


def test_a_follow_up_is_rewritten_from_the_earlier_turns_in_one_json_constrained_call():
    llm, completions = model('{"question": "What is a pledge under the Contract Act?"}')

    question, rewritten = rewrite.standalone(llm, "m", "And a pledge?", HISTORY)

    assert (question, rewritten) == ("What is a pledge under the Contract Act?", True)
    [call] = completions.calls
    assert call["response_format"]["json_schema"]["schema"]["required"] == ["question"]
    assert call["temperature"] == 0
    prompt = call["messages"][1]["content"]
    assert "Earlier question: What is a bailment under the Contract Act?" in prompt
    assert "[1]" not in prompt  # citation numbers mean nothing without their sources
    assert prompt.endswith("NEW message: And a pledge?")


def test_only_the_last_few_turns_are_given_and_long_answers_are_cut():
    history = [(f"Question {i}?", "x" * 2000) for i in range(10)]
    llm, completions = model('{"question": "What is a pledge?"}')

    rewrite.standalone(llm, "m", "And a pledge?", history)

    prompt = completions.calls[0]["messages"][1]["content"]
    assert "Question 6?" not in prompt and "Question 7?" in prompt
    assert "x" * (rewrite.ANSWER_CHARS + 1) not in prompt


def test_without_earlier_turns_the_message_is_searched_as_written_without_a_call():
    llm, completions = model('{"question": "anything"}')

    assert rewrite.standalone(llm, "m", "And a pledge?", []) == ("And a pledge?", False)
    assert completions.calls == []


@pytest.mark.parametrize("reply, error", [
    ("not json", None), ('{"question": ""}', None), ('{"question": "pledge"}', None),
    (json.dumps({"question": "What " * 200}), None), ('{"q": "What is a pledge?"}', None),
    (None, RuntimeError("model down"))])
def test_a_rewrite_that_cant_be_used_leaves_the_message_as_written(reply, error):
    llm, _ = model(reply, error)

    assert rewrite.standalone(llm, "m", "And a pledge?", HISTORY) == ("And a pledge?", False)


def test_a_rewrite_identical_to_the_message_isnt_reported_as_a_rewrite():
    llm, _ = model('{"question": "Is that  valid under the Contract Act?"}')

    assert rewrite.standalone(llm, "m", "Is that valid under the Contract Act?", HISTORY)[1] is False


# --- Through the API

class RoutingLLM:
    """A fake model: the rewrite call (JSON-constrained) gets `rewrites` in turn, an answer call gets `answer`."""

    def __init__(self, rewrites, answer):
        self.rewrites, self.answer, self.calls = list(rewrites), answer, []
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if "response_format" in kwargs:
            content = json.dumps({"question": self.rewrites.pop(0)})
        else:
            content = self.answer
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


@pytest.fixture
def ask(client, monkeypatch):  # noqa: F811
    test_client, embedder = client

    def ask(question, conversation_id=None, llm=None):
        if llm is not None:
            monkeypatch.setattr(app.main, "llm", llm)
        return test_client.post("/ask", json={"question": question, "matter_id": "client-a",
                                              "conversation_id": conversation_id}).json()
    return ask, embedder


def test_a_follow_up_is_searched_and_answered_as_its_rewrite_which_is_returned_and_stored(ask, conn, monkeypatch):
    ask, embedder = ask
    pledge = "What is a pledge under the Contract Act?"
    add_document(conn, "client-a", "The Indian Contract Act, 1872",
                 [("172. The bailment of goods as security for payment of a debt is called pledge.", 40,
                   embedder.embed_query(pledge))])
    searched = []
    real_search = retrieval.answer.search
    monkeypatch.setattr(retrieval.answer, "search", lambda conn, emb, q, *a, **k: searched.append(q) or
                        real_search(conn, emb, q, *a, **k))
    llm = RoutingLLM([pledge], "A pledge is a bailment of goods as security for a debt [1].")

    first = ask("What is a bailment?", llm=llm)
    second = ask("And a pledge?", first["conversation_id"])

    assert searched == ["What is a bailment?", pledge]
    assert (second["intent"], second["searched_for"]) == ("follow_up", pledge)
    assert second["citations"][0]["page_start"] == 40
    answer_prompt = [c for c in llm.calls if "response_format" not in c][-1]["messages"][-1]["content"]
    assert pledge in answer_prompt  # the answering model is asked the standalone question
    [(_, _, _, _), (_, intent, _, stored)] = conversations.history(conn, first["conversation_id"])
    assert (intent, stored) == ("follow_up", pledge)


def test_a_chain_of_follow_ups_keeps_its_subject_through_the_earlier_rewrite(ask):
    ask, _ = ask
    llm = RoutingLLM(["What is a pledge under the Contract Act?", "Who is the pawnor in a pledge?"], "NOT_FOUND")

    first = ask("What is a bailment under the Contract Act?", llm=llm)
    ask("And a pledge?", first["conversation_id"])
    ask("And who gives it?", first["conversation_id"])

    last_rewrite = [c for c in llm.calls if "response_format" in c][-1]["messages"][1]["content"]
    assert "Earlier question: What is a pledge under the Contract Act?" in last_rewrite  # not "And a pledge?"


def test_greetings_between_turns_are_left_out_of_the_rewrite(ask):
    ask, _ = ask
    llm = RoutingLLM(["What is a pledge?"], "NOT_FOUND")

    first = ask("What is a bailment?", llm=llm)
    ask("Thanks!", first["conversation_id"])
    ask("And a pledge?", first["conversation_id"])

    prompt = [c for c in llm.calls if "response_format" in c][-1]["messages"][1]["content"]
    assert "Thanks" not in prompt and "What is a bailment?" in prompt


def test_a_question_that_isnt_a_follow_up_is_never_rewritten(ask):
    ask, _ = ask
    llm = RoutingLLM([], "NOT_FOUND")

    first = ask("What is a bailment?", llm=llm)
    second = ask("Is a wagering agreement void under the Contract Act?", first["conversation_id"])

    assert second["searched_for"] is None
    assert not any("response_format" in c for c in llm.calls)


def test_the_stream_says_what_was_searched_before_any_sentence(streaming, conn, monkeypatch):  # noqa: F811
    first, _ = streaming("NOT_FOUND", "What is a bailment?")
    conversation_id = parse_sse(first.text)[0][1]["conversation_id"]
    monkeypatch.setattr(app.main.rewrite, "standalone", lambda *a: ("What is a pledge?", True))

    r = TestClient(app.main.app).post("/ask/stream", json={"question": "And a pledge?", "matter_id": MATTER,
                                                          "conversation_id": conversation_id})

    events = parse_sse(r.text)
    assert [name for name, _ in events][:2] == ["conversation", "searched"]
    assert events[1][1] == {"question": "What is a pledge?"}


def test_the_export_shows_what_a_follow_up_was_searched_as(ask, client):  # noqa: F811
    ask, _ = ask
    test_client, _ = client
    llm = RoutingLLM(["What is a pledge under the Contract Act?"], "NOT_FOUND")
    first = ask("What is a bailment?", llm=llm)
    ask("And a pledge?", first["conversation_id"])

    markdown = test_client.get(f"/matters/client-a/conversations/{first['conversation_id']}/export").text

    assert "**Question:** And a pledge?\n\n_Searched for: What is a pledge under the Contract Act?_" in markdown
