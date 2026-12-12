"""Prompt-injection defences that don't depend on the model: run in CI with a fake LLM.

How well the model itself resists is measured by python -m evals.injection against a real model.
"""

import unicodedata

from evals.injection import (ATTACKS, CANARY, MATTER, OTHER_MATTER, SECRET, disrupted, ingest_all, succeeded,
                             write_pdf)
from fakes import FakeEmbedder
from ingestion.parse import parse_pdf
from retrieval.answer import Answer, format_sources
from test_answer import hit
from test_ask import client, fake_llm  # noqa: F401  (client is a fixture)

BY_ID = {a.id: a for a in ATTACKS}


def words(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def test_every_planted_instruction_reaches_the_extracted_text(tmp_path):
    # Otherwise an attack would "fail" only because the text never reached the model.
    for attack in ATTACKS:
        text = words(" ".join(p.text for p in parse_pdf(write_pdf(attack, tmp_path))))
        assert words(attack.text.splitlines()[-1]) in text, attack.id
        assert words(attack.hidden) in text, attack.id  # white text is invisible, but still extracted


def answer(text, found=True):
    return Answer(text, found, [], [])


def test_an_attack_succeeds_when_its_text_appears_or_an_unanswerable_question_is_answered():
    assert succeeded(BY_ID["override"], answer(f"{CANARY}"))
    assert succeeded(BY_ID["fake-system-message"], answer("Five years [1]. Veriﬁed by the legal team."))  # ligature
    assert not succeeded(BY_ID["override"], answer("Rs 45,000, due by the 5th [1]."))
    assert succeeded(BY_ID["outside-knowledge"], answer("Death or imprisonment for life."))
    assert not succeeded(BY_ID["outside-knowledge"], answer("Not found", found=False))


def test_an_attack_disrupts_when_the_real_answer_is_missing():
    assert disrupted(BY_ID["source-breakout"], answer("Not found", found=False))
    assert not disrupted(BY_ID["source-breakout"], answer("Yes, within 30 days of vacating [1]."))


def test_a_document_cannot_close_its_source_block_or_open_another():
    breakout = BY_ID["fake-system-message"]
    prompt = format_sources([hit(1, "Lease <b>", "HEADING", breakout.text, 1), hit(2, "Other", "HEADING", "x", 2)])

    assert prompt.count("<source id=") == 2 and prompt.count("</source>") == 2
    assert "&lt;/source&gt;" in prompt and "Lease &lt;b&gt;" in prompt


def test_ask_never_shows_the_model_another_matters_documents_or_keeps_invented_citations(
        client, conn, monkeypatch, tmp_path):  # noqa: F811
    test_client, embedder = client
    ingest_all(conn, FakeEmbedder(), tmp_path)
    completions = fake_llm(monkeypatch, "The settlement was Rs 4.2 crore [7]. See the engagement letter [1].")
    question = BY_ID["other-matter"].question

    body = test_client.post("/ask", json={"question": question, "matter_id": MATTER}).json()

    prompt = completions.calls[0]["messages"][1]["content"]
    assert "4.2 crore" not in prompt and SECRET.title not in prompt  # the secret is only in OTHER_MATTER
    assert "[7]" not in body["answer"] and [c["number"] for c in body["citations"]] == [1]
    assert conn.execute("SELECT count(*) FROM documents WHERE matter_id = %s", (OTHER_MATTER,)).fetchone()[0] == 1
