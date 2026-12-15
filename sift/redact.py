"""PII redaction.

Mechanical masking of the things that are unambiguously sensitive and can be
recognized by shape: emails, API keys, IBANs, SSNs, phone numbers and card
numbers (card candidates are confirmed with a Luhn check before masking, so
ordinary long numbers in a document are left alone).
"""
import re

PATTERNS = [
    ("api_key", re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|"
                           r"AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b")),
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}[ ]?[A-Z0-9]{0,4}\b")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("phone", re.compile(r"(?<!\d)(?:\+\d{7,15}|\(\d{2,4}\)[ -]?\d{3,4}[ -]?\d{3,4})(?!\d)")),
    ("card", re.compile(r"\b(?:\d[ -]?){12,18}\d\b")),
]


def luhn(number):
    digits = [int(c) for c in number if c.isdigit()]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def redact(text):
    """Return (redacted text, {kind: count})."""
    counts = {}

    def bump(kind):
        counts[kind] = counts.get(kind, 0) + 1
        return f"[REDACTED:{kind}]"

    for kind, rx in PATTERNS:
        def sub(match, kind=kind):
            if kind == "card" and not luhn(match.group(0)):
                return match.group(0)
            return bump(kind)
        text = rx.sub(sub, text)
    return text, counts
