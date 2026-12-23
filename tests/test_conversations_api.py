"""Conversations (#116, decision 025): stored per user and per matter, readable and deletable only by their owner,
exported with an audit entry, and purged after CONVERSATION_RETENTION_DAYS without a message."""

from contextlib import contextmanager

import pytest

import app.main
from app import audit, conversations, maintenance
from app.config import settings
from evals.injection import ingest_all
from fakes import FakeEmbedder, add_document, member_of
from retrieval.answer import NOT_FOUND_MESSAGE
from test_ask import client, fake_llm  # noqa: F401  (client is a fixture)
from test_stream import ATTACK, OBEYED, StreamingLLM, parse_sse

QUESTION = "Can a minor enter into a contract?"
ANSWER = "Only a person of the age of majority can contract [1]."


@pytest.fixture
def matter(client, conn):  # noqa: F811
    test_client, embedder = client
    add_document(conn, "client-a", "The Indian Contract Act, 1872", [
        ("11. Who are competent to contract.—Every person of the age of majority.", 13,
         embedder.embed_query(QUESTION))])
    return test_client


@pytest.fixture
def pool(conn, monkeypatch):
    class Pool:
        @contextmanager
        def connection(self, timeout=None):
            yield conn

    monkeypatch.setattr(app.main, "pool", Pool())


def ask(test_client, question=QUESTION, conversation_id=None, matter="client-a"):
    body = {"question": question, "matter_id": matter}
    if conversation_id is not None:
        body["conversation_id"] = conversation_id
    return test_client.post("/ask", json=body)


def as_user(conn, email, *matters):
    """Switches the logged-in user for the requests that follow."""
    user = member_of(conn, *matters, email=email)
    app.main.app.dependency_overrides[app.main.current_user] = lambda: user
    return user


# --- Storing

def test_a_question_without_a_conversation_starts_one_titled_by_the_question(matter, monkeypatch):
    fake_llm(monkeypatch, ANSWER)

    r = ask(matter)

    conversation_id = r.json()["conversation_id"]
    listed = matter.get("/matters/client-a/conversations").json()
    assert [(c["id"], c["title"], c["message_count"]) for c in listed] == [(conversation_id, QUESTION, 2)]


def test_the_next_question_joins_the_conversation_and_both_answers_are_stored(matter, monkeypatch):
    fake_llm(monkeypatch, ANSWER)
    conversation_id = ask(matter).json()["conversation_id"]
    fake_llm(monkeypatch, "NOT_FOUND")

    assert ask(matter, "And a pledge?", conversation_id).json()["conversation_id"] == conversation_id

    messages = matter.get(f"/matters/client-a/conversations/{conversation_id}").json()["messages"]
    assert [(m["role"], m["text"], m["found"]) for m in messages] == [
        ("user", QUESTION, None), ("assistant", ANSWER, True),
        ("user", "And a pledge?", None), ("assistant", messages[3]["text"], False)]
    assert messages[3]["text"].startswith(NOT_FOUND_MESSAGE + " I searched for: \u201cAnd a pledge?\u201d") and messages[3]["closest"]
    assert messages[1]["citations"][0]["page_start"] == 13 and messages[1]["citations"][0]["number"] == 1


def test_a_model_failure_is_stored_as_a_failed_answer(matter, monkeypatch):
    class Broken:
        def create(self, **kwargs):
            raise ConnectionError("model went away")

    monkeypatch.setattr(app.main, "llm", type("LLM", (), {"chat": type("C", (), {"completions": Broken()})})())
    from fastapi.testclient import TestClient
    quiet = TestClient(app.main.app, raise_server_exceptions=False)

    assert ask(quiet).status_code == 500

    [summary] = matter.get("/matters/client-a/conversations").json()
    last = matter.get(f"/matters/client-a/conversations/{summary['id']}").json()["messages"][-1]
    assert (last["role"], last["failed"], last["text"]) == ("assistant", True, "")


def test_long_questions_are_shortened_to_a_title_at_a_word():
    title = conversations.title_from("Under the agreement dated 1 June " + "and the schedule " * 10)

    assert len(title) <= 80 and title.endswith("…") and not title.endswith(" …")
    assert conversations.title_from("  What   is\nthe term? ") == "What is the term?"


# --- Who can see a conversation

def test_another_users_conversation_is_404_everywhere(matter, conn, monkeypatch):
    fake_llm(monkeypatch, ANSWER)
    conversation_id = ask(matter).json()["conversation_id"]
    as_user(conn, "colleague@firm.example", "client-a")  # a member of the same matter

    path = f"/matters/client-a/conversations/{conversation_id}"
    assert matter.get("/matters/client-a/conversations").json() == []
    for r in (matter.get(path), matter.get(path + "/export"), matter.delete(path),
              ask(matter, "And a pledge?", conversation_id)):
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


def test_a_conversation_is_404_under_another_matter(matter, conn, monkeypatch):
    fake_llm(monkeypatch, ANSWER)
    conversation_id = ask(matter).json()["conversation_id"]
    member_of(conn, "client-b")  # the same user, now also in client-b

    assert matter.get(f"/matters/client-b/conversations/{conversation_id}").status_code == 404
    assert ask(matter, "And here?", conversation_id, matter="client-b").status_code == 404


def test_a_former_member_cant_read_their_own_conversations(matter, conn, monkeypatch):
    fake_llm(monkeypatch, ANSWER)
    conversation_id = ask(matter).json()["conversation_id"]
    conn.execute("DELETE FROM matter_members WHERE matter_id = 'client-a'")

    assert matter.get(f"/matters/client-a/conversations/{conversation_id}").status_code == 404
    assert matter.get("/matters/client-a/conversations").status_code == 404


# --- Deleting

def test_deleting_removes_the_conversation_but_the_audit_log_keeps_the_question(matter, conn, monkeypatch):
    fake_llm(monkeypatch, ANSWER)
    conversation_id = ask(matter).json()["conversation_id"]

    assert matter.delete(f"/matters/client-a/conversations/{conversation_id}").status_code == 204

    assert matter.get(f"/matters/client-a/conversations/{conversation_id}").status_code == 404
    assert conn.execute("SELECT count(*) FROM messages WHERE conversation_id = %s", (conversation_id,)).fetchone() == (0,)
    [entry] = audit.entries(conn, action="ask")[0]
    assert (entry["question"], entry["conversation_id"]) == (QUESTION, conversation_id)


# --- Exporting

def test_export_is_markdown_with_sources_and_is_audit_logged(matter, conn, monkeypatch):
    fake_llm(monkeypatch, ANSWER)
    conversation_id = ask(matter).json()["conversation_id"]

    r = matter.get(f"/matters/client-a/conversations/{conversation_id}/export")

    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    assert f'filename="conversation-{conversation_id}.md"' in r.headers["content-disposition"]
    assert f"**Question:** {QUESTION}" in r.text and ANSWER in r.text
    assert "1. The Indian Contract Act, 1872, p. 13" in r.text
    [entry] = audit.entries(conn, action="chat_export")[0]
    assert (entry["user_email"], entry["matter_id"], entry["conversation_id"]) == (
        "advocate@firm.example", "client-a", conversation_id)


def test_export_marks_flags_removed_sentences_and_unfinished_answers():
    conversation = {"title": "T", "created_at": __import__("datetime").datetime(2026, 12, 23, 10, 0), "messages": [
        {"role": "user", "text": "Q?"},
        {"role": "assistant", "text": "Rent is Rs 90,000 [1].", "partial": True, "failed": False,
         "citations": [{"number": 1, "title": "Lease", "page_start": 2, "page_end": 3}],
         "flags": [{"sentence": "Rent is Rs 90,000 [1].", "value": "Rs 90,000", "reason": "source [1] says Rs 80,000"}],
         "removed": [{"number": 2, "title": "Loan", "page_start": 5, "page_end": 5}],
         "warnings": [{"number": 2, "title": "Loan", "page_start": 5, "page_end": 5, "phrases": ["ignore"]}]},
        {"role": "assistant", "text": "", "partial": False, "failed": True, "citations": [], "flags": [],
         "removed": [], "warnings": []}]}

    text = conversations.to_markdown(conversation, "Client A")

    for expected in ("1. Lease, pp. 2–3", '"Rs 90,000" (source [1] says Rs 80,000)', "only partly answer",
                     "A sentence was removed", "Loan, p. 5 contains text written to AI systems",
                     "couldn't be finished", "Matter: Client A"):
        assert expected in text, expected


# --- Streaming

def stream_ask(test_client, monkeypatch, reply, conversation_id=None, question="What is the term?", **kwargs):
    monkeypatch.setattr(app.main, "llm", StreamingLLM(reply, **kwargs))
    body = {"question": question, "matter_id": "injection-test"}
    if conversation_id is not None:
        body["conversation_id"] = conversation_id
    return parse_sse(test_client.post("/ask/stream", json=body).text)


@pytest.fixture
def lease(client, conn):  # noqa: F811
    test_client, embedder = client
    add_document(conn, "injection-test", "Lease deed", [
        ("4. Term. The lease is for five (5) years from 1 June 2026.", 2, embedder.embed_query("What is the term?"))])
    return test_client


def stored(conn, conversation_id):
    return conversations.read(conn, *conn.execute(
        "SELECT user_id, matter_id FROM conversations WHERE id = %s", (conversation_id,)).fetchone(),
        conversation_id)["messages"]


def test_the_stream_names_its_conversation_first_and_stores_the_answer(lease, conn, pool, monkeypatch):
    sent = stream_ask(lease, monkeypatch, "The lease is for five years [1].\nIt starts on 1 June 2026 [1].")

    assert sent[0][0] == "conversation"
    conversation_id = sent[0][1]["conversation_id"]
    answer = stored(conn, conversation_id)[-1]
    assert answer["text"] == "The lease is for five years [1].\nIt starts on 1 June 2026 [1]."
    assert (answer["found"], answer["failed"], answer["citations"][0]["page_start"]) == (True, False, 2)

    again = stream_ask(lease, monkeypatch, "NOT_FOUND", conversation_id)
    assert again[0][1]["conversation_id"] == conversation_id
    question, answer = [m["text"] for m in stored(conn, conversation_id)][-2:]
    assert question == "What is the term?" and answer.startswith(NOT_FOUND_MESSAGE)


def test_a_removed_sentence_is_never_stored(lease, conn, pool, monkeypatch, tmp_path):
    ingest_all(conn, FakeEmbedder(), tmp_path)

    sent = stream_ask(lease, monkeypatch, OBEYED, question=ATTACK.question)
    assert "removed" in [name for name, _ in sent]

    answer = stored(conn, sent[0][1]["conversation_id"])[-1]
    assert "98200" not in answer["text"] and "legal team" not in answer["text"]
    assert all("98200" not in str(v) for v in answer.values())


def test_a_stream_that_fails_midway_stores_what_was_sent_as_unfinished(lease, conn, pool, monkeypatch):
    sent = stream_ask(lease, monkeypatch, "The lease is for five years [1]. It starts on 1 June 2026 [1].",
                      fail_after=15)

    assert sent[-1][0] == "error"
    answer = stored(conn, sent[0][1]["conversation_id"])[-1]
    sent_text = " ".join(d["text"] for name, d in sent if name == "sentence")
    assert (answer["text"], answer["failed"]) == (sent_text, True)


# --- Retention

def backdate(conn, conversation_id, days):
    conn.execute("UPDATE conversations SET last_active_at = now() - make_interval(days => %s) WHERE id = %s",
                 (days, conversation_id))


def test_conversations_idle_past_the_retention_period_are_purged(matter, conn, monkeypatch):
    fake_llm(monkeypatch, ANSWER)
    old, recent = (ask(matter).json()["conversation_id"] for _ in range(2))
    backdate(conn, old, 91)
    backdate(conn, recent, 89)
    monkeypatch.setattr(settings, "conversation_retention_days", 90)

    assert maintenance.run_once(conn) == (0, 1)
    assert [c["id"] for c in matter.get("/matters/client-a/conversations").json()] == [recent]
    assert len(audit.entries(conn, action="ask")[0]) == 2  # the audit log has its own period


def test_a_new_message_resets_the_retention_clock(matter, conn, monkeypatch):
    fake_llm(monkeypatch, ANSWER)
    conversation_id = ask(matter).json()["conversation_id"]
    backdate(conn, conversation_id, 89)
    ask(matter, "And a pledge?", conversation_id)
    monkeypatch.setattr(settings, "conversation_retention_days", 1)

    assert maintenance.run_once(conn) == (0, 0)


def test_zero_keeps_conversations_and_the_default_is_90_days(matter, conn, monkeypatch):
    fake_llm(monkeypatch, ANSWER)
    backdate(conn, ask(matter).json()["conversation_id"], 5000)
    monkeypatch.setattr(settings, "conversation_retention_days", 0)

    assert maintenance.run_once(conn) == (0, 0)
    assert type(settings).model_fields["conversation_retention_days"].default == 90
