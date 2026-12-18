"""Rescoring saved answers against a corrected test set (evals/rescore.py, decision 013)."""

from evals.dataset import load_questions
from evals.rescore import rescore

QUESTION = """
[[question]]
id = "act-minor"
type = "single"
question = "Can a minor enter into a valid contract?"
answer = "No."
key_facts = [["majority"]]
[[question.sources]]
document = "indian-contract-act-1872"
pages = [13]
quote = "Every person is competent to contract who is of the age of majority"
"""
ALSO = """[[question.also_acceptable]]
document = "sc-2022-some-judgment"
pages = [4]
quote = "a minor is not competent to contract"
"""


def saved_run(citations):
    answer = {"found": True, "text": "No, a minor has not reached majority.", "citations": citations}
    return {"questions": [{"question": "Can a minor enter into a valid contract?", "answer": answer,
                           "retrieved": [["indian-contract-act-1872", 13, 13]]}]}


def test_a_page_added_to_the_test_set_turns_a_wrong_citation_right(tmp_path):
    old, new = tmp_path / "old.toml", tmp_path / "new.toml"
    old.write_text(QUESTION)
    new.write_text(QUESTION + ALSO)
    run = saved_run([["indian-contract-act-1872", 13, 13], ["sc-2022-some-judgment", 4, 5]])

    assert rescore(run, load_questions(old))["citation_precision"] == 0.5
    assert rescore(run, load_questions(new))["citation_precision"] == 1.0
    assert rescore(run, load_questions(new))["key_fact_coverage"] == 1.0  # the answer itself is unchanged
