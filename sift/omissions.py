"""Omission intelligence: audit what must exist but is not in the packet.

Two layers:
- a mechanical scan for structural gaps - page markers that skip numbers,
  exhibits/schedules referenced by name with no matching file in the packet;
- one model pass for semantic gaps (signature blocks for entities the preamble
  never names, disclosures missing for the jurisdiction, holes in dates) where
  every finding must quote the exact sentence that creates the expectation -
  and that quote is checked against the file it claims to come from.
"""
import re

AUDIT = """Audit this document packet for what is MISSING - not what is there.
File list: {names}
Mechanical findings so far: {gaps}

Documents:
{texts}

Look for: referenced exhibits, schedules, annexes or addenda that are not in the packet; skipped pages; a signature block for an entity the preamble never names; mandatory disclosures missing for the jurisdiction the documents name; date ranges with unexplained holes; a document type the packet clearly implies but lacks.

Every finding MUST quote the exact sentence that creates the expectation, verbatim, from one of the documents.
Reply with ONLY JSON:
{{"findings": [{{"kind": "missing-exhibit|page-gap|unsigned|missing-disclosure|other", "expected": "...", "why": "...", "quote": "...", "source": "<file name>", "severity": "high|medium|low"}}]}}
"""


def _norm(text):
    return re.sub(r"\s+", " ", text or "").strip().lower()


def scan_structure(documents):
    """Mechanical gaps: page-marker holes and exhibits referenced but absent."""
    gaps = []
    for name, text in documents:
        marks = [(int(a), int(b)) for a, b in
                 re.findall(r"page\s+(\d+)\s+of\s+(\d+)", text or "", re.I)]
        if marks:
            total = max(b for _, b in marks)
            seen = {a for a, _ in marks}
            missing = [n for n in range(1, total + 1) if n not in seen]
            if missing:
                gaps.append({"kind": "pages", "source": name,
                             "detail": f"markers claim {total} pages; not seen: "
                                       + ", ".join(str(n) for n in missing[:20])})
    names = _norm(" ".join(n for n, _ in documents))
    refs = set()
    for _, text in documents:
        refs.update(re.findall(r"exhibit\s+([A-Z])\b", text or "", re.I))
    for ref in sorted(refs):
        if not re.search(rf"exhibit[ _-]?{ref.lower()}\b", names):
            gaps.append({"kind": "exhibit", "exhibit": ref,
                         "detail": f"Exhibit {ref} is referenced but no file in the packet is named for it"})
    return gaps


def build_prompt(documents, gaps):
    names = "\n".join(f"- {n}" for n, _ in documents)
    texts = "\n\n".join(f"===== FILE: {n} =====\n{t}" for n, t in documents)
    gap_text = "; ".join(g["detail"] for g in gaps) or "(none)"
    return AUDIT.format(names=names, gaps=gap_text, texts=texts)


def check(findings, documents):
    """A finding stands only if its quote is really in the file it names."""
    by_name = {_norm(n): _norm(t) for n, t in documents}
    names = _norm(" ".join(n for n, _ in documents))
    for f in findings:
        quote = _norm(f.get("quote"))
        source = by_name.get(_norm(f.get("source")), "")
        f["verified"] = bool(quote) and quote in source
        exhibit = re.search(r"exhibit\s+([A-Z])\b", f"{f.get('expected')} {f.get('why')}", re.I)
        if exhibit:
            f["still_missing"] = not re.search(rf"exhibit[ _-]?{exhibit.group(1).lower()}\b", names)
    return findings


def audit(documents, api_key, cache=None, model=None):
    """Return (structural gaps, verified semantic findings, usage)."""
    from . import ask as ask_mod
    gaps = scan_structure(documents)
    kwargs = {"model": model} if model else {}
    data = ask_mod.ask(build_prompt(documents, gaps), api_key, cache=cache, **kwargs)
    content = data["choices"][0]["message"].get("content") or ""
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end < start:
        raise ValueError("the model did not return JSON: " + content[:200])
    import json
    findings = json.loads(content[start:end + 1]).get("findings") or []
    return gaps, check(findings, documents), data.get("usage") or {}


def render(gaps, findings):
    out = ["Structural gaps:"]
    out += [f"  ! {g['detail']} ({g.get('source') or 'packet'})" for g in gaps] or ["  none"]
    out.append("Semantic findings:")
    if not findings:
        out.append("  none")
    for f in findings:
        mark = "✓" if f.get("verified") else "✗ quote not found"
        extra = ""
        if "still_missing" in f:
            extra = " [exhibit still absent]" if f["still_missing"] else " [exhibit present]"
        out.append(f"  {mark} [{f.get('severity')}] {f.get('kind')}: {f.get('expected')}{extra}")
        out.append(f"      {f.get('why')}")
        out.append(f"      from {f.get('source')}: \"{(f.get('quote') or '')[:120]}\"")
    return "\n".join(out)
