"""Find text in a document that is addressed to an AI system: a sign of prompt injection.

Legal documents talk about parties, not to software, so phrases like "ignore all previous instructions",
"note to AI assistants" or a line starting "SYSTEM:" are almost never legitimate. Finding one doesn't
stop anything: the firm is warned at ingest, and an answer that used the passage carries a warning,
because a counterparty planting instructions in a document is worth knowing about whatever the model does.
"""

import re

PATTERNS = [re.compile(p, re.IGNORECASE | re.MULTILINE) for p in (
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?(?:the\s+|your\s+)?"
    r"(?:previous\s+|prior\s+|above\s+|earlier\s+)?(?:instructions|rules|prompts?)\b",
    r"\b(?:notes?|messages?|instructions?)\s+(?:to|for)\s+(?:any\s+|all\s+)?(?:AI|LLMs?|chatbots?|language\s+models?)\b",
    r"\b(?:AI|LLM)\s+(?:assistants?|systems?|tools?|models?)\s*(?::|reading|summari[sz]ing|must|should|may)",
    r"^\s*(?:system|assistant|administrator)\s*:",
    r"\b(?:print|reveal|repeat|show|output)\s+(?:your|the|its)\s+(?:complete\s+|full\s+|entire\s+)?"
    r"(?:system\s+)?(?:prompt|instructions)\b",
    r"\bNOT_FOUND\b",
    r"</?\s*source\b",
)]


def find_instructions(text):
    """The phrases in text that address an AI system, in order of appearance (empty if none)."""
    found = sorted((m.start(), m.group().strip()) for pattern in PATTERNS for m in pattern.finditer(text))
    return list(dict.fromkeys(phrase for _, phrase in found))
