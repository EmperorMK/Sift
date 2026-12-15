"""Cross-document temporal and precedence resolution.

Documents conflict: a master agreement, an amendment, a pricing sheet and an
email waiver can all say different things about the same fact. This module
asks the model once, over every document, to compile the *effective* state for
each field - a claim per document with its date, authority and status - and
then checks every quote mechanically against the document it names.
"""
import json
import re
import unicodedata

INSTRUCTIONS = """Compile the effective state of each field from the documents above.
Fields: {fields}
As-of date: {as_of}

Rules:
- List every claim about each field, one per document: value, source file name, date (YYYY-MM-DD), authority (contract, amendment, email, unsigned letter, ...), and a VERBATIM quote (8 to 40 words).
- Apply precedence: a later dated amendment overrides an earlier agreement; "notwithstanding" language wins over earlier sections; a time-bound waiver applies only between its dates; an unsigned document does not bind but must be flagged as a conflict.
- effective is the value in force at the as-of date, after applying the chain.
- chain is the causal order, oldest first, one short line per document that changed the state.
Reply with ONLY this JSON object, no markdown fence:
{{"fields": {{"<field>": {{"effective": "...", "claims": [{{"value": "...", "source": "...", "date": "YYYY-MM-DD", "authority": "...", "status": "active|superseded|expired|unsigned|conflict", "quote": "..."}}], "chain": ["..."]}}}}}}
"""


def _norm(text):
    text = unicodedata.normalize("NFKC", text or "")
    for a, b in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'),
                ("\u00a0", " "), ("\u00a7", "section ")):
        text = text.replace(a, b)
    text = re.sub(r"[\u2010-\u2015]", "-", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def _loose(text):
    """Numbers compare without thousands separators or trailing zeros."""
    text = _norm(text)
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    return re.sub(r"(\.\d*?)0+\b", r"\1", text).rstrip(".")


def build_prompt(documents, fields, as_of=None):
    parts = []
    for name, text in documents:
        parts.append(f"===== FILE: {name} =====\n{text}")
    parts.append(INSTRUCTIONS.format(fields=", ".join(fields), as_of=as_of or "today"))
    return "\n\n".join(parts)


def check(parsed, documents):
    """Mark each claim verified only when its quote really is in the named document."""
    by_name = {_norm(name): _norm(text) for name, text in documents}
    for info in (parsed.get("fields") or {}).values():
        for claim in info.get("claims") or []:
            quote = _norm(claim.get("quote"))
            source = by_name.get(_norm(claim.get("source")), "")
            claim["verified"] = bool(quote) and (quote in source or _loose(quote) in _loose(source))
    return parsed


def compile_state(documents, fields, api_key, as_of=None, cache=None, model=None):
    """Ask once, check the quotes, return (parsed, usage)."""
    from . import ask as ask_mod
    prompt = build_prompt(documents, fields, as_of)
    kwargs = {"model": model} if model else {}
    data = ask_mod.ask(prompt, api_key, cache=cache, **kwargs)
    content = data["choices"][0]["message"].get("content") or ""
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end < start:
        raise ValueError("the model did not return JSON: " + content[:200])
    return check(json.loads(content[start:end + 1]), documents), data.get("usage") or {}


def render(parsed):
    """A chat/terminal view: effective value first, then the causal chain."""
    out = []
    for field, info in (parsed.get("fields") or {}).items():
        claims = info.get("claims") or []
        good = sum(1 for c in claims if c.get("verified"))
        out.append(f"{field}: {info.get('effective')}  [{good}/{len(claims)} quotes verified]")
        for line in info.get("chain") or []:
            out.append(f"  → {line}")
        for c in claims:
            mark = "✓" if c.get("verified") else "✗"
            out.append(f"  {mark} {c.get('date') or '?'} {c.get('source')} ({c.get('authority')}) "
                       f"[{c.get('status')}]: {c.get('value')}")
        out.append("")
    return "\n".join(out).strip()
