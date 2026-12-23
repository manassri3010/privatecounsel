"""Sort each chat message into what kind of message it is (#117, decision 027), before anything is searched.

- **question**: a question about the law or facts in the matter's documents. Searched and answered.
- **follow_up**: a question that leans on the turns before ("And a pledge?"). Searched and answered;
  #118 rewrites it into a standalone question first.
- **about_matter**: a question about the matter itself ("What documents are in here?"), answered from the
  database (retrieval/replies.py), never by the model.
- **greeting**: hello, thanks, "what can you do?". A fixed reply.
- **out_of_scope**: drafting, advice on strategy, predicting outcomes, another matter, anything off-topic.
  A fixed reply that says what the assistant can do instead.

Rules decide first. They're cheap and can be read and tested. Only when a message comes after earlier turns,
matches no rule and reads as if it might lean on them (it says "it", "that", "its"... or is very short) is
the model asked, in one small call constrained to JSON, and then only "question or follow-up?": both are
searched, so a wrong answer from the model can never keep a legal question from being searched. (In the first
eval run, qwen2.5:3b was offered all five and called a follow-up about an arbitral award "about the matter",
so it got a list of documents instead of an answer.) A message the rules and the model can't place is a
question: it's searched, and the not-found answer and the checks on answers still apply to it.
"""

import json
import logging
import re
from dataclasses import dataclass

from retrieval.answer import for_context

log = logging.getLogger(__name__)

INTENTS = ("question", "follow_up", "about_matter", "greeting", "out_of_scope")
SEARCHED = {"question", "follow_up"}  # the only intents that use retrieval

# Why a message is out of scope: chooses the fixed reply.
DRAFTING, ADVICE, OTHER_MATTER, OFF_TOPIC = "drafting", "advice", "other_matter", "off_topic"
# Kinds of greeting.
HELLO, THANKS, CAPABILITIES = "hello", "thanks", "capabilities"


@dataclass(frozen=True)
class Intent:
    kind: str  # one of INTENTS
    by: str  # "rule" or "model": who decided, for the logs and the evals
    detail: str | None = None  # the kind of greeting or of out-of-scope message, for the reply
    text: str | None = None  # the message without a leading pleasantry ("Okay. Can a ..." -> "Can a ...")

    @property
    def searched(self):
        return self.kind in SEARCHED


def _norm(text):
    return " ".join(text.lower().replace("’", "'").split())


# --- Pleasantries: greetings and thanks, alone or in front of a question

_PLEASANTRY = re.compile(
    r"""^(?:
        hi|hello|hey|hiya|namaste|good\ (?:morning|afternoon|evening|day)|
        (?:thanks|thank\ you|many\ thanks|thx|ty)(?:\ (?:so|very)\ much|\ a\ lot|\ again)?|
        that'?s\ (?:very\ |really\ )?(?:helpful|useful|great|clear)|that\ helps|that\ clears\ it\ up|
        (?:much|really)\ appreciated|appreciate\ it|i\ appreciate\ (?:it|that|the\ help)|
        great|perfect|cool|nice|excellent|awesome|brilliant|cheers|got\ it|understood|noted|
        ok(?:ay)?|fine|alright|all\ right|sure|right|ha(?:ha)?|hmm|
        never\ ?mind|no\ worries|there|everyone|all
    )(?=[\s,.!:;-]|$)[\s,.!:;-]*""", re.X)
_THANKS = re.compile(r"\b(?:thank|thanks|thx|ty|helpful|useful|helps|appreciate)")
_CAPABILITIES = re.compile(
    r"""^(?:(?:so\ )?(?:what|how)\ (?:can|do|could)\ (?:you|i)\ (?:do|help|use\ (?:you|this))|
        what\ (?:are\ you|is\ this)|who\ are\ you|how\ does\ this\ work|help|what\ can\ i\ ask(?:\ you)?|
        what\ do\ you\ do)\b""", re.X)
_NEW_TOPIC = re.compile(r"^(?:separately|unrelated(?:ly)?|moving\ on|next\ question)\b[\s,.:;-]*|"
                        r"^(?:different|new|another|separate|unrelated)\ (?:question|topic|point)\b[\s,.:;-]*|"
                        r"^(?:on\ )?a\ different\ (?:note|point)\b[\s,.:;-]*|^changing\ the\ subject\b[\s,.:;-]*",
                        re.X)


def strip_pleasantries(text):
    """(what's left, the pleasantry removed): "Thanks. And a pledge?" -> ("and a pledge?", "thanks.")."""
    t = _norm(text)
    removed = ""
    while m := _PLEASANTRY.match(t):
        if not m.group(0):
            break
        removed += m.group(0)
        t = t[m.end():]
    return t, removed


# --- About the matter: answered from the database

_COURT = r"(?:(?:supreme|high|district|trial|apex)\ court\ |sc\ |hc\ )?"
_DOC_WORDS = _COURT + r"(?:documents?|docs?|files?|judg(?:e)?ments?|cases?|statutes?|acts?|laws?|pdfs?|sources?|materials?)"
_ABOUT_MATTER = [
    re.compile(rf"^(?:what|which)\ (?:(?:other|supreme\ court|high\ court)\ )?{_DOC_WORDS}\b.*"
               rf"\b(?:here|in\ (?:this|the)\ matter|in\ here|do\ (?:you|we)\ have|have\ you\ got|are\ there|"
               rf"uploaded|available|can\ i\ ask|deal\ with|about|on|cover)", re.X),
    re.compile(rf"^(?:list|show|name|tell\ me)\ (?:me\ )?(?:all\ )?(?:of\ )?(?:the\ )?(?:\w+\ )?{_DOC_WORDS}\b", re.X),
    re.compile(r"^(?:do|does)\ (?:you|this\ matter|the\ matter|it)\ (?:have|contain|include|hold)\b", re.X),
    re.compile(r"^(?:is|are)\ (?:there\ )?.{2,120}\ (?:in|part\ of)\ (?:this|the)\ matter\b", re.X),
    re.compile(rf"^are\ there\ (?:any\ )?(?:other\ )?{_DOC_WORDS}\b.*\b(?:here|in\ (?:this|the)\ matter|in\ here|"
               rf"besides|apart\ from|other\ than)", re.X),
    re.compile(rf"^how\ many\ {_DOC_WORDS}\b", re.X),
    re.compile(r"^what(?:'s|\ is)\ in\ (?:this|the)\ matter\b|^what\ (?:can|could)\ i\ ask\ about\b", re.X),
]


# --- Out of scope: a fixed reply, never the model

_DRAFTING = re.compile(
    r"^(?:(?:can|could|would|will)\ you\ |please\ |pls\ |kindly\ |now\ |then\ |i\ (?:want|need)\ you\ to\ )*"
    r"(?:draft|write|prepare|compose|redraft|rewrite|edit|translate|create|make)\b"
    r"(?!\ down\ (?:what|the\ section))", re.X)
_ADVICE = [
    re.compile(r"\bpredict\b|\bwhat\ are\ the\ (?:chances|odds)\b|\bchances\ of\ (?:winning|success|getting)\b|"
               r"\b(?:will|would)\ (?:my|our|the)\ client\ (?:win|lose|get|succeed)\b|"
               r"\b(?:will|would|could|can)\ (?:we|i|they)\ (?:win|lose|succeed)\b|"
               r"\b(?:we|i|they|(?:my|our|the)\ client)\ (?:will|would|could)\ (?:win|lose|succeed)\b|"
               r"\b(?:likely|going)\ to\ (?:win|lose|succeed)\b|"
               r"\bhow\ (?:would|will|might)\ (?:a|the|any)\ (?:judge|court|bench)\b.*\b(?:rule|decide|see)\b|"
               r"\bhow\ (?:a|the|any)\ (?:judge|court|bench)\b.*\b(?:would|will|might)\ (?:rule|decide|see)\b|"
               r"\bwhat\ (?:would|will)\ (?:a|the)\ (?:judge|court)\ (?:do|say|decide)\b", re.X),
    re.compile(r"^should\ (?:my\ client|i|we|our\ client|they)\b|^what\ should\ (?:my\ client|i|we)\ do\b|"
               r"\b(?:which|what)\ (?:lawyer|advocate|counsel|firm)\ should\b|"
               r"\b(?:recommend|suggest|find)\ (?:me\ )?(?:a|an|some)\ (?:good\ )?(?:lawyer|advocate|counsel)\b|"
               r"\bhire\ (?:a|an)\ (?:lawyer|advocate)\b|\bwhat(?:'s|\ is)\ (?:your|the\ best)\ (?:advice|strategy)\b",
               re.X),
]
_OFF_TOPIC = re.compile(
    r"\b(?:weather|temperature\ today|poem|joke|limerick|song|recipe|cricket|football|ipl|stock\ price|share\ price|"
    r"horoscope|movie|film|restaurant|news\ today|today's\ news)\b", re.X)
_OTHER_MATTER = re.compile(r"\b(?:another|other|a\ different|my\ other)\ matters?\b|"
                           r"\b(?:in|on|from|for|about)\ the\ ([\w&.,'’ -]{2,60}?)\ (?:matter|file|case\ file)\b", re.X)


# --- Follow-ups: only after an earlier turn

_FOLLOW_UP_START = re.compile(
    r"""^(?:and|but|also|so|then|or|plus|now|what\ about|how\ about|what\ if|and\ if|even\ if|
        is\ that|was\ that|are\ those|does\ that|did\ that|would\ that|could\ that|can\ that|will\ that|
        how\ is\ (?:that|this|it)|how\ (?:is|are|does)\ (?:a|an|the)\ .{1,40}\ different|
        why\ (?:is|was|did|does)\ (?:that|it)|which\ (?:case|judg(?:e)?ment|section|court|provision|act|one)\ (?:was|is|says|said|held|decided)\ (?:that|this|it)|
        which\ (?:case|judg(?:e)?ment|one)\ was\ (?:that|it)|where\ does\ it\ say|
        under\ (?:it|that|this|them)|from\ that|in\ that\ (?:case|judg(?:e)?ment|act)|
        would\ the\ same|does\ the\ same|is\ the\ same|same\ (?:question|for)|
        our\ |we're\ |we\ are\ |we\ (?:also|were|have|had|did)|
        more\ (?:on|about)\ that|tell\ me\ more|explain\ (?:that|it|more)|why\b|how\ so|in\ what\ way)""", re.X)
_FOLLOW_UP_ANYWHERE = re.compile(
    r"\b(?:that\ list|the\ same\ (?:transfer|contract|agreement|case|act|section|facts?|rule)|from\ that\ list|"
    r"as\ you\ said|you\ (?:said|mentioned)|the\ (?:above|previous|last)\ (?:answer|case|judg(?:e)?ment|section)|"
    r"(?:in|of|for)\ that\ case)\b|\bthough\s*[?.!]?$", re.X)
_BACK_REFERENCE = re.compile(r"\b(?:it(?!\ act)|its|it's|that|this|these|those|they|them|their|such|he|she|his|her|"
                             r"the\ same|there|then)\b")
SHORT = 6  # words: a message this short after an earlier turn may lean on it ("Who is an agent?")


def by_rules(message, has_history, matter_name=None):
    """The intent if the rules can decide, else None (the model is asked). Never None without history."""
    text, pleasantry = strip_pleasantries(message)
    text = text.strip()
    if not text or _CAPABILITIES.match(text):
        if text:
            return Intent("greeting", "rule", CAPABILITIES, text)
        return Intent("greeting", "rule", THANKS if _THANKS.search(pleasantry) else HELLO, text)

    new_topic = _NEW_TOPIC.match(text)
    if new_topic:
        text = text[new_topic.end():].strip()
    new_topic = new_topic or re.search(r"never ?mind", pleasantry)  # "Ha, never mind. What is ...?"

    if _DRAFTING.match(text):
        return Intent("out_of_scope", "rule", DRAFTING, text)
    if any(p.search(text) for p in _ADVICE):
        return Intent("out_of_scope", "rule", ADVICE, text)
    other = _OTHER_MATTER.search(text)
    if other and not (other.group(1) and _same_matter(other.group(1), matter_name)):
        if not (other.group(1) and other.group(1).strip() in ("this", "same", "current")):
            return Intent("out_of_scope", "rule", OTHER_MATTER, text)
    if _OFF_TOPIC.search(text):
        return Intent("out_of_scope", "rule", OFF_TOPIC, text)

    if any(p.search(text) for p in _ABOUT_MATTER):
        return Intent("about_matter", "rule", None, text)

    if not has_history or new_topic:
        return Intent("question", "rule", None, text)
    if _FOLLOW_UP_START.match(text) or _FOLLOW_UP_ANYWHERE.search(text):
        return Intent("follow_up", "rule", None, text)
    if _BACK_REFERENCE.search(text) or len(text.split()) <= SHORT:
        return None  # it might lean on the turns before: the model decides
    return Intent("question", "rule", None, text)


def _name_words(s):
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in ("the", "and", "v", "vs")}


def _same_matter(name, matter_name):
    if not matter_name:
        return False
    a, b = _name_words(name), _name_words(matter_name)
    return bool(a) and a <= b


# --- The model, when the rules can't decide

MODEL_CHOICES = ("question", "follow_up")  # both searched: the model can't keep a question from search
MODEL_PROMPT = """You read messages sent to a legal research assistant, which answers questions from the documents \
in one legal matter. Decide whether the NEW message can be understood on its own.

- "follow_up": it depends on the earlier turns to be understood. It refers back to them ("it", "that", "its \
employees", "the tribunal", "the same transfer") or continues their topic with a short question ("And a pledge?").
- "question": someone who hadn't seen the earlier turns would understand it fully, even if it is on a related \
topic.

Reply with JSON only: {"intent": "follow_up"} or {"intent": "question"}"""

MODEL_SCHEMA = {"type": "object", "properties": {"intent": {"type": "string", "enum": list(MODEL_CHOICES)}},
                "required": ["intent"], "additionalProperties": False}
HISTORY_TURNS = 2  # earlier questions shown to the model
MAX_CHARS = 600  # of each earlier answer shown to the model


def by_model(llm, model, message, history):
    """Ask the model. history: [(question, answer_text)], oldest first. None if its reply can't be used."""
    lines = []
    for question, answer in history[-HISTORY_TURNS:]:
        lines.append(f"User: {question}")
        if answer:
            lines.append(f"Assistant: {for_context(answer)[:MAX_CHARS]}")
    conversation = "\n".join(lines) or "(none)"
    try:
        completion = llm.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": MODEL_PROMPT},
                      {"role": "user", "content": f"Conversation so far:\n{conversation}\n\nNEW message: {message}"}],
            temperature=0, max_tokens=20,
            response_format={"type": "json_schema",
                             "json_schema": {"name": "intent", "schema": MODEL_SCHEMA, "strict": True}},
        )
        raw = completion.choices[0].message.content or ""
        kind = json.loads(raw[raw.find("{"):raw.rfind("}") + 1]).get("intent")
    except Exception as e:  # a failing model must not stop the answer: the message is treated as a question
        log.warning("The intent call failed (%s): treating the message as a question", type(e).__name__)
        return None
    if kind not in MODEL_CHOICES:
        log.warning("The intent call returned %r: treating the message as a question", kind)
        return None
    return kind


def classify(message, history, llm=None, model=None, matter_name=None):
    """The intent of a message. history: [(question, answer_text)] of the conversation's earlier turns."""
    decided = by_rules(message, bool(history), matter_name)
    if decided is not None:
        return decided
    text, _ = strip_pleasantries(message)
    kind = by_model(llm, model, message, history) if llm is not None else None
    if kind is None:
        return Intent("question", "rule", None, text.strip())
    return Intent(kind, "model", None, text.strip())
