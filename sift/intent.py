"""Plain-language intents: the chat works without slash commands.

Deterministic and free. A broad set of phrasings maps onto the same handlers
the commands use, in priority order (a math check before a safety check, an
edit instruction before a question). Anything that matches nothing is just a
question, which already goes to the document pipeline.
"""
import re

FILLER = re.compile(r"^(?:hey|hi|hello|ok|okay|so|now|please|kindly|can you|could you|would you|"
                    r"will you|i want you to|i need you to|i'd like you to|let's|lets)\s+", re.I)

RULES = [
    ("prove", [
        r"\b(?:prove|reconcile|validate|cross[- ]check)\b",
        r"\b(?:check|verify|confirm)\b.{0,40}\b(?:math|numbers?|arithmetic|totals?|adds? up|balance)\b",
        r"\bdo(?:es)? (?:it|these|the numbers?|the totals?) add up\b",
        r"\binvariants?\b",
    ]),
    ("edit", [
        r"^(?:change|update|set|rename|replace|bump|switch|modify|adjust|rewrite)\b",
        r"\b(?:change|update|set|replace)\b.{0,60}\b(?:to|from)\b.{0,30}\b(?:net-?\d+|terms|spec|units?)\b",
    ]),
    ("redact", [
        r"\b(?:redact|mask|anonymi[sz]e|scrub|sanitize)\b",
        r"\bremove\b.{0,25}\b(?:pii|personal|sensitive)\b",
        r"\b(?:hide|strip)\b.{0,25}\b(?:pii|personal data|emails?|cards?|secrets?)\b",
    ]),
    ("guard", [
        r"\b(?:injection|jailbreak|poison(?:ed)?|tamper\w*)\b",
        r"\b(?:suspicious|malicious|hidden|unsafe|hostile)\b",
        r"\bsafe to (?:open|process|read|use)\b",
        r"\bis (?:this|it|that)\b.{0,30}\bsafe\b",
        r"\bhidden (?:instructions?|text)\b",
    ]),
    ("audit", [
        r"\b(?:audit|completeness|complete(?:ness)? check)\b",
        r"\b(?:missing|absent|incomplete)\b",
        r"\bnot (?:there|included|present)\b",
        r"\bwhat(?:'s| is| are)\b.{0,20}\b(?:missing|not there)\b",
        r"\bgaps?\b",
    ]),
    ("fetch", [
        r"\bsection\s+(\d+(?:\.\d+)*)",
        r"\b(\d+\.\d+(?:\.\d+)*)\b.{0,25}\b(?:say|says|mean|means|about|cover)\b",
        r"\b(?:show|quote|find|look up)\b.{0,25}\bsection\b",
    ]),
    ("state", [
        r"\b(?:effective|in force|currently|current|latest|as of)\b",
        r"\b(?:override|supersed\w+|precedence|which (?:one )?(?:wins|applies))\b",
        r"\b(?:amendment|waiver)s? (?:chain|history)\b",
    ]),
    ("extract", [
        r"\b(?:extract|pull out|collect|identify)\b\s+(?:me\s+)?(?:the\s+)?(?:fields?\s+|values?\s+)?(.+)",
        r"^(?:get|grab|list|find|return|give me)\b\s+(?:me\s+)?(?:the\s+)?(.+)",
        r"\bwhat (?:are|is) the (?:fields?|values?)\b",
    ]),
]

COMPILED = [(name, [re.compile(p, re.I) for p in pats]) for name, pats in RULES]


def normalize(text):
    t = (text or "").strip()
    while True:
        n = FILLER.sub("", t)
        if n == t:
            return t
        t = n


def _arg(name, t, m):
    if m.groups() and m.lastindex and m.group(m.lastindex):
        arg = m.group(m.lastindex).strip(" .?!:")
        if name == "extract":
            arg = re.split(r"\s+(?:from|in|of|out of|across)\b", arg)[0]
        return arg
    if name == "prove":
        i, j = t.find("{"), t.rfind("}")
        return t[i:j + 1] if 0 <= i < j else ""
    if name == "state":
        q = re.sub(r"^(?:what(?:'s| is)|what are|which)\s+(?:the\s+)?", "", t, flags=re.I)
        q = re.sub(r"\b(?:current|effective|in force|latest|as of)\b\s*", "", q, flags=re.I)
        return q.strip(" ?.!:")
    return ""


def detect(text):
    """(intent, argument) for a plain-language message, or (None, '')."""
    t = normalize(text)
    if not t:
        return None, ""
    for name, patterns in COMPILED:
        for rx in patterns:
            m = rx.search(t)
            if not m:
                continue
            if name == "prove" and "{" not in t:
                continue  # nothing to prove a value from: it is just a question
            return name, _arg(name, t, m)
    return None, ""


def as_command(text):
    """Rewrite a natural instruction into its slash-command form, if any."""
    name, arg = detect(text)
    return f"/{name} {arg}".strip() if name else None


EDIT = re.compile(r"^(?:please\s+)?(?:change|update|set|rename|replace|bump|switch|modify|adjust)\b", re.I)


def is_edit_instruction(text):
    return bool(EDIT.match((text or "").strip()))
