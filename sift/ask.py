"""Build the single prompt and make the one API request."""
import hashlib
import json
import os
import urllib.request

from . import guard

API = "https://api.subq.ai/v1/chat/completions"
DEFAULT_MODEL = "subq-savant-1.4"

INSTRUCTIONS = """
You will answer {n} questions about the documents above.
Rules:
- Base every claim only on the document text.
- Earlier messages are context only: answer the current message and never repeat or quote the conversation.
- For each answer, give the answer in prose, then cite specific passages.
- Each citation must name the source file (for example RFC 9110), a section
  number, and a VERBATIM quote of 8 to 40 words copied exactly from it.
- If a section is not in the documents, say so instead of inventing it.
- If the answer is not in the documents, say "not in corpus".

Reply with ONLY this JSON object, no markdown fence:
{{"answers": [{{"id": 1, "answer": "...", "citations": [{{"rfc": "RFC 9110", "section": "15.5.20", "quote": "..."}}]}}]}}
Every id from 1 to {n} must appear exactly once.

Questions:
{qtext}
"""


def load_questions(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def document_block(corpus_dir, extra_documents=None):
    """The whole corpus and any attached documents, as FILE-marked text."""
    parts = []
    for name in sorted(os.listdir(corpus_dir)):
        if name.endswith(".txt"):
            with open(os.path.join(corpus_dir, name), encoding="utf-8", errors="replace") as f:
                parts.append(f"===== FILE: {name} =====\n{f.read()}")
    for name, text in extra_documents or []:
        parts.append(guard.wrap(name, text))
    return "\n\n".join(parts)


def build_prompt(corpus_dir, questions, extra_documents=None):
    """The whole corpus, any attached documents, and the questions, as one prompt.

    extra_documents is [(name, text)] - for example a document a user sent over
    Telegram. It is appended after the corpus with the same file markers, so
    the model treats it as one more source.
    """
    parts = [document_block(corpus_dir, extra_documents)]
    qtext = "\n".join(f"{q['id']}. {q['question']}" for q in questions)
    parts.append(INSTRUCTIONS.format(n=len(questions), qtext=qtext))
    return "\n\n".join(parts)


def cache_key(model, prompt, image_uri=None):
    h = hashlib.sha256()
    h.update(model.encode())
    h.update(b"\0")
    h.update(prompt.encode())
    if image_uri:
        h.update(b"\0")
        uris = image_uri if isinstance(image_uri, (list, tuple)) else [image_uri]
        h.update("\0".join(uris).encode())
    return "ask:" + h.hexdigest()


def ask(prompt, api_key, model=DEFAULT_MODEL, max_tokens=32000, reasoning_effort="high",
        timeout=3600, image_uri=None, cache=None):
    """One request. Returns the parsed API response, from the cache when warm."""
    key = cache_key(model, prompt, image_uri)
    if cache:
        hit = cache.get(key)
        if hit is not None:
            return json.loads(hit)
    content = prompt
    if image_uri:
        uris = image_uri if isinstance(image_uri, (list, tuple)) else [image_uri]
        content = [{"type": "text", "text": prompt}] + [
            {"type": "image_url", "image_url": {"url": u}} for u in uris]
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": max_tokens,
        "reasoning_effort": reasoning_effort,
    }).encode()
    req = urllib.request.Request(API, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + api_key,
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    if cache:
        cache.set(key, json.dumps(data))
    return data
