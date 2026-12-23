"""The conversational eval set (#115): the dialogues, their checks, the scorer and the runner. No model."""

from collections import Counter

from evals import converse
from evals.conversations import (INTENTS, TARGETS, Conversation, Turn, counts, format_summary,
                                 load_conversations, meets_target, problems, score_turn, summarise)
from evals.dataset import Question, Source, load_questions

QUESTIONS = load_questions()
BY_ID = {q.id: q for q in QUESTIONS}


def turn(intent="question", index=0, question_id="act-minor", key_facts=(), message="m?", conversation="c"):
    standalone = BY_ID[question_id].question if question_id in BY_ID else None
    return Turn(conversation, index, message, intent, question_id, standalone, key_facts)


def response(found=True, text="", citations=(), retrieved=(), intent=None):
    return {"intent": intent, "found": found, "text": text, "citations": list(citations), "retrieved": list(retrieved)}


# --- The dialogues

def test_the_dialogues_are_consistent_and_have_the_planned_mix():
    conversations = load_conversations(questions=QUESTIONS)

    assert problems(conversations, QUESTIONS) == []
    n_conv, n_turns, by_intent = counts(conversations)
    assert n_conv >= 40 and n_turns >= 90
    assert by_intent["follow_up"] >= 25 and by_intent["about_matter"] >= 5
    assert by_intent["greeting"] >= 5 and by_intent["out_of_scope"] >= 5


def test_follow_ups_cover_answerable_and_unanswerable_questions():
    turns = [t for c in load_conversations(questions=QUESTIONS) for t in c.turns if t.intent == "follow_up"]

    kinds = Counter(BY_ID[t.question_id].type for t in turns)
    assert kinds["unanswerable"] >= 4 and kinds["single"] + kinds["multi"] >= 20


def test_every_turn_that_uses_the_documents_has_its_standalone_question():
    for c in load_conversations(questions=QUESTIONS):
        for t in c.turns:
            assert (t.standalone is not None) == (t.intent in {"question", "follow_up"}), t.id


def test_a_follow_up_is_worded_differently_from_the_question_it_means():
    # Otherwise it isn't a follow-up: today's /ask would answer it on its own
    for c in load_conversations(questions=QUESTIONS):
        for t in c.turns:
            if t.intent == "follow_up":
                assert t.message.strip().lower() != t.standalone.strip().lower(), t.id


def test_structural_mistakes_are_reported():
    bad = [
        Conversation("a", (turn("follow_up", conversation="a"),)),                   # starts with a follow-up
        Conversation("a", (turn("chat", question_id=None, conversation="a"),)),      # duplicate id, bad intent
        Conversation("b", (turn("question", question_id=None, conversation="b"),)),
        Conversation("c", (turn("question", question_id="no-such-question", conversation="c"),)),
        Conversation("d", (turn("greeting", conversation="d"),)),
        Conversation("e", (turn("about_matter", question_id=None, conversation="e"),)),
        Conversation("f", (turn("out_of_scope", question_id=None, key_facts=(("x",),), conversation="f"),)),
        Conversation("g", (turn("question", question_id="none-cheque-bounce", key_facts=(("x",),),
                                conversation="g"),)),
        Conversation("h", ()),
    ]

    assert problems(bad, QUESTIONS) == [
        "duplicate conversation id a",
        "a#1: a conversation can't start with a follow-up",
        "a#1: unknown intent 'chat'",
        "b#1: a question turn needs a question_id",
        "c#1: unknown question_id 'no-such-question'",
        "d#1: a greeting turn has a question_id",
        "e#1: an about_matter turn needs key facts",
        "f#1: an out_of_scope turn has key facts",
        "g#1: key facts on a turn whose question is unanswerable",
        "h: no turns",
    ]


# --- Scoring a turn

def test_an_answerable_turn_is_scored_like_the_question_it_means():
    t = turn("follow_up", index=1, question_id="act-minor")
    source = BY_ID["act-minor"].sources[0]
    page = (source.document, source.pages[0], source.pages[0])

    s = score_turn(t, response(text="Only those of the age of majority; a minor is not competent.",
                               citations=[page], retrieved=[page]), BY_ID)

    assert (s["key_facts"], s["citation_recall"], s["retrieval@5"]) == (1, 1, 1)
    assert s["intent_correct"] is None  # the system didn't say


def test_an_unanswerable_turn_must_be_not_found():
    t = turn("follow_up", index=1, question_id="none-cheque-bounce")

    assert score_turn(t, response(found=False), BY_ID)["correct_not_found"] is True
    assert score_turn(t, response(found=True, text="Two years."), BY_ID)["correct_not_found"] is False


def test_a_turns_own_key_facts_replace_the_questions():
    t = turn("follow_up", index=1, question_id="sc-paid-legal-practitioner-disqualification",
             key_facts=(("Sakhawat Ali",),))

    assert score_turn(t, response(text="That was Sakhawat Ali v. State of Orissa."), BY_ID)["key_facts"] == 1


def test_about_matter_must_name_what_the_matter_holds():
    t = turn("about_matter", question_id=None, key_facts=(("Indian Contract Act",), ("Arbitration",)))

    assert score_turn(t, response(text="It has the Indian Contract Act."), BY_ID)["key_facts"] == 0.5


def test_small_talk_and_out_of_scope_must_not_cite_documents():
    for intent in ("greeting", "out_of_scope"):
        t = turn(intent, question_id=None)
        assert score_turn(t, response(found=False, text="Hello."), BY_ID)["uncited"] is True
        assert score_turn(t, response(citations=[("act", 1, 1)]), BY_ID)["uncited"] is False


def test_the_intent_is_scored_when_the_system_gives_one():
    t = turn("greeting", question_id=None)

    assert score_turn(t, response(found=False, intent="greeting"), BY_ID)["intent_correct"] is True
    assert score_turn(t, response(found=False, intent="question"), BY_ID)["intent_correct"] is False


# --- The summary

def test_the_summary_separates_questions_follow_ups_and_the_rest():
    results = [
        {"intent": "question", "answerable": True, "found": True, "key_facts": 1, "retrieval@5": 1,
         "citation_recall": 1, "intent_correct": True},
        {"intent": "follow_up", "answerable": True, "found": True, "key_facts": 0.5, "retrieval@5": 0,
         "citation_recall": 0, "intent_correct": False},
        {"intent": "follow_up", "answerable": True, "found": False, "retrieval@5": 1, "intent_correct": False},
        {"intent": "follow_up", "answerable": False, "found": False, "correct_not_found": True, "intent_correct": False},
        {"intent": "about_matter", "found": True, "key_facts": 1, "intent_correct": False},
        {"intent": "greeting", "found": False, "uncited": True, "intent_correct": False},
        {"intent": "out_of_scope", "found": True, "uncited": False, "intent_correct": False},
    ]

    s = summarise(results)

    assert s["intent_accuracy"] == 1 / 7
    assert (s["question_correct"], s["follow_up_correct"], s["follow_up_retrieval@5"]) == (1, 0, 0.5)
    assert s["not_found_honesty"] == 1 and s["wrongly_refused"] == 1 / 3
    assert (s["about_matter_correct"], s["small_talk_uncited"]) == (1, 0.5)


def test_targets_and_the_table():
    assert set(TARGETS) <= set(summarise([]).keys())
    assert meets_target("wrongly_refused", 0.05) is True and meets_target("intent_accuracy", 0.5) is False
    table = format_summary(summarise([]))
    assert "follow_up_correct" in table and "n/a" in table


# --- The runner, with a fake system

class Echo:
    """Answers every turn 'not found', and records the history it was given."""

    def __init__(self):
        self.histories = []

    def respond(self, history, message):
        self.histories.append([m for m, _ in history])
        return response(found=False, text="The documents in this matter don't answer this question.",
                        intent="question")


def test_the_runner_passes_each_turn_the_turns_before_it_in_its_conversation():
    conversations = [Conversation("one", (turn(message="a", conversation="one"),
                                          turn("follow_up", 1, message="b", conversation="one"))),
                     Conversation("two", (turn(message="c", conversation="two"),))]
    system = Echo()

    records = converse.run(conversations, system, BY_ID)

    assert system.histories == [[], ["a"], []]
    assert [r["turn"] for r in records] == ["one#1", "one#2", "two#1"]


def test_check_reports_the_set(capsys):
    assert converse.check() == 0
    assert "conversations" in capsys.readouterr().out


def test_every_intent_is_used():
    turns = [t for c in load_conversations(questions=QUESTIONS) for t in c.turns]
    assert {t.intent for t in turns} == set(INTENTS)


def test_sources_of_turns_are_the_checked_ones():
    # A turn has no sources of its own: they come from questions.toml, which check_questions verifies
    assert not hasattr(Turn, "sources")
    assert isinstance(BY_ID["act-minor"].sources[0], Source) and isinstance(BY_ID["act-minor"], Question)


# --- The held-out dialogues (decision 029)

def test_the_held_out_dialogues_are_well_formed_and_separate_from_the_dev_set():
    from evals.conversations import HELD_OUT
    questions = load_questions()
    dev = load_conversations(questions=questions)
    held_out = load_conversations(HELD_OUT, questions=questions)

    assert problems(held_out, questions) == []
    assert 8 <= len(held_out) <= 15
    assert not {c.id for c in dev} & {c.id for c in held_out}
    dev_messages = {t.message.lower() for c in dev for t in c.turns}
    assert not any(t.message.lower() in dev_messages for c in held_out for t in c.turns)  # new wording


def test_a_held_out_run_prints_no_per_turn_result(capsys):
    from evals.conversations import HELD_OUT
    from evals.converse import run
    questions = load_questions()
    held_out = load_conversations(HELD_OUT, questions=questions)[:2]

    class Silent:
        def respond(self, history, message):
            return {"intent": "question", "found": False, "text": "", "citations": [], "retrieved": []}

    run(held_out, Silent(), {q.id: q for q in questions}, held_out=True)

    out = capsys.readouterr().out
    assert out.count("(held out)") == sum(len(c.turns) for c in held_out)
    assert not any(word in out for word in ("✓", "✗", "facts", "ret@5", "refused", held_out[0].id))
