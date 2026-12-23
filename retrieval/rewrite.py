"""Turn a follow-up into a standalone question before it's searched (#118, decision 028).

"And a pledge?" can't be searched on its own: retrieval would find nothing about bailment. One small model
call, constrained to JSON, writes it out in full from the last few turns ("Under the Contract Act, what is a
pledge?"). That question is what's searched, what the answering model is asked, and what the grounding check
reads; the user sees it ("Searching for: ..."), so a wrong rewrite can be seen and asked again.

The earlier turns are used only to write the question. The answer still comes from this turn's sources
alone, with the same copy and grounding checks: nothing from an earlier answer can be cited.

If the rewrite fails or looks wrong (empty, far too long, not a question about anything), the follow-up is
searched as written: the worst case is the behaviour before #118.
"""

import json
import logging
import re

from retrieval.answer import for_context

log = logging.getLogger(__name__)

TURNS = 3  # earlier questions given to the model
ANSWER_CHARS = 500  # of each earlier answer: enough to name the case or section it was about
MAX_CHARS = 400  # a rewrite longer than this has gone wrong

PROMPT = """You rewrite follow-up questions for a legal research assistant that searches a matter's documents.

Rewrite the NEW message as one standalone question that someone who never saw the conversation would \
understand. Replace "it", "that", "the same", "its", "this case" and similar with what they refer to, using the \
names, sections and acts from the earlier turns. Keep the user's meaning, wording and facts. Don't answer the \
question, don't add facts, and don't add anything the user didn't ask.

Carry over only what the NEW message needs to be understood. If it moves to a new point ("And if the terms are \
too vague?", "What if performance becomes impossible?"), ask about the new point alone: don't repeat the earlier \
question or its facts. Keep the question short.

Examples:
Earlier question: What is a bailment under the Contract Act?
NEW message: And a pledge?
{"question": "What is a pledge under the Contract Act?"}

Earlier question: Is a pathological laboratory a factory under the ESI Act?
NEW message: How many weeks of paid maternity leave do its employees get?
{"question": "How many weeks of paid maternity leave do employees of a pathological laboratory covered by the \
ESI Act get?"}

Earlier question: What happens to an agreement if both parties were mistaken about an essential fact?
NEW message: And if the terms are just too vague to be certain?
{"question": "Is an agreement whose terms are too vague to be certain enforceable?"}

Earlier question: Does disqualifying a municipality's paid legal practitioner violate Article 14?
Earlier answer: No. In Sakhawat Ali v. State of Orissa the Supreme Court held ...
NEW message: Which case was that?
{"question": "Which case held that disqualifying a municipality's paid legal practitioner does not violate \
Article 14?"}

Reply with JSON only: {"question": "..."}"""

SCHEMA = {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"],
          "additionalProperties": False}
CITATION_MARK = re.compile(r"\s*\[\d+\]")


def _turns(history):
    """The earlier turns as the model reads them: each searched question (as it was searched) and its answer."""
    lines = []
    for question, answer in history[-TURNS:]:
        lines.append(f"Earlier question: {question}")
        if answer:
            text = " ".join(CITATION_MARK.sub("", for_context(answer)).split())
            lines.append(f"Earlier answer: {text[:ANSWER_CHARS]}{'…' if len(text) > ANSWER_CHARS else ''}")
    return "\n".join(lines)


def usable(rewrite, message):
    """Whether a rewrite can be searched: a non-empty question, not absurdly long, not just the earlier turns."""
    text = " ".join((rewrite or "").split())
    return bool(text) and len(text) <= MAX_CHARS and len(re.findall(r"\w+", text)) >= 3


def standalone(llm, model, message, history):
    """The follow-up as a standalone question, or the message as written if that can't be done.

    history: [(question, answer_text)] of the earlier searched turns, oldest first; each question as it was
    searched (a follow-up's own rewrite), so a chain of follow-ups keeps its subject.
    Returns (question, rewritten): rewritten is False when the message is returned as written.
    """
    if not history:
        return message, False
    try:
        completion = llm.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": PROMPT},
                      {"role": "user", "content": f"{_turns(history)}\nNEW message: {message}"}],
            temperature=0, max_tokens=160,
            response_format={"type": "json_schema",
                             "json_schema": {"name": "standalone_question", "schema": SCHEMA, "strict": True}},
        )
        raw = completion.choices[0].message.content or ""
        question = json.loads(raw[raw.find("{"):raw.rfind("}") + 1]).get("question")
    except Exception as e:  # never stop an answer: search the message as written
        log.warning("The follow-up rewrite failed (%s): searching the message as written", type(e).__name__)
        return message, False
    if not isinstance(question, str) or not usable(question, message):
        log.warning("The follow-up rewrite returned an unusable question: searching the message as written")
        return message, False
    question = " ".join(question.split())
    return question, question != " ".join(message.split())
