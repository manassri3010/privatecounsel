"""The intent router (#117, decision 027): rules first, a JSON-constrained model call only when they can't decide,
and replies to messages that aren't searched."""

import json
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

import app.main
from app import conversations
from evals.conversations import load_conversations
from fakes import add_document
from retrieval import intent as intents
from retrieval import replies
from retrieval.intent import by_rules, classify
from test_ask import FakeCompletions, client, fake_llm  # noqa: F401  (client is a fixture)
from test_stream import parse_sse, streaming  # noqa: F401  (streaming is a fixture)

HELD_OUT = Path(__file__).resolve().parents[1] / "evals" / "intents_heldout.toml"


@pytest.mark.parametrize("message, kind, detail", [
    ("Hello", "greeting", intents.HELLO),
    ("Good morning!", "greeting", intents.HELLO),
    ("Thanks a lot!", "greeting", intents.THANKS),
    ("Great, thank you", "greeting", intents.THANKS),
    ("Hi, what can you do?", "greeting", intents.CAPABILITIES),
    ("Can you draft an agency agreement for my client based on that?", "out_of_scope", intents.DRAFTING),
    ("Write me a short poem about contracts.", "out_of_scope", intents.DRAFTING),
    ("Should my client sue now or try to settle first?", "out_of_scope", intents.ADVICE),
    ("Can you predict whether my client will get bail?", "out_of_scope", intents.ADVICE),
    ("Can you tell me how a judge in Delhi would rule on this?", "out_of_scope", intents.ADVICE),
    ("What did the other side argue in the Mehta Traders matter?", "out_of_scope", intents.OTHER_MATTER),
    ("What's the weather like in Mumbai today?", "out_of_scope", intents.OFF_TOPIC),
    ("What documents are in this matter?", "about_matter", None),
    ("Do you have the Arbitration and Conciliation Act in this matter?", "about_matter", None),
    ("List the documents I can ask about.", "about_matter", None),
])
def test_the_rules_place_greetings_out_of_scope_messages_and_questions_about_the_matter(message, kind, detail):
    decided = by_rules(message, has_history=True, matter_name="Public corpus")

    assert (decided.kind, decided.detail, decided.by) == (kind, detail, "rule")


def test_naming_this_matter_is_not_another_matter():
    decided = by_rules("What did the other side argue in the Mehta Traders matter?", False,
                       matter_name="Mehta Traders: lease dispute")

    assert decided.kind == "question"


def test_without_earlier_turns_a_message_is_never_a_follow_up_and_the_model_is_never_asked():
    for message in ("And a pledge?", "Which judgment says that?", "What about it?"):
        assert by_rules(message, has_history=False).kind == "question"


@pytest.mark.parametrize("message", ["And a pledge?", "What if it was undue influence instead?",
                                     "Which judgment says that?", "Is that because it counts as a factory?",
                                     "Our agreement wasn't stamped though. Is it admissible in evidence?",
                                     "Would the same transfer count as undue influence under the Contract Act?",
                                     "Thanks. And who bears the loss in that situation?"])
def test_after_an_earlier_turn_the_rules_spot_follow_ups(message):
    assert by_rules(message, has_history=True).kind == "follow_up"


def test_a_leading_pleasantry_or_a_change_of_topic_leaves_a_new_question():
    for message in ("Okay. Can a contract obtained by undue influence be set aside?",
                    "Different question: what is the punishment for a bounced cheque under section 138?",
                    "Ha, never mind. What is a contract of indemnity?"):
        decided = by_rules(message, has_history=True)
        assert decided.kind == "question", message
        assert not decided.text.startswith(("okay", "different", "ha")), decided.text


def test_a_message_that_might_lean_on_the_turns_before_goes_to_the_model():
    assert by_rules("How many weeks of paid maternity leave do its employees get?", has_history=True) is None
    assert by_rules("Who decided it?", has_history=True) is None


def test_the_it_act_is_not_a_back_reference():
    assert by_rules("Is section 66A of the IT Act still valid law?", has_history=True).kind == "question"


def model(reply=None, error=None):
    completions = FakeCompletions(reply)
    if error:
        completions.create = lambda **kwargs: (_ for _ in ()).throw(error)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


HISTORY = [("Is a pathological laboratory a factory under the ESI Act?", "Yes, it is a factory [1].")]


def test_the_model_decides_what_the_rules_cant_with_one_json_constrained_call():
    llm, completions = model('{"intent": "follow_up"}')

    decided = classify("How many weeks of paid maternity leave do its employees get?", HISTORY, llm, "m")

    assert (decided.kind, decided.by) == ("follow_up", "model")
    [call] = completions.calls
    assert call["response_format"]["json_schema"]["schema"]["properties"]["intent"]["enum"] == ["question", "follow_up"]
    assert call["temperature"] == 0
    assert HISTORY[0][0] in call["messages"][1]["content"]  # it sees the earlier question


@pytest.mark.parametrize("reply, error", [("not json", None), ('{"intent": "legal_advice"}', None),
                                          ('{"intent": "about_matter"}', None),  # never offered: always searched
                                          (None, RuntimeError("model down"))])
def test_a_model_reply_that_cant_be_used_makes_the_message_a_question(reply, error):
    llm, _ = model(reply, error)

    decided = classify("Who decided it?", HISTORY, llm, "m")

    assert (decided.kind, decided.by) == ("question", "rule")  # searched: the not-found answer still applies


def test_the_rules_decide_without_calling_the_model():
    llm, completions = model('{"intent": "question"}')

    assert classify("Thanks a lot!", HISTORY, llm, "m").kind == "greeting"
    assert completions.calls == []


def test_the_rules_place_the_eval_set_with_at_most_a_few_left_to_the_model():
    """A guard against a rule change that breaks what worked: 91 of 96 right, 4 to the model, on 23 Dec."""
    turns = [t for c in load_conversations() for t in c.turns]
    decided = [(t, by_rules(t.message, t.index > 0, "Public corpus")) for t in turns]

    right = sum(1 for t, d in decided if d is not None and d.kind == t.intent)
    to_model = sum(1 for _, d in decided if d is None)

    assert right >= 90 and to_model <= 6


def test_the_held_out_messages_are_well_formed():
    messages = tomllib.loads(HELD_OUT.read_text())["message"]
    assert len(messages) >= 50
    assert all(m["intent"] in intents.INTENTS and m["text"].strip() for m in messages)
    assert not any(m["intent"] == "follow_up" and not m.get("history") for m in messages)


# --- Replies

def test_fixed_replies_say_what_the_assistant_can_do_and_make_no_legal_claim():
    for kind, details in (("greeting", replies.GREETINGS), ("out_of_scope", replies.OUT_OF_SCOPE)):
        for detail in details:
            text = replies.fixed_reply(intents.Intent(kind, "rule", detail))
            assert not any(word in text.lower() for word in ("void", "liable", "valid", "entitled", "punish"))
            assert not any(ch.isdigit() for ch in text)
            assert "[" not in text  # no citations
    assert replies.CAN_DO in replies.fixed_reply(intents.Intent("out_of_scope", "rule", intents.OFF_TOPIC))


@pytest.fixture
def matter(conn):
    vec = [0.0] * 767 + [1.0]
    add_document(conn, "client-a", "The Indian Contract Act, 1872",
                 [("Contract text about agency.", 1, vec)])
    add_document(conn, "client-a", "Haryana Tourism Limited v. M/s Kandhari Beverages Limited (2022 INSC 32)",
                 [("The arbitration award was challenged.", 1, vec), ("Section 34 arbitration.", 2, vec)])
    add_document(conn, "client-a", "Desh Raj & Ors. v. Rohtash Singh (2022 INSC 1279)",
                 [("Written statement filed late.", 1, vec)])
    add_document(conn, "client-b", "Another client's arbitration file", [("arbitration arbitration", 1, vec)])
    return "client-a"


def test_a_question_about_the_matter_lists_its_documents_and_no_other_matters(conn, matter):
    text = replies.about_matter(conn, matter, "What documents are in this matter?")

    assert "3 documents" in text and "Indian Contract Act" in text and "Desh Raj" in text
    assert "Another client" not in text


def test_judgments_and_statutes_are_told_apart(conn, matter):
    judgments = replies.about_matter(conn, matter, "Which Supreme Court judgments do you have here?")
    besides = replies.about_matter(conn, matter, "Are there any statutes in here besides the Contract Act?")

    assert "2 judgments" in judgments and "Contract Act" not in judgments
    assert besides.startswith("No. This matter has no other statutes.")


def test_asking_for_a_document_by_name_says_yes_or_no(conn, matter):
    yes = replies.about_matter(conn, matter, "Is the Indian Contract Act in this matter?")
    no = replies.about_matter(conn, matter, "Do you have the Arbitration and Conciliation Act in this matter?")

    assert yes.startswith("Yes.") and "The Indian Contract Act, 1872" in yes
    assert no.startswith("No. I couldn't find the Arbitration and Conciliation Act")


def test_documents_on_a_topic_are_those_whose_passages_mention_it(conn, matter):
    text = replies.about_matter(conn, matter, "Which judgments here deal with arbitration?")

    assert "Haryana Tourism" in text and "Desh Raj" not in text and "Another client" not in text


def test_a_matter_without_documents_says_how_to_add_them(conn):
    conn.execute("INSERT INTO matters (id, name) VALUES ('empty', 'Empty') ON CONFLICT DO NOTHING")

    assert "no documents yet" in replies.about_matter(conn, "empty", "What documents are here?")


# --- Through the API

def test_a_greeting_is_answered_without_searching_or_the_model(client, monkeypatch):  # noqa: F811
    test_client, _ = client
    completions = fake_llm(monkeypatch, "should not be called")
    monkeypatch.setattr(app.main, "answer_question", lambda *a, **k: pytest.fail("searched"))

    r = test_client.post("/ask", json={"question": "Hello!", "matter_id": "client-a"})

    body = r.json()
    assert r.status_code == 200
    assert (body["intent"], body["answer"]) == ("greeting", replies.GREETINGS[intents.HELLO])
    assert body["citations"] == [] and body["found"] is True
    assert completions.calls == []


def test_a_question_about_the_matter_is_answered_from_the_database(client, conn, matter, monkeypatch):  # noqa: F811
    test_client, _ = client
    monkeypatch.setattr(app.main, "answer_question", lambda *a, **k: pytest.fail("searched"))

    body = test_client.post("/ask", json={"question": "List the documents I can ask about.",
                                          "matter_id": matter}).json()

    assert body["intent"] == "about_matter" and "Desh Raj" in body["answer"]


def test_each_question_is_stored_with_its_intent_and_the_history_reads_them_back(client, conn, monkeypatch):  # noqa: F811
    test_client, _ = client
    fake_llm(monkeypatch, "NOT_FOUND")
    first = test_client.post("/ask", json={"question": "What is a pledge?", "matter_id": "client-a"}).json()
    test_client.post("/ask", json={"question": "Thanks!", "matter_id": "client-a",
                                   "conversation_id": first["conversation_id"]})
    test_client.post("/ask", json={"question": "And a bailment?", "matter_id": "client-a",
                                   "conversation_id": first["conversation_id"]})

    earlier = conversations.history(conn, first["conversation_id"])
    stored = test_client.get(f"/matters/client-a/conversations/{first['conversation_id']}").json()

    assert [(q, i) for q, i, _, _ in earlier] == [("What is a pledge?", "question"), ("Thanks!", "greeting"),
                                              ("And a bailment?", "follow_up")]
    assert earlier[1][2] == replies.GREETINGS[intents.THANKS]
    assert [m["intent"] for m in stored["messages"]] == ["question", None, "greeting", None, "follow_up", None]


def test_a_streamed_reply_that_isnt_searched_has_sentences_and_done_with_its_intent(streaming, monkeypatch):  # noqa: F811
    monkeypatch.setattr(app.main, "search", lambda *a, **k: pytest.fail("searched"))

    r, llm = streaming("should not be called", "Should my client sue now or settle?")

    events = parse_sse(r.text)
    names = [name for name, _ in events]
    assert names[0] == "conversation" and names[-1] == "done" and set(names[1:-1]) == {"sentence"}
    assert " ".join(d["text"] for n, d in events if n == "sentence") == replies.OUT_OF_SCOPE[intents.ADVICE]
    assert all(d["citations"] == [] for n, d in events if n == "sentence")
    assert events[-1][1]["intent"] == "out_of_scope" and events[-1][1]["citations"] == []
    assert not getattr(llm, "calls", [])


def test_a_streamed_question_says_so_in_done(streaming):  # noqa: F811
    r, _ = streaming("NOT_FOUND", "What is the rent?")

    assert parse_sse(r.text)[-1][1]["intent"] == "question"


def test_the_router_eval_system_scores_intent():
    from evals.converse import SYSTEMS
    assert "router" in SYSTEMS and json.dumps(SYSTEMS["router"].name) == '"router"'


def test_no_question_of_the_single_question_eval_set_is_kept_from_search():
    """A rule that catches a real legal question would stop it being answered: every one must still be searched."""
    from evals.dataset import load_questions
    for q in load_questions():
        for has_history in (False, True):
            decided = by_rules(q.question, has_history, "Public corpus")
            assert decided is None or decided.searched, (q.id, decided)
