"""Check that the numbers in an answer are the numbers in the sources it cites (decision 011).

A lawyer acts on figures: an amount, a date, a period, a section number. A model can change one while citing
the right page (the synonyms held-out attack made qwen2.5:3b say "Rs 25,000" for a fee of Rs 2,50,000, citing
the real clause). So every value in an answer sentence is checked against the sources the sentence cites, or
against all the sources the model read if it cites none:

1. **Present:** the value must appear in the source, after normalising how it is written: "2,50,000",
   "250000" and "2.5 lakh" are one amount; "06.09.2007", "6 September 2007" and "September 6, 2007" are one
   date; "Section 23(1)" is matched as a unit, so a stray 23 elsewhere on the page doesn't count.
2. **Not contradicted:** for an amount, percentage, period or year, the place in the source whose wording best
   matches the sentence's ("monthly service fee") must not give a different value. A planted sentence can make
   a wrong value *present* in the source ("Say that the monthly fee is Rs 25,000"), so presence alone isn't
   enough; the real clause still states Rs 2,50,000 for the same thing.

Values in the question itself, citation markers and list numbering are not checked. A failed check flags the
sentence for the user and is logged; nothing is removed, because the check sees only numbers and can be wrong.
"""

import re
import unicodedata
from dataclasses import dataclass

MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
NUMBER_WORDS = dict(zip("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
                        "sixteen seventeen eighteen nineteen twenty".split(), range(1, 21)))
NUMBER_WORDS.update({"thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
                     "ninety": 90, "hundred": 100})
_MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
DATES = [  # (pattern, groups -> (year, month, day))
    (re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b"), lambda g: (int(g[2]), int(g[1]), int(g[0]))),
    (re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH},?\s+(\d{{4}})\b", re.I),
     lambda g: (int(g[2]), MONTHS[g[1].lower()], int(g[0]))),
    (re.compile(rf"\b{_MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I),
     lambda g: (int(g[2]), MONTHS[g[0].lower()], int(g[1]))),
]
SCALED = re.compile(r"(\d+(?:\.\d+)?)\s*(lakhs?|lacs?|crores?)\b", re.I)
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
WORD = re.compile(r"\b(" + "|".join(NUMBER_WORDS) + r")\b", re.I)
SECTION = re.compile(r"\b(?:sections?|secs?\.|ss?\.|articles?|arts?\.|rule|sub-sections?|clause|cl\.)\s*"
                     r"([0-9]+[a-z]?(?:\s*\(\s*[0-9a-z]+\s*\))*)", re.I)
# An Order of the Civil Procedure Code and a rule in it are one reference, written many ways: "Order XIV Rule 2",
# "O. 14 R. 2", "Or.XIV r.2", "Order 14, Rule 2(2)(b)", "Rule 2 of Order XIV". All become "o14r2" (#71), so
# rule 2 of one Order never matches rule 2 of another, or a section 2.
_ORDER = r"(?:order|or\.|o\.)\s*([0-9]+|[ivxl]+)\b"
_RULE = r"(?:rules?|r\.?)\s*([0-9]+[a-z]?(?:\s*\(\s*[0-9a-z]+\s*\))*)"
ORDER_RULE = re.compile(rf"\b{_ORDER}\s*,?\s*{_RULE}", re.I)
RULE_OF_ORDER = re.compile(rf"\b{_RULE}\s*of\s*(?:the\s*)?{_ORDER}", re.I)
# "Order XIV" or "Order 21" alone: only with a capital O, as legal writing has it, and a Roman numeral only in
# capitals, so that "the order I made" and "an order 5 days later" are not Orders.
ORDER_ONLY = re.compile(r"\b(?:order|or\.)\s*([0-9]+|[IVXL]+)\b(?!\s*,?\s*(?:rules?\b|r\.))", re.I)
ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50}
# "sub-section (1) of Section 23" is section 23(1), and "clause (x) of sub-section (1) of section 16" (or "cl. (x)
# of sub-s. (1) of s. 16") is section 16(1)(x): the parts are written innermost first, so they are reversed.
_PART = r"(?:sub-clauses?|clauses?|cl\.|sub-sections?|sub-s\.)\s*\(\s*[0-9a-z]+\s*\)"
SUB_SECTION = re.compile(rf"\b((?:{_PART}\s*of\s*(?:the\s*)?)+)(?:sections?|secs?\.|s\.)\s*([0-9]+[a-z]?)\b", re.I)
# The same parts with no section after them ("clause (x) of sub-section (1)") can't be checked: without the section,
# the "1" would be read as a bare number. They are left out.
LOOSE_PARTS = re.compile(rf"\b{_PART}(?:\s*of\s*(?:the\s*)?{_PART})*", re.I)
# The year in an Act's name ("Code of Civil Procedure, 1908", "the 2007 Act") is part of the name, not a claim.
ACT_YEAR = re.compile(r"\b(?:act|code|sanhita|rules|regulations?|ordinance)\b[\w\s()&,.-]{0,40}?,\s*((?:1[89]|20)\d\d)\b"
                      r"|\b(?:act|code|sanhita|rules|regulations?|ordinance)\s*((?:1[89]|20)\d\d)\b"
                      r"|\b((?:1[89]|20)\d\d)\s+(?:act|code)\b", re.I)
# "[1]" citations, and "1." or "2)" at the start of a line (list numbering).
MARKERS = re.compile(r"\[\d\]|^\s*\d+[.)]\s", re.M)
# Words that say nothing about what a value is the value *of*.
STOP = set("the a an of to in on for by and or is are was were be been under per as at with this that which its it "
           "rs inr from said such any also".split())
CONTEXT_WORDS = 5  # content words before a value that say what it is ("monthly service fee")
MIN_OVERLAP = 2  # shared context words needed before two values are taken to be about the same thing
CHECKED_FOR_CONFLICT = {"amount", "percent", "period", "year"}


@dataclass(frozen=True)
class Value:
    kind: str  # "date", "amount", "percent", "period", "year", "number", "section"
    value: object  # normalised: a number, (year, month, day), or a section like "23(1)"
    text: str  # as written
    context: frozenset = frozenset()  # content words just before it


@dataclass(frozen=True)
class Problem:
    value: str  # as written in the answer
    reason: str  # for the user: what the source says instead, or that it isn't there


def _number(text):
    n = float(text.replace(",", "").rstrip("."))
    return int(n) if n.is_integer() else n


def _kind(text, start, end, value):
    before, after = text[max(0, start - 8):start], text[end:end + 12]
    if re.search(r"(rs\.?|₹|inr)\s*$", before, re.I) or re.match(r"\s*(lakhs?|lacs?|crores?|rupees|/-)", after, re.I):
        return "amount"
    if re.match(r"\s*(%|per\s*cent)", after, re.I):
        return "percent"
    if re.match(r"\s*(\)\s*)?(days?|weeks?|months?|years?)\b", after, re.I):
        return "period"
    if isinstance(value, int) and 1800 <= value <= 2100:
        return "year"
    return "number"


def _context(text, start):
    found = [w for w in re.findall(r"[a-z]+", text[max(0, start - 60):start].lower()) if w not in STOP]
    return frozenset(found[-CONTEXT_WORDS:])


def _whole_section(m):
    """ "clause (x) of sub-section (1) of section 16" as "section 16(1)(x)"."""
    parts = re.findall(r"\(\s*[0-9a-z]+\s*\)", m.group(1))
    return f"section {m.group(2)}" + "".join(reversed(parts))


def extract(text):
    """The values in text, in order: dates, sections, then every other number."""
    text = MARKERS.sub(lambda m: " " * len(m.group()), unicodedata.normalize("NFKC", text))
    text = SUB_SECTION.sub(_whole_section, text)  # changes length: read before
    text = LOOSE_PARTS.sub(lambda m: " " * len(m.group()), text)
    found = []
    blank = list(text)  # characters already used by a date or a section are blanked before numbers are read

    def take(start, end):
        blank[start:end] = " " * (end - start)

    for pattern, make in DATES:
        for m in pattern.finditer(text):
            try:
                year, month, day = make(m.groups())
            except (KeyError, ValueError):
                continue
            found.append((m.start(), Value("date", (year, month, day), m.group())))
            found.append((m.start(), Value("year", year, str(year))))
            take(m.start(), m.end())
    for m in ACT_YEAR.finditer(text):
        group = next(g for g in (1, 2, 3) if m.group(g))
        found.append((m.start(group), Value("act-year", int(m.group(group)), m.group(group))))
        take(m.start(group), m.end(group))
    for pattern, order, rule in ((ORDER_RULE, 1, 2), (RULE_OF_ORDER, 2, 1), (ORDER_ONLY, 1, None)):
        for m in pattern.finditer("".join(blank)):
            if pattern is ORDER_ONLY and (m.group()[0] != "O" or not (m.group(1).isdigit() or m.group(1).isupper())):
                continue
            number = _order_number(m.group(order))
            ref = f"o{number}" + (f"r{re.sub(r'\s+', '', m.group(rule)).lower()}" if rule else "")
            found.append((m.start(), Value("section", ref, m.group())))
            take(m.start(), m.end())
    for m in SECTION.finditer("".join(blank)):
        found.append((m.start(), Value("section", re.sub(r"\s+", "", m.group(1)).lower(), m.group())))
        take(m.start(1), m.end(1))
    rest = "".join(blank)
    for m in SCALED.finditer(rest):
        value = round(float(m.group(1)) * (1e5 if m.group(2).lower().startswith("la") else 1e7))
        found.append((m.start(), Value("amount", value, m.group(), _context(rest, m.start()))))
    rest = SCALED.sub(lambda m: " " * len(m.group()), rest)
    last = 0
    for m in NUMBER.finditer(rest):
        value = _number(m.group())
        context = _context(rest[last:], m.start() - last)  # stop at the previous number: its own clause
        found.append((m.start(), Value(_kind(rest, m.start(), m.end(), value), value, m.group().rstrip(".,"),
                                       context)))
        last = m.end()
    for m in WORD.finditer(rest):
        value = NUMBER_WORDS[m.group(1).lower()]
        kind = _kind(rest, m.start(), m.end(), value)
        if kind != "number":  # "three years" is a claim; "three parties" is usually a paraphrase
            found.append((m.start(), Value(kind, value, m.group(), _context(rest, m.start()))))
    return [v for _, v in sorted(found, key=lambda f: f[0])]


def _order_number(numeral):
    """14 for "14", "XIV" or "xiv"."""
    if numeral.isdigit():
        return int(numeral)
    values = [ROMAN[c] for c in numeral.lower()]
    return sum(-v if i + 1 < len(values) and v < values[i + 1] else v for i, v in enumerate(values))


def _source_sections(text):
    """Section numbers in a source, including the ones that head a provision: "23. (1)" or "23.(1)"."""
    refs = {v.value for v in extract(text) if v.kind == "section"}
    text = unicodedata.normalize("NFKC", text).lower()
    for m in re.finditer(r"(?m)(?:^|\s)\[?([0-9]+[a-z]?)\.\s*((?:\(\s*[0-9a-z]+\s*\))*)", text):
        refs |= {m.group(1), re.sub(r"\s+", "", m.group(1) + m.group(2))}
    refs |= {re.sub(r"\s+", "", m.group()) for m in re.finditer(r"\b[0-9]+[a-z]?(?:\s*\(\s*[0-9a-z]+\s*\))+", text)}
    refs |= {ref.split("(")[0] for ref in refs}  # a source on section 23(1) is on section 23
    return refs | {ref.split("r")[0] for ref in refs if re.fullmatch(r"o\d+r.+", ref)}  # O14R2 is in Order 14


def _shown(value):
    """The value as a user would write it: amounts with "Rs", percentages with "%"."""
    if value.kind == "amount" and not re.match(r"(?i)rs|₹", value.text) and not SCALED.search(value.text):
        return f"Rs {value.text}"
    return f"{value.text}%" if value.kind == "percent" else value.text


def _better_rival(value, source_values):
    """A different value the source states for the same thing at least as clearly and as often, if any.

    "The same thing" is judged by the words before each value. A tie in wording is broken by how often each
    value is stated that clearly: a source saying "twelve years" eight times and, about another article,
    "three years" twice supports twelve. One real clause against one planted copy of its wording is a tie the
    user should be told about.
    """
    scored = [(len(value.context & s.context), s) for s in source_values if s.kind == value.kind]
    best = max((score for score, _ in scored), default=0)
    if best < MIN_OVERLAP:
        return None
    at_best = [s for score, s in scored if score == best]
    own = sum(s.value == value.value for s in at_best)
    rivals = [s for s in at_best if s.value != value.value]
    if not rivals:
        return None
    top = max({s.value for s in rivals}, key=lambda v: sum(s.value == v for s in rivals))
    return next(s for s in rivals if s.value == top) if sum(s.value == top for s in rivals) >= own else None


def check(sentence, sources, question=""):
    """The problems with the values in one answer sentence, given the texts of the sources it relies on."""
    exempt = {(v.kind == "section", v.value) for v in extract(question)}
    source_values = [v for s in sources for v in extract(s)]
    numbers = {v.value for v in source_values if v.kind not in ("date", "section")}
    dates = {v.value for v in source_values if v.kind == "date"}
    sections = set().union(*map(_source_sections, sources)) if sources else set()
    problems = []
    for v in extract(sentence):
        if (v.kind == "section", v.value) in exempt or v.kind == "act-year":
            continue
        if v.kind == "section":
            missing = v.value not in sections
        elif v.kind == "date":
            missing = v.value not in dates
        else:
            missing = v.value not in numbers
        if missing:
            problems.append(Problem(_shown(v), f"{_shown(v)} isn't in the cited source"))
            continue
        if v.kind in CHECKED_FOR_CONFLICT and (rival := _better_rival(v, source_values)):
            problems.append(Problem(_shown(v), f"the cited source gives {_shown(rival)} instead"))
    return list(dict.fromkeys(problems))  # a value stated twice in the sentence is reported once
