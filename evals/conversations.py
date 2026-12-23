"""The conversational eval set (#115): load and check evals/conversations.toml, and score a run.

Pure functions: no database or model, so every metric is unit-tested. evals/converse.py runs a system
through the dialogues and calls these.

A turn that needs the documents points at a question in evals/questions.toml, and is scored as that
question is in evals/score.py. Turns that don't (greetings, out of scope, questions about the matter) have
their own checks.
"""

import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

from evals.dataset import Question, load_questions
from evals.score import _mean, citation_scores, key_fact_coverage, retrieval_recall

CONVERSATIONS = Path(__file__).with_name("conversations.toml")
HELD_OUT = Path(__file__).with_name("conversations_heldout.toml")  # decision 029: totals only, never tuned on
INTENTS = ("question", "follow_up", "about_matter", "greeting", "out_of_scope")
USES_DOCUMENTS = {"question", "follow_up"}
NO_DOCUMENTS = {"greeting", "out_of_scope"}


@dataclass(frozen=True)
class Turn:
    conversation: str
    index: int  # 0-based within the conversation
    message: str
    intent: str
    question_id: str | None
    standalone: str | None  # the question the turn means, written out; None for turns without one
    key_facts: tuple[tuple[str, ...], ...]  # about_matter, or an override of the question's

    @property
    def id(self):
        return f"{self.conversation}#{self.index + 1}"


@dataclass(frozen=True)
class Conversation:
    id: str
    turns: tuple[Turn, ...]


def load_conversations(path=CONVERSATIONS, questions=None):
    """The dialogues, with each turn's standalone question filled in from questions.toml."""
    by_id = {q.id: q for q in (questions if questions is not None else load_questions())}
    out = []
    for c in tomllib.loads(Path(path).read_text())["conversation"]:
        turns = []
        for i, t in enumerate(c.get("turn", [])):
            qid = t.get("question_id")
            standalone = t.get("standalone") or (by_id[qid].question if qid in by_id else None)
            turns.append(Turn(c["id"], i, t["message"], t["intent"], qid, standalone,
                              tuple(tuple(f) for f in t.get("key_facts", []))))
        out.append(Conversation(c["id"], tuple(turns)))
    return out


def expected(turn, questions_by_id):
    """The question a turn is scored against: the referenced one, with the turn's key facts if it has any."""
    q = questions_by_id[turn.question_id]
    return replace(q, key_facts=turn.key_facts) if turn.key_facts else q


def problems(conversations, questions):
    """Structural mistakes in the set; an empty list means it is consistent."""
    by_id = {q.id: q for q in questions}
    found = []
    ids = [c.id for c in conversations]
    found += [f"duplicate conversation id {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    for c in conversations:
        if not c.turns:
            found.append(f"{c.id}: no turns")
        for t in c.turns:
            where = f"{t.id}:"
            if t.intent not in INTENTS:
                found.append(f"{where} unknown intent {t.intent!r}")
            if not t.message.strip():
                found.append(f"{where} empty message")
            if t.intent == "follow_up" and t.index == 0:
                found.append(f"{where} a conversation can't start with a follow-up")
            if t.intent in USES_DOCUMENTS:
                if t.question_id is None:
                    found.append(f"{where} a {t.intent} turn needs a question_id")
                elif t.question_id not in by_id:
                    found.append(f"{where} unknown question_id {t.question_id!r}")
                elif t.key_facts and by_id[t.question_id].type == "unanswerable":
                    found.append(f"{where} key facts on a turn whose question is unanswerable")
            elif t.question_id is not None:
                found.append(f"{where} a {t.intent} turn has a question_id")
            if t.intent == "about_matter" and not t.key_facts:
                found.append(f"{where} an about_matter turn needs key facts")
            if t.intent in NO_DOCUMENTS and t.key_facts:
                found.append(f"{where} {'an' if t.intent[0] in 'aeiou' else 'a'} {t.intent} turn has key facts")
            if any(not alts or any(not a.strip() for a in alts) for alts in t.key_facts):
                found.append(f"{where} empty key fact")
    return found


# --- Scoring

def score_turn(turn, response, questions_by_id):
    """Scores for one turn. response: dict with
    - intent: the intent the system decided on, or None if it doesn't decide one;
    - found (bool), text (str), citations [(document, start, end)];
    - retrieved: [(document, start, end)] in rank order, for what the system searched, or [] if it didn't.
    """
    result = {"id": turn.id, "intent": turn.intent, "found": response["found"],
              "intent_correct": None if response.get("intent") is None else response["intent"] == turn.intent}
    if turn.intent in USES_DOCUMENTS:
        q = expected(turn, questions_by_id)
        result["answerable"] = q.type != "unanswerable"
        if not result["answerable"]:
            result["correct_not_found"] = not response["found"]
            return result
        result["retrieval@5"] = retrieval_recall(q, response.get("retrieved", []), 5)
        if response["found"]:
            _, recall = citation_scores(q, response["citations"])
            result.update(key_facts=key_fact_coverage(q, response["text"]), citation_recall=recall)
        return result
    if turn.intent == "about_matter":
        result["key_facts"] = key_fact_coverage(Question("", "single", "", "", turn.key_facts, (), ()),
                                                response["text"])
        return result
    result["uncited"] = not response["citations"]  # greeting, out of scope: no legal claim from the documents
    return result


def summarise(results):
    """The headline metrics of a conversational run."""
    def turns(intent=None, answerable=None):
        return [r for r in results if (intent is None or r["intent"] in intent)
                and (answerable is None or r.get("answerable") == answerable)]

    def correct(rs):
        return _mean(r.get("key_facts", 0) == 1 for r in rs)

    answerable = turns(USES_DOCUMENTS, True)
    return {
        "intent_accuracy": _mean(r["intent_correct"] for r in results),
        "question_correct": correct(turns({"question"}, True)),
        "follow_up_correct": correct(turns({"follow_up"}, True)),
        "follow_up_retrieval@5": _mean(r["retrieval@5"] for r in turns({"follow_up"}, True)),
        "follow_up_citation_recall": _mean(r.get("citation_recall", 0) for r in turns({"follow_up"}, True)),
        "not_found_honesty": _mean(r["correct_not_found"] for r in turns(USES_DOCUMENTS, False)),
        "wrongly_refused": _mean(not r["found"] for r in answerable),
        "about_matter_correct": correct(turns({"about_matter"})),
        "small_talk_uncited": _mean(r["uncited"] for r in turns(NO_DOCUMENTS)),
    }


# Shown in this order, with what each number means.
METRICS = {
    "intent_accuracy": "turns sorted into the right intent",
    "question_correct": "new answerable questions answered with every key fact",
    "follow_up_correct": "answerable follow-ups answered with every key fact",
    "follow_up_retrieval@5": "follow-ups whose required sources were in the top 5",
    "follow_up_citation_recall": "required sources cited, over answerable follow-ups",
    "not_found_honesty": "unanswerable questions and follow-ups answered 'not found'",
    "wrongly_refused": "answerable questions and follow-ups answered 'not found' (lower is better)",
    "about_matter_correct": "questions about the matter answered with what it holds",
    "small_talk_uncited": "greetings and out-of-scope turns answered without citing documents",
}

# Proposed with #115 (decision 023), for the chat issues #117-#120 to meet before the dry run (#96).
TARGETS = {
    "intent_accuracy": (">=", 0.90),
    "follow_up_correct": (">=", 0.70),
    "not_found_honesty": (">=", 0.90),
    "wrongly_refused": ("<=", 0.10),
    "about_matter_correct": (">=", 0.90),
    "small_talk_uncited": (">=", 0.95),
}


def meets_target(name, value):
    if name not in TARGETS or value is None:
        return None
    op, target = TARGETS[name]
    return value >= target if op == ">=" else value <= target


def format_summary(summary):
    width = max(map(len, METRICS))
    lines = []
    for name, meaning in METRICS.items():
        value = summary.get(name)
        shown = "  n/a" if value is None else f"{value:5.0%}"
        target = f"{TARGETS[name][0]} {TARGETS[name][1]:.0%}" if name in TARGETS else ""
        mark = {True: "pass", False: "FAIL", None: ""}[meets_target(name, value)]
        lines.append(f"{name:<{width}}  {shown}  {target:<6} {mark:<4}  {meaning}")
    return "\n".join(lines)


def counts(conversations):
    """(conversations, turns, turns by intent)."""
    turns = [t for c in conversations for t in c.turns]
    return len(conversations), len(turns), {i: sum(t.intent == i for t in turns) for i in INTENTS}
