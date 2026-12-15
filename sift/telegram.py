"""Telegram Bot API surface for Sift.

Long polling only: no public URL, no webhook, no verification. Create a bot
with @BotFather and pass its token.

Configuration (environment):
  SIFT_TG_TOKEN   the bot token (SIFT_BOT_TOKEN and TELEGRAM_TOKEN also work)
  SUBQ_KEY        the SubQ API key
"""
import base64
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

API = "https://api.telegram.org/bot{token}/{method}"
FILE = "https://api.telegram.org/file/bot{token}/{path}"

INTRO = (
    "Hi, I'm Sift - one-shot long-context document intelligence.\n\n"
    "Ask me about the RFC corpus and I answer with citations checked against the source text. "
    "Send a document and I read it alongside the corpus; send an image and I look at it.\n\n"
    "Every answer ends with [verified/total citations verified].\n\n"
    "/fetch <rfc numbers>   download RFCs into the corpus\n"
    "/ask <question>        force a corpus answer\n"
    "/extract <fields>      pull structured fields out of the corpus\n"
    "/state <fields>        effective truth across conflicting docs\n"
    "/prove <json>          prove values with executable invariants\n"
    "/audit                 find what's missing from the corpus\n"
    "/guard                 scan the corpus for injection payloads\n"
    "/cost                  per-route compute telemetry\n"
    "/correct <expected>    turn the last answer into a regression test\n"
    "/golden                run the regression set\n"
    "/edit (docx/xlsx) old => new, or Sheet!A1=42 - sends the edited file back\n"
    "/redact <text>         mask PII (or caption a document /redact)\n"
    "/verify                check the last answer's citations\n"
    "/report                tokens and verification of the last answer\n"
    "/start, /help          this message"
)


def normalize_command(text):
    """'/Start@usesiftbot now' -> '/start'."""
    word = (text or "").strip().split()[0].lower() if (text or "").strip() else ""
    return word.split("@")[0]


def set_commands(token, opener=urllib.request.urlopen):
    """Publish the command menu Telegram shows when the user types '/'."""
    try:
        api(token, "setMyCommands", {"commands": json.dumps([
            {"command": "start", "description": "what Sift can do"},
            {"command": "help", "description": "same as /start"},
            {"command": "fetch", "description": "download RFCs into the corpus"},
            {"command": "ask", "description": "ask the corpus a question"},
            {"command": "extract", "description": "pull structured fields out of the corpus"},
            {"command": "redact", "description": "mask PII in text or a document"},
            {"command": "verify", "description": "check the last answer"},
            {"command": "report", "description": "tokens and verification"},
        ])}, opener=opener)
    except Exception:  # noqa: BLE001 - the menu is cosmetic
        pass


def api(token, method, payload=None, opener=urllib.request.urlopen, timeout=60):
    url = API.format(token=token, method=method)
    data = urllib.parse.urlencode(payload).encode() if payload else None
    req = urllib.request.Request(url, data=data)
    with opener(req, timeout=timeout) as resp:
        return json.load(resp)


def parse_update(update):
    """Normalize one getUpdates entry, or None when it is not a message we read."""
    msg = update.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    out = {"chat_id": chat_id, "id": msg.get("message_id")}
    if msg.get("text"):
        out.update(type="text", text=msg["text"])
    elif msg.get("document"):
        doc = msg["document"]
        out.update(type="document", file_id=doc.get("file_id", ""), mime=doc.get("mime_type", ""),
                   filename=doc.get("file_name", ""), caption=msg.get("caption", ""))
    elif msg.get("video") or msg.get("animation"):
        vid = msg.get("video") or msg.get("animation")
        out.update(type="video", file_id=vid.get("file_id", ""), mime=vid.get("mime_type", "video/mp4"),
                   caption=msg.get("caption", ""))
    elif msg.get("audio") or msg.get("voice"):
        out.update(type="unsupported")
    elif msg.get("photo"):
        out.update(type="image", file_id=msg["photo"][-1].get("file_id", ""), mime="image/jpeg",
                   caption=msg.get("caption", ""))
    else:
        return None
    return out


def download_file(token, file_id, cache=None, opener=urllib.request.urlopen, chat_id=None, message_id=None):
    """Resolve a Telegram file id to its bytes, through the cache when given.

    Past the getFile cap (20 MB) the bytes come over MTProto when it is
    configured and we know which message carried the file.
    """
    key = "tg-file:" + file_id
    if cache:
        hit = cache.get(key)
        if hit is not None:
            return hit
    try:
        info = api(token, "getFile", {"file_id": file_id}, opener=opener)
        path = info["result"]["file_path"]
        with opener(urllib.request.Request(FILE.format(token=token, path=path)), timeout=120) as resp:
            data = resp.read()
    except urllib.error.HTTPError as e:
        from . import mtproto
        if not (mtproto.available() and chat_id and message_id):
            raise
        try:
            data = mtproto.download_media(token, chat_id, message_id)
        except Exception as me:  # noqa: BLE001
            raise RuntimeError(f"too big for the Bot API ({e}) and MTProto failed: {me}") from me
    if cache:
        cache.set(key, data)
    return data


MEDIA_FIELDS = {"sendPhoto": "photo", "sendVideo": "video", "sendAudio": "audio",
               "sendAnimation": "animation", "sendDocument": "document"}


def media_method(filename):
    """The Bot API method for a file, by extension."""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext in (".jpg", ".jpeg", ".png", ".webp"):
        return "sendPhoto"
    if ext in (".mp4", ".mov", ".mkv"):
        return "sendVideo"
    if ext in (".mp3", ".m4a", ".ogg", ".opus", ".wav"):
        return "sendAudio"
    if ext == ".gif":
        return "sendAnimation"
    return "sendDocument"


def send_media(token, chat_id, filename, data, caption="", opener=urllib.request.urlopen):
    """Upload any media type (multipart), picking the method by extension.

    Files over the Bot API cap go over MTProto first when it is configured.
    """
    from . import mtproto
    if len(data) > mtproto.BOT_API_CAP and mtproto.available():
        try:
            return mtproto.send_media(token, chat_id, filename, data, caption)
        except Exception:  # noqa: BLE001 - fall back to the Bot API, which reports its own error
            pass
    import mimetypes
    method = media_method(filename)
    field = MEDIA_FIELDS[method]
    ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    boundary = "----sift" + uuid.uuid4().hex
    parts = []
    for name, value in (("chat_id", str(chat_id)), ("caption", (caption or "")[:1000])):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
    parts.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
                  f"filename=\"{filename}\"\r\nContent-Type: {ctype}\r\n\r\n").encode()
                 + data + f"\r\n--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        API.format(token=token, method=method), data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with opener(req, timeout=120) as resp:
        return json.load(resp)


def send_document(token, chat_id, filename, data, caption="", opener=urllib.request.urlopen):
    return send_media(token, chat_id, filename, data, caption=caption, opener=opener)


def send_typing(token, chat_id, opener=urllib.request.urlopen):
    try:
        api(token, "sendChatAction", {"chat_id": chat_id, "action": "typing"}, opener=opener)
    except Exception:  # noqa: BLE001 - a typing indicator must never break a reply
        pass


def typing_loop(token, chat_id, stop, opener=urllib.request.urlopen, interval=4):
    """Keep the 'typing...' status alive while a slow answer is being produced."""
    while not stop.is_set():
        send_typing(token, chat_id, opener)
        stop.wait(interval)


def handle_message(msg, config, corpus_dir, cache=None, downloader=None, record=None):
    """Turn one parsed update into a reply."""
    from . import pipeline

    if downloader is None:
        def downloader(file_id, token, cache=None):
            return download_file(token, file_id, cache=cache,
                                  chat_id=msg["chat_id"], message_id=msg["id"])
    if msg["type"] == "text":
        return pipeline.answer_question(msg["text"], config, corpus_dir, cache=cache, record=record)
    if msg["type"] == "document":
        try:
            data = downloader(msg["file_id"], config["tg_token"], cache=cache)
        except Exception as e:  # noqa: BLE001 - a failed download is a reply, not a crash
            return f"could not download that file: {e}"
        if (msg["mime"] or "").endswith("zip") or (msg["filename"] or "").lower().endswith(".zip"):
            try:
                entries = pipeline.unpack_zip(data)
            except Exception as e:  # noqa: BLE001 - a broken zip is a reply, not a crash
                return f"could not open that zip: {e}"
            if not entries:
                return "I couldn't read anything in that zip - it needs text, markdown, JSON, CSV or PDF entries."
            if not (msg["caption"] or "").strip().startswith("/"):
                from . import intent as intent_mod
                raw = (msg["caption"] or "").strip()
                if intent_mod.is_edit_instruction(raw):
                    msg = dict(msg, caption="/edit " + raw)
            if (msg["caption"] or "").strip().lower().startswith("/edit"):
                from . import edit as edit_mod
                instruction = (msg["caption"] or "").strip()[5:].strip()
                if not instruction:
                    return "send the zip with caption /edit <what to change>"
                try:
                    files = edit_mod.suite_from_zip(data)
                    edits = edit_mod.plan_suite(files, instruction, config["subq_key"], cache=cache)
                    out, report = edit_mod.apply_suite(files, edits)
                    sent = 0
                    for name, blob in out.items():
                        if name in files and blob != files[name] and sent < 5:
                            send_document(config["tg_token"], msg["chat_id"], name, blob)
                            sent += 1
                    return edit_mod.render_suite(report)
                except Exception as e:  # noqa: BLE001 - a failed suite edit is a reply, not a crash
                    return f"suite edit failed: {e}"
            if (msg["caption"] or "").lower().startswith("/audit"):
                from . import omissions as omissions_mod
                try:
                    gaps, findings, usage = omissions_mod.audit(entries, config["subq_key"], cache=cache)
                except Exception as e:  # noqa: BLE001
                    return f"audit failed: {e}"
                if record is not None:
                    record.update(usage=usage)
                return omissions_mod.render(gaps, findings)
            question = msg["caption"] or "Summarize these documents and check them against the corpus."
            return pipeline.answer_question(question, config, corpus_dir, extra_documents=entries,
                                            cache=cache, record=record)
        lname = (msg["filename"] or "").lower()
        caption = (msg.get("caption") or "").strip()
        if caption.lower().startswith("/edit") and lname.endswith((".docx", ".xlsx")):
            from . import edit as edit_mod
            spec = caption[5:].strip()
            try:
                if lname.endswith(".docx"):
                    if "=>" not in spec:
                        return "usage: /edit old text => new text"
                    find, replace = [x.strip() for x in spec.split("=>", 1)]
                    out, report = edit_mod.edit_docx(data, [{"find": find, "replace": replace}])
                    summary = (f"edited {sum(r['hits'] for r in report)} occurrence(s) as tracked changes")
                else:
                    if "=" not in spec:
                        return "usage: /edit Sheet!A1=42"
                    cell, value = [x.strip() for x in spec.split("=", 1)]
                    out, diff = edit_mod.edit_xlsx(data, {cell: value})
                    summary = edit_mod.render_diff(diff)
                send_document(config["tg_token"], msg["chat_id"],
                              "edited-" + (msg["filename"] or "file"), out)
                return summary
            except Exception as e:  # noqa: BLE001 - a failed edit is a reply, not a crash
                return f"edit failed: {e}"
        if lname.endswith(".docx") or lname.endswith(".xlsx"):
            from . import ooxml as ooxml_mod
            try:
                if lname.endswith(".docx"):
                    return ooxml_mod.render(changes=ooxml_mod.tracked_changes(data))
                return ooxml_mod.render(formula_map=ooxml_mod.formulas(data))
            except Exception as e:  # noqa: BLE001 - a bad office file is a reply, not a crash
                return f"could not read that {lname.rsplit('.', 1)[-1]}: {e}"
        text = pipeline.extract_text(msg["mime"], msg["filename"], data)
        if text is None:
            return ("I couldn't read that file"
                    f" ({msg['mime'] or 'unknown type'}). PDFs, DOCX, XLSX, TXT, MD and zips work - "
                    "try resending it, or paste the text.")
        name = msg["filename"] or "document.txt"
        caption = (msg.get("caption") or "").strip()
        if caption and not caption.startswith("/"):
            from . import intent as intent_mod
            hint = intent_mod.as_command(caption)
            if hint and hint.split(" ", 1)[0] in ("/extract", "/redact", "/audit"):
                caption = hint
                msg = dict(msg, caption=hint)
        if caption.lower().startswith("/extract"):
            from . import extract as extract_mod
            rest = caption.split(None, 1)[1] if len(caption.split(None, 1)) > 1 else ""
            fields = [f.strip() for f in rest.split(",") if f.strip()]
            if not fields:
                return "usage: caption the document /extract field1, field2"
            parsed, usage = extract_mod.extract(corpus_dir, fields, config["subq_key"],
                                               cache=cache, extra_documents=[(name, text)])
            if record is not None:
                record.update(usage=usage)
            rows = parsed.get("fields") or {}
            return "\n".join(f"{f}: {(rows.get(f) or {}).get('value')}" for f in fields)
        if caption.lower().startswith("/redact"):
            from . import redact as redact_mod
            clean, counts = redact_mod.redact(text)
            return clean + (f"\n\nredacted: {counts}" if counts else "")
        question = msg["caption"] or f"Summarize and check {name} against the corpus."
        return pipeline.answer_question(question, config, corpus_dir,
                                        extra_documents=[(name, text)], cache=cache, record=record)
    if msg["type"] == "image":
        try:
            data = downloader(msg["file_id"], config["tg_token"], cache=cache)
        except Exception as e:  # noqa: BLE001
            return f"could not download that image: {e}"
        uri = "data:" + (msg["mime"] or "image/jpeg") + ";base64," + base64.b64encode(data).decode()
        return pipeline.answer_question(msg["caption"] or "Describe this image.", config, corpus_dir,
                                        image_uri=uri, cache=cache, record=record)
    if msg["type"] == "video":
        try:
            data = downloader(msg["file_id"], config["tg_token"], cache=cache)
        except Exception as e:  # noqa: BLE001
            return f"could not download that video: {e}"
        from . import video as video_mod
        try:
            shots = video_mod.frames(data)
        except Exception as e:  # noqa: BLE001
            return f"could not read frames from that video: {e}"
        if not shots:
            return "no frames could be extracted from that video."
        uris = ["data:image/jpeg;base64," + base64.b64encode(j).decode() for j in shots]
        return pipeline.answer_question(msg.get("caption") or "Describe what happens in this video.",
                                        config, corpus_dir, image_uri=uris, cache=cache, record=record)
    if msg["type"] == "unsupported":
        return "I can't read video or audio yet - send text, a document or an image."
    return "Unsupported message type."


def _verify_reply(state, corpus_dir):
    parsed = state.get("parsed")
    if not parsed:
        return "Nothing to verify yet - ask something first."
    from . import verify as verify_mod
    rows = list(verify_mod.verify(corpus_dir, parsed))
    good = sum(1 for r in rows if r[3] == "PASS")
    lines = [f"{'✓' if r[3] == 'PASS' else '✗'} {r[0]} {r[1]}: {r[2] or 'ok'}" for r in rows[:15]]
    more = f"\n… and {len(rows) - 15} more" if len(rows) > 15 else ""
    return f"{good}/{len(rows)} citations verified\n" + "\n".join(lines) + more


def _report_reply(state):
    usage = state.get("usage") or {}
    if not usage and "verified" not in state:
        return "Nothing to report yet - ask something first."
    details = usage.get("completion_tokens_details") or {}
    return (f"last answer: {usage.get('prompt_tokens', 0):,} prompt + "
            f"{usage.get('completion_tokens', 0):,} completion tokens "
            f"({details.get('reasoning_tokens', 0):,} reasoning) | "
            f"{state.get('verified', 0)}/{state.get('total', 0)} citations verified")


def _context_limit():
    return int(os.environ.get("SIFT_CONTEXT_LIMIT", "4000000"))


def _history_text(state):
    """Recent turns that fit in what the provider says is left of the window.

    The last provider-reported prompt_tokens is the used part; the room left is
    (limit - used), taken at a conservative 2 chars per token so the replay can
    only undershoot. The newest turn is always kept.
    """
    summary = state.get("summary") or ""
    rows = state.get("history") or []
    last = (state.get("usage") or {}).get("prompt_tokens") or 0
    room = max(0, _context_limit() - last) * 2
    kept, used = [], 0
    for h in reversed(rows):
        size = len(h["content"])
        if kept and used + size > room:
            break
        kept.append(h)
        used += size
    kept.reverse()
    head = f"Summary of earlier conversation:\n{summary}\n\n" if summary else ""
    if not kept:
        return head
    lines = [f"{h['role']}: {h['content']}" for h in kept]
    return (head + "Earlier in this chat (background only - never repeat or quote it):\n"
            + "\n".join(lines) + "\n\n")


def _strip_recap(reply, history):
    """The model sometimes repeats the injected transcript; never show that."""
    h = (history or "").strip()
    if not h:
        return reply
    if "Earlier in this chat" not in reply:
        return reply
    last = h.splitlines()[-1]
    while "Earlier in this chat" in reply:
        cut = reply.rfind(last)
        if cut < 0:
            break
        nxt = reply[cut + len(last):].strip()
        if nxt == reply:
            break
        reply = nxt
    if reply.startswith("Q:"):
        reply = reply[2:].strip()
    return reply or "(no answer)"


def _compact(state, config, cache=None):
    """Fold the old turns into a running summary once the window is 90% full."""
    from . import ask as ask_mod
    hist = state.get("history") or []
    if len(hist) <= 4:
        return
    old = hist[:-4]
    text = "\n".join(f"{h['role']}: {h['content']}" for h in old)
    prompt = ("Summarize the conversation below into a compact memory block: names, decisions, "
              "numbers, open questions. Merge it with the earlier summary.\n\n"
              f"Earlier summary:\n{state.get('summary') or '(none)'}\n\nConversation:\n{text}")
    try:
        data = ask_mod.ask(prompt, config["subq_key"], max_tokens=1500, reasoning_effort="low",
                           cache=cache)
        content = (data["choices"][0]["message"].get("content") or "").strip()
        if content:
            state["summary"] = content
            state["history"] = hist[-4:]
            state["compactions"] = state.get("compactions", 0) + 1
    except Exception:  # noqa: BLE001 - best effort; the budget still caps the replay
        pass


def _remember(state, user, assistant, limit=400):
    hist = state.setdefault("history", [])
    hist.append({"role": "user", "content": user[:4000]})
    hist.append({"role": "assistant", "content": assistant[:4000]})
    del hist[:-limit]


def reply_for(msg, config, corpus_dir, cache=None, opener=urllib.request.urlopen, state=None):
    """The reply text for one message, with a live typing status while it is built."""
    from . import pipeline

    state = state if state is not None else {}
    text = (msg.get("text") or "").strip()
    cmd = normalize_command(text) if msg["type"] == "text" and text.startswith("/") else ""
    arg = text.split(None, 1)[1].strip() if len(text.split(None, 1)) > 1 else ""
    if not cmd and msg["type"] == "text":
        from . import intent as intent_mod
        hint = intent_mod.as_command(text)
        if hint and hint.split(" ", 1)[0] in ("/audit", "/guard", "/prove", "/state"):
            cmd, _, arg = hint.partition(" ")

    if cmd in ("/start", "/help"):
        return INTRO
    if cmd == "/fetch":
        from . import corpus as corpus_mod
        numbers = [int(w) for w in arg.replace(",", " ").split() if w.isdigit()]
        if not numbers:
            return "usage: /fetch 9110 8446"
        try:
            corpus_mod.fetch_many(corpus_dir, numbers)
        except Exception as e:  # noqa: BLE001
            return f"fetch failed: {e}"
        count = len([n for n in os.listdir(corpus_dir) if n.endswith(".txt")])
        return f"corpus now has {count} documents ({', '.join(str(n) for n in numbers)} fetched or already present)."
    if cmd == "/ask":
        if not arg:
            return "usage: /ask <question>"
        text = arg
    elif cmd == "/extract":
        from . import extract as extract_mod
        fields = [f.strip() for f in arg.split(",") if f.strip()]
        if not fields:
            return "usage: /extract vendor, total, due date"
        try:
            parsed, usage = extract_mod.extract(corpus_dir, fields, config["subq_key"], cache=cache)
        except Exception as e:  # noqa: BLE001
            return f"extract failed: {e}"
        state.update(usage=usage)
        rows = parsed.get("fields") or {}
        return "\n".join(f"{f}: {(rows.get(f) or {}).get('value')}" for f in fields)
    elif cmd == "/redact":
        from . import redact as redact_mod
        if not arg:
            return "usage: /redact <text>  (or send a document captioned /redact)"
        clean, counts = redact_mod.redact(arg)
        return clean + (f"\n\nredacted: {counts}" if counts else "")
    elif cmd == "/cost":
        from . import adaptive
        return adaptive.render_telemetry(state or {})
    elif cmd == "/correct":
        from . import adaptive
        q = (state or {}).get("last_question")
        if not q or not arg:
            return "usage: /correct <expected answer> right after the answer you want to fix"
        adaptive.Golden(os.environ.get("SIFT_GOLDEN", "/data/golden.jsonl")).add(q, arg)
        return f"recorded as a regression test: {q[:60]!r} -> {arg!r}"
    elif cmd == "/golden":
        from . import adaptive
        g = adaptive.Golden(os.environ.get("SIFT_GOLDEN", "/data/golden.jsonl"))
        if not g.cases():
            return "no golden cases yet - use /correct after a bad answer"

        def answer_fn(q):
            st = {}
            out = pipeline.answer_question(q, config, corpus_dir, cache=cache, record=st)
            return out, st.get("usage") or {}

        return adaptive.render_golden(g.run(answer_fn))
    elif cmd == "/guard":
        from . import guard as guard_mod
        lines = []
        for name in sorted(os.listdir(corpus_dir)):
            if name.endswith(".txt"):
                with open(os.path.join(corpus_dir, name), encoding="utf-8", errors="replace") as f:
                    findings = guard_mod.scan(f.read())
                if findings:
                    lines.append(f"{name}:\n  " + guard_mod.render(findings).replace("\n", "\n  "))
        return "\n".join(lines) or "no injection signals in the corpus"
    elif cmd == "/audit":
        from . import omissions as omissions_mod
        docs = []
        for name in sorted(os.listdir(corpus_dir)):
            if name.endswith(".txt"):
                with open(os.path.join(corpus_dir, name), encoding="utf-8", errors="replace") as f:
                    docs.append((name, f.read()))
        try:
            gaps, findings, usage = omissions_mod.audit(docs, config["subq_key"], cache=cache)
        except Exception as e:  # noqa: BLE001
            return f"audit failed: {e}"
        state.update(usage=usage)
        return omissions_mod.render(gaps, findings)
    elif cmd == "/prove":
        from . import invariants as invariants_mod
        try:
            values = json.loads(arg)
        except json.JSONDecodeError:
            return 'usage: /prove {"subtotal": 100, "tax": 7.5, "total": 107.5}'
        if not isinstance(values, dict) or not values:
            return "give a JSON object of values"
        snippets = []
        for name in sorted(os.listdir(corpus_dir))[:10]:
            if name.endswith(".txt"):
                with open(os.path.join(corpus_dir, name), encoding="utf-8", errors="replace") as f:
                    snippets.append(f"FILE {name}:\n{f.read()[:4000]}")
        try:
            outcomes = invariants_mod.prove(values, snippets, config["subq_key"], cache=cache)
        except Exception as e:  # noqa: BLE001
            return f"proof failed: {e}"
        return invariants_mod.render(outcomes)
    elif cmd == "/state":
        from . import state as state_mod
        fields = [f.strip() for f in arg.split(",") if f.strip()]
        if not fields:
            return "usage: /state SLA penalty cap, termination notice"
        docs = []
        for name in sorted(os.listdir(corpus_dir)):
            if name.endswith(".txt"):
                with open(os.path.join(corpus_dir, name), encoding="utf-8", errors="replace") as f:
                    docs.append((name, f.read()))
        try:
            parsed, usage = state_mod.compile_state(docs, fields, config["subq_key"], cache=cache)
        except Exception as e:  # noqa: BLE001
            return f"state resolution failed: {e}"
        state.update(usage=usage)
        return state_mod.render(parsed)
    elif cmd == "/verify":
        return _verify_reply(state, corpus_dir)
    elif cmd == "/report":
        return _report_reply(state)
    elif cmd:
        return f"Unknown command {cmd}.\n\n" + INTRO

    if msg["type"] == "text" and pipeline.is_identity_question(text):
        return pipeline.IDENTITY
    if msg["type"] == "text" and cmd == "" and state is not None:
        from . import adaptive
        r = adaptive.route(text, corpus_dir)
        if r["path"] == "lookup":
            hit = r["hit"]
            adaptive.record(state, "lookup")
            state["last_question"] = text
            _remember(state, text, hit["text"])
            return (f"{hit['source']} §{hit['section']} (served verbatim, no model call):\n\n"
                    f"{hit['text'][:3000]}")
    history = _history_text(state)
    casual = (msg["type"] == "text" and cmd != "/ask"
              and not pipeline.is_document_question(text, config["subq_key"], cache=cache))
    stop = threading.Event()
    worker = threading.Thread(target=typing_loop, args=(config["tg_token"], msg["chat_id"], stop, opener),
                              daemon=True)
    worker.start()
    try:
        if casual:
            reply = pipeline.chat_reply(history + (f"Current message:\n{text}" if history else text), config["subq_key"], cache=cache)
        else:
            reply = handle_message(dict(msg, text=history + (f"Current message:\n{text}" if history else text)), config, corpus_dir,
                                   cache=cache, record=state)
        reply = _strip_recap(reply, history)
        _remember(state, text, reply)
        if state is not None:
            from . import adaptive
            adaptive.record(state, "full", usage=state.get("usage"))
            state["last_question"] = text
        if (state.get("usage") or {}).get("prompt_tokens", 0) >= _context_limit() * 0.9:
            _compact(state, config, cache)
        return reply
    finally:
        stop.set()
        worker.join(timeout=2)


def run(token, corpus_dir, config=None, cache=None, once=False, opener=urllib.request.urlopen):
    """Long-poll getUpdates and answer each message. Returns after one round with once."""
    config = dict(config or {}, tg_token=token)
    set_commands(token, opener=opener)
    from .store import Store
    store = Store()
    offset = 0
    while True:
        try:
            updates = api(token, "getUpdates", {"offset": offset, "timeout": 0 if once else 50},
                          opener=opener, timeout=60).get("result") or []
        except urllib.error.HTTPError as e:
            if e.code == 409:  # another poller is using the same bot token; wait it out
                if once:
                    raise
                time.sleep(5)
                continue
            raise
        for update in updates:
            offset = max(offset, update.get("update_id", 0) + 1)
            msg = parse_update(update)
            if not msg:
                continue
            try:
                serve(token, msg, config, corpus_dir, cache=cache, opener=opener, store=store)
            except Exception as e:  # noqa: BLE001 - one bad message must not kill the poller
                print(f"✗ update {update.get('update_id')}: {type(e).__name__}: {e}", file=sys.stderr)
        if once:
            return


def serve(token, msg, config, corpus_dir, cache=None, opener=urllib.request.urlopen, store=None):
    """Handle one parsed message: placeholder, reply, edit (or file for long replies)."""
    if msg["type"] == "text" and normalize_command(msg["text"]) in ("/start", "/help"):
        api(token, "sendMessage", {"chat_id": msg["chat_id"], "text": INTRO}, opener=opener)
        return
    # Post a placeholder at once, then edit it into the answer: a long
    # one-shot run otherwise looks dead for minutes.
    sent = api(token, "sendMessage", {"chat_id": msg["chat_id"], "text": "Working on it…"},
               opener=opener)
    message_id = (sent.get("result") or {}).get("message_id")
    state = store.get(msg["chat_id"]) if store else {}
    reply = reply_for(msg, config, corpus_dir, cache=cache, opener=opener, state=state)
    if store:
        store.set(msg["chat_id"], state)
    if len(reply) > 4000:  # Telegram caps a message at 4096 chars: send the rest as a file
        api(token, "editMessageText", {"chat_id": msg["chat_id"], "message_id": message_id,
                                       "text": "Long answer - sent as a file below."}, opener=opener)
        send_document(token, msg["chat_id"], "sift-answer.md", reply.encode(),
                      caption="full answer", opener=opener)
        return
    try:
        api(token, "editMessageText", {"chat_id": msg["chat_id"], "message_id": message_id,
                                       "text": reply}, opener=opener)
    except urllib.error.HTTPError:  # the placeholder is gone or not editable: send fresh
        api(token, "sendMessage", {"chat_id": msg["chat_id"], "text": reply}, opener=opener)


def env_config():
    return {
        "tg_token": (os.environ.get("SIFT_TG_TOKEN") or os.environ.get("SIFT_BOT_TOKEN")
                     or os.environ.get("TELEGRAM_TOKEN", "")),
        "subq_key": os.environ.get("SUBQ_KEY", ""),
    }
