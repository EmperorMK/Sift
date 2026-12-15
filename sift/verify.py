"""Mechanically verify citations in an answer against the corpus.

For every citation: the cited RFC must be in the corpus, its section heading
must exist in that RFC, and the quote must appear verbatim (whitespace and
hard-wrap hyphens normalized).
"""
import json
import os
import re


def norm(s):
    # RFCs hard-wrap long words with a hyphen ("ack-\neliciting"); rejoin them.
    s = re.sub(r"-\s+", "-", s)
    return re.sub(r"\s+", " ", s).strip()


def load_answer(path):
    raw = open(path, encoding="utf-8").read().strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    return json.loads(raw[start:end + 1])


def rfc_file(corpus_dir, rfc):
    m = re.match(r"RFC\s*(\d+)", rfc, re.I)
    if not m:
        return None
    path = os.path.join(corpus_dir, f"rfc{m.group(1)}.txt")
    return path if os.path.exists(path) else None


def section_exists(text, section):
    section = str(section).strip().rstrip(".")
    if not section:
        return False
    return bool(re.search(rf"^\s*{re.escape(section)}\.?\s+\S", text, re.M))


def quote_exists(text, quote):
    quote = norm(quote)
    return bool(quote) and quote in norm(text)


def verify(corpus_dir, answer, extra_documents=None):
    """Yields (question_id, rfc, section, status, reasons).

    Citations to documents supplied in the conversation are checked against
    their own text instead of being failed as "not in the corpus".
    """
    extra = {(n or "").lower(): t for n, t in (extra_documents or [])}
    for a in answer.get("answers", []):
        aid = a.get("id")
        cites = a.get("citations") or []
        if not cites:
            yield aid, None, None, "FAIL", ["no citations"]
            continue
        for c in cites:
            name = c.get("rfc", "")
            path = rfc_file(corpus_dir, name)
            if not path:
                doc = extra.get((name or "").lower()) or extra.get((name or "").split("/")[-1].lower())
                if doc is None:
                    yield aid, name, c.get("section"), "FAIL", ["rfc-not-in-corpus"]
                    continue
                ok = quote_exists(doc, c.get("quote", ""))
                yield (aid, name, c.get("section"), "PASS" if ok else "FAIL",
                       [] if ok else ["quote-not-found"])
                continue
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
            reasons = []
            if not section_exists(text, c.get("section", "")):
                reasons.append("section-missing")
            if not quote_exists(text, c.get("quote", "")):
                reasons.append("quote-not-found")
            yield aid, c.get("rfc"), c.get("section"), ("PASS" if not reasons else "FAIL"), reasons
