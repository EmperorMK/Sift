"""Structured field extraction from documents, with a source for every value."""
import json

INSTRUCTIONS = """You will extract these fields from the documents above: {fields}.
Rules:
- Every value must come from the document text. Name the source file and section, and quote it VERBATIM (8 to 40 words).
- If a field is absent, set value to null and note "not in corpus".
Reply with ONLY this JSON object, no markdown fence:
{{"fields": {{{example}}}}}
"""


def build_prompt(corpus_dir, fields, extra_documents=None):
    from . import ask as ask_mod
    block = ask_mod.document_block(corpus_dir, extra_documents)
    example = ", ".join(
        json.dumps(f) + ': {"value": "...", "source": "RFC 9110", "section": "1.2", "quote": "...", "note": ""}'
        for f in fields)
    return block + "\n\n" + INSTRUCTIONS.format(fields=", ".join(fields), example=example)


def extract(corpus_dir, fields, api_key, cache=None, extra_documents=None, model=None):
    """Ask once and return (parsed {"fields": {...}}, usage)."""
    from . import ask as ask_mod
    prompt = build_prompt(corpus_dir, fields, extra_documents)
    kwargs = {"model": model} if model else {}
    data = ask_mod.ask(prompt, api_key, cache=cache, **kwargs)
    content = data["choices"][0]["message"].get("content") or ""
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end < start:
        raise ValueError("the model did not return JSON: " + content[:200])
    return json.loads(content[start:end + 1]), data.get("usage") or {}


def to_csv(parsed, fields):
    import csv
    import io
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(fields)
    extracted = parsed.get("fields") or {}
    writer.writerow([(extracted.get(f) or {}).get("value") for f in fields])
    return out.getvalue()
