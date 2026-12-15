"""Shared ask + verify pipeline used by the chat surfaces (Telegram)."""
import io
import json

MAX_REPLY = 3500


def extract_text(mime, filename, data):
    """Best-effort text from a document. None when the format is not readable."""
    mime = (mime or "").lower()
    name = (filename or "").lower()
    if mime.startswith("text/") or mime in ("application/json", "application/xml") or name.endswith((".txt", ".md", ".json", ".csv")):
        return data.decode("utf-8", errors="replace")
    if mime == "application/pdf" or name.endswith(".pdf"):
        try:
            import pypdf
        except ImportError:
            return None
        reader = pypdf.PdfReader(io.BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    return None


def unpack_zip(data, limit=20):
    """Zip bytes -> [(name, text)] for the entries we can read."""
    import io
    import mimetypes
    import zipfile
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            if info.is_dir() or len(out) >= limit:
                continue
            try:
                entry = z.read(info)
            except Exception:  # noqa: BLE001 - skip unreadable entries
                continue
            text = extract_text(mimetypes.guess_type(info.filename)[0] or "", info.filename, entry)
            if text is not None:
                out.append((info.filename, text))
    return out


def format_reply(question, answer, verified, total, limit=MAX_REPLY):
    prefix = f"Q: {question}\n\n"
    suffix = f"\n\n[{verified}/{total} citations verified]"
    text = prefix + answer + suffix
    if len(text) <= limit:
        return text
    keep = max(0, limit - len(prefix) - len(f"\n\n…{suffix}"))
    return prefix + answer[:keep] + f"\n\n…{suffix}"


def answer_question(text, config, corpus_dir, extra_documents=None, image_uri=None, cache=None, record=None):
    """Run the one-shot ask + verify pipeline for one chat message.

    record, when a dict, is filled with the question, usage, parsed answer and
    verification score so the chat surface can serve /verify and /report.
    """
    from . import ask as ask_mod
    from . import verify as verify_mod
    try:
        prompt = ask_mod.build_prompt(corpus_dir, [{"id": 1, "question": text}],
                                      extra_documents=extra_documents)
        data = ask_mod.ask(prompt, config["subq_key"], image_uri=image_uri, cache=cache)
        if record is not None:
            record.update(question=text, usage=data.get("usage") or {})
        content = data["choices"][0]["message"].get("content") or ""
        start, end = content.find("{"), content.rfind("}")
        if start < 0 or end < start:
            return format_reply(text, content[:2000], 0, 0)
        parsed = json.loads(content[start:end + 1])
        answer = (parsed.get("answers") or [{}])[0]
        rows = list(verify_mod.verify(corpus_dir, parsed, extra_documents))
        good = sum(1 for r in rows if r[3] == "PASS")
        if record is not None:
            record.update(parsed=parsed, verified=good, total=len(rows))
        return format_reply(text, answer.get("answer", ""), good, len(rows))
    except Exception as e:  # noqa: BLE001 - reply with the reason, never crash the surface
        return format_reply(text, f"error: {e}", 0, 0)


import re

IDENTITY = ("I'm Sift - a document-intelligence assistant made by Emperor M.K (AuxloXYZ). I'm an AI "
            "model running on SubQ Savant, made by Subquadratic. I read long documents in one shot and "
            "check every citation against the source. Ask me about the RFC corpus, or send a document "
            "with a question.")

IDENTITY_RE = re.compile(r"\b(who (made|built|created) you|who are you|what are you|your name|"
                         r"what is your purpose|what do you do)\b", re.I)


def is_identity_question(text):
    """Identity is answered from a fixed line: the model's own name leaks otherwise."""
    return bool(IDENTITY_RE.search(text or ""))


CHAT_PERSONA = (
    "You are Sift, a document-intelligence assistant in Telegram. You read long documents in one "
    "shot and check citations. You can also chat normally."
)


def is_document_question(text, api_key, cache=None):
    """Route a message: True for a question about documents/code, False for chit-chat."""
    import re
    from . import ask as ask_mod
    prompt = ("Decide whether the user's message is a question about documents, RFCs, protocols, code "
              "or attached files (DOC), or casual conversation: a greeting, thanks, small talk, or a "
              "question about the assistant itself (CHAT). Reply with exactly one word.\n\nMessage: " + text)
    try:
        # 64 tokens, not 8: reasoning tokens are spent before the one-word answer.
        data = ask_mod.ask(prompt, api_key, max_tokens=64, reasoning_effort="low", cache=cache)
        content = (data["choices"][0]["message"].get("content") or "").upper()
        match = re.search(r"\b(DOC|CHAT)\b", content)
        if match:
            return match.group(1) == "DOC"
    except Exception:  # noqa: BLE001 - fall through to the default
        pass
    return True  # when in doubt, treat it as a document question


def chat_reply(text, api_key, cache=None):
    """A short natural reply for chit-chat, without loading the corpus."""
    from . import ask as ask_mod
    prompt = (CHAT_PERSONA + "\n\nRules: answer in first person, 2-3 sentences. Your name is Sift - "
              "never claim to be SubQ, Savant or made by Subquadratic. If asked what you do, say you read "
              "long documents in one shot and verify every citation against the source. If the user seems "
              "to want a document answer, tell them to ask about the RFC corpus or send the document."
              "\n\nUser: " + text)
    try:
        data = ask_mod.ask(prompt, api_key, max_tokens=400, reasoning_effort="low", cache=cache)
        return (data["choices"][0]["message"].get("content") or "").strip() or INTRO_FALLBACK
    except Exception as e:  # noqa: BLE001
        return f"error: {e}"


INTRO_FALLBACK = "I'm Sift - ask me about the RFC corpus, or send a document and a question."
