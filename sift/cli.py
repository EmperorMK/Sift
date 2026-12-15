"""sift - one-shot long-context document intelligence over RFCs.

Subcommands:
  fetch   download RFCs into the corpus
  ask     one request with the whole corpus and the questions
  verify  check every citation against the corpus
  report  summarize usage and verification
"""
import argparse
import itertools
import json
import os
import sys
import threading
import time
import urllib.error

from . import __version__
from . import ask as ask_mod
from . import cache as cache_mod
from . import corpus as corpus_mod
from . import verify as verify_mod
from . import telegram as telegram_mod
from . import extract as extract_mod
from . import invariants as invariants_mod
from . import omissions as omissions_mod
from . import edit as edit_mod
from . import redact as redact_mod
from . import state as state_mod

DEFAULT_CORPUS = "corpus"
DEFAULT_QUESTIONS = "questions.json"
EXIT_OK, EXIT_INCOMPLETE, EXIT_CONFIG = 0, 1, 2

EXAMPLES = """examples:
  sift fetch --rfc 9110 8446 9000          download three RFCs into corpus/
  sift ask                                one request: corpus + questions
  sift verify --json                      machine-readable citation report
  sift report -q                          just the numbers
  source <(sift completion bash)          tab completion for bash (zsh, fish too)
"""

COMPLETIONS = {
    "bash": r"""_sift() {
  local cur
  COMPREPLY=()
  cur="${COMP_WORDS[COMP_CWORD]}"
  if [ "$COMP_CWORD" -eq 1 ]; then
    COMPREPLY=( $(compgen -W "fetch ask verify report completion" -- "$cur") )
    return
  fi
  case "${COMP_WORDS[1]}" in
    fetch) COMPREPLY=( $(compgen -W "--rfc --dir --force -q -v -h --help" -- "$cur") );;
    ask) COMPREPLY=( $(compgen -W "--dir --questions --model --out --answer -q -v -h --help" -- "$cur") );;
    verify) COMPREPLY=( $(compgen -W "--dir --answer --json -q -v -h --help" -- "$cur") );;
    report) COMPREPLY=( $(compgen -W "--dir --answer --response --json -q -v -h --help" -- "$cur") );;
    completion) COMPREPLY=( $(compgen -W "bash zsh fish" -- "$cur") );;
  esac
}
complete -F _sift sift""",
    "zsh": r"""#compdef sift
_sift() {
  local -a cmds
  cmds=(fetch ask verify report completion)
  if (( CURRENT == 2 )); then
    _describe 'command' cmds
    return
  fi
  case $words[2] in
    fetch) _arguments '--rfc[RFC numbers]:n:' '--dir[corpus directory]:dir:_files -/' '--force[re-download]' ;;
    ask) _arguments '--dir[corpus directory]:dir:_files -/' '--questions[questions JSON]:file:_files -g "*.json"' '--model[model id]:model:' '--out[raw response path]:file:_files' '--answer[answer path]:file:_files' ;;
    verify) _arguments '--dir[corpus directory]:dir:_files -/' '--answer[answer path]:file:_files -g "*.json"' '--json[machine-readable output]' ;;
    report) _arguments '--dir[corpus directory]:dir:_files -/' '--answer[answer path]:file:_files -g "*.json"' '--response[response path]:file:_files -g "*.json"' '--json[machine-readable output]' ;;
    completion) _values 'shell' bash zsh fish ;;
  esac
}
_sift "$@"
""",
    "fish": r"""complete -c sift -f
complete -c sift -n '__fish_use_subcommand' -a fetch -d 'download RFCs into the corpus'
complete -c sift -n '__fish_use_subcommand' -a ask -d 'one request with the whole corpus'
complete -c sift -n '__fish_use_subcommand' -a verify -d 'check every citation against the corpus'
complete -c sift -n '__fish_use_subcommand' -a report -d 'summarize usage and verification'
complete -c sift -n '__fish_use_subcommand' -a completion -d 'print a shell completion script'
complete -c sift -n '__fish_seen_subcommand_from fetch' -l rfc -d 'RFC numbers'
complete -c sift -n '__fish_seen_subcommand_from fetch' -l dir -r -d 'corpus directory'
complete -c sift -n '__fish_seen_subcommand_from fetch' -l force -d 're-download'
complete -c sift -n '__fish_seen_subcommand_from ask' -l questions -r -d 'questions JSON'
complete -c sift -n '__fish_seen_subcommand_from ask' -l model -r -d 'model id'
complete -c sift -n '__fish_seen_subcommand_from verify report' -l json -d 'machine-readable output'
complete -c sift -n '__fish_seen_subcommand_from completion' -a 'bash zsh fish'
complete -c sift -n '__fish_seen_subcommand_from verify report ask fetch' -s q -l quiet -d 'only errors and final results'
complete -c sift -n '__fish_seen_subcommand_from verify report ask fetch' -s v -l verbose -d 'more detail'
""",
}


class Spinner:
    """A tiny dependency-free spinner on stderr, shown only on a TTY."""
    FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def __init__(self, message, enabled):
        self.message, self.enabled = message, enabled
        self._stop = threading.Event()
        self._thread = None

    def _spin(self):
        for frame in itertools.cycle(self.FRAMES):
            if self._stop.is_set():
                break
            sys.stderr.write(f"\r{frame} {self.message}")
            sys.stderr.flush()
            time.sleep(0.1)
        sys.stderr.write("\r" + " " * (len(self.message) + 2) + "\r")
        sys.stderr.flush()

    def __enter__(self):
        if self.enabled:
            self._thread = threading.Thread(target=self._spin, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc):
        if self._thread:
            self._stop.set()
            self._thread.join()


class CliError(Exception):
    """A user-facing error: a plain sentence, an optional fix, an exit code."""

    def __init__(self, message, hint=None, code=EXIT_CONFIG):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.code = code


class Ui:
    SYMBOLS = {"ok": "✓", "err": "✗", "info": "·", "warn": "!"}
    COLORS = {"ok": "32", "err": "31", "info": "36", "warn": "33"}

    def __init__(self, quiet=False, verbose=False, color=None):
        if color is None:
            color = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
        self.quiet, self.verbose, self.color = quiet, verbose, color

    def _emit(self, kind, msg, stream=None):
        stream = stream or sys.stdout
        if self.quiet and kind != "err":
            return
        text = f"{self.SYMBOLS[kind]} {msg}"
        if self.color and stream.isatty() and os.environ.get("NO_COLOR") is None:
            text = f"\033[{self.COLORS[kind]}m{text}\033[0m"
        print(text, file=stream)

    def ok(self, msg):
        self._emit("ok", msg)

    def info(self, msg):
        self._emit("info", msg)

    def warn(self, msg):
        self._emit("warn", msg)

    def err(self, msg):
        self._emit("err", msg, stream=sys.stderr)

    def detail(self, msg):
        if self.verbose:
            self._emit("info", msg)

    def spinner_enabled(self):
        return sys.stderr.isatty() and not self.quiet


def _read_json(path, what):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        hint = "run 'sift ask' first" if what == "answer" else "create it or pass --questions"
        raise CliError(f"{what} file not found: {path}", hint)
    except json.JSONDecodeError as e:
        raise CliError(f"{what} file is not valid JSON: {path} (line {e.lineno}, column {e.colno})",
                       "fix the file or re-run 'sift ask'")


def _check_corpus(path):
    if not os.path.isdir(path):
        raise CliError(f"corpus directory not found: {path}",
                       "download some RFCs first: sift fetch --rfc 9110 8446")
    files = [n for n in os.listdir(path) if n.endswith(".txt")]
    if not files:
        raise CliError(f"corpus directory is empty: {path}",
                       "download some RFCs first: sift fetch --rfc 9110 8446")
    return files


def cmd_fetch(args, ui):
    try:
        paths = []
        for n in args.rfc:
            existed = os.path.exists(corpus_mod.rfc_path(args.dir, n))
            path = corpus_mod.fetch_rfc(args.dir, n, force=args.force)
            size = os.path.getsize(path)
            if existed and not args.force:
                ui.info(f"rfc{n}.txt already present ({size:,} bytes)")
            else:
                ui.ok(f"rfc{n}.txt ({size:,} bytes)")
            paths.append(path)
    except urllib.error.HTTPError as e:
        raise CliError(f"could not download RFC: HTTP {e.code}",
                       "check the RFC number at https://www.rfc-editor.org")
    except urllib.error.URLError as e:
        raise CliError(f"could not reach rfc-editor.org: {e.reason}",
                       "check your network connection")
    total = sum(os.path.getsize(p) for p in paths)
    ui.info(f"{len(paths)} RFCs in {args.dir} ({total:,} bytes)")
    return EXIT_OK


def _cache_from(args):
    return cache_mod.make_cache(enabled=not getattr(args, "no_cache", False),
                                root=getattr(args, "cache_dir", None),
                                ttl=getattr(args, "cache_ttl", None))


def cmd_ask(args, ui):
    key = os.environ.get("SUBQ_KEY")
    if not key:
        raise CliError("SUBQ_KEY is not set",
                       "export SUBQ_KEY=... (create a key at console.subq.ai)")
    _check_corpus(args.dir)
    questions = _read_json(args.questions, "questions")
    prompt = ask_mod.build_prompt(args.dir, questions)
    ui.info(f"sending {len(prompt):,} chars (~{len(prompt)//4:,} tokens) to {args.model} in one request")
    ui.detail("this can take several minutes for a large corpus")
    spinner = Spinner(f"waiting for {args.model}", enabled=ui.spinner_enabled())
    cache = _cache_from(args)
    if isinstance(cache, cache_mod.FileCache):
        ui.detail(f"cache: {cache.root}")
    try:
        with spinner:
            data = ask_mod.ask(prompt, key, model=args.model, cache=cache)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:300]
        hint = "check SUBQ_KEY" if e.code in (401, 403) else "retry, or lower --max-tokens"
        raise CliError(f"API error: HTTP {e.code} {body}", hint)
    except urllib.error.URLError as e:
        raise CliError(f"could not reach api.subq.ai: {e.reason}", "check your network connection")
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    content = data["choices"][0]["message"].get("content") or ""
    with open(args.answer, "w", encoding="utf-8") as f:
        f.write(content)
    usage = data.get("usage", {})
    ui.ok(f"answer written to {args.answer} "
          f"({usage.get('prompt_tokens', 0):,} prompt + {usage.get('completion_tokens', 0):,} completion tokens, "
          f"finish={data['choices'][0].get('finish_reason')})")
    ui.info(f"next: sift verify")
    return EXIT_OK


def cmd_verify(args, ui):
    answer = _read_json(args.answer, "answer")
    _check_corpus(args.dir)
    rows = list(verify_mod.verify(args.dir, answer))
    good = sum(1 for r in rows if r[3] == "PASS")
    if args.json:
        print(json.dumps({
            "verified": good, "total": len(rows),
            "citations": [{"id": r[0], "rfc": r[1], "section": r[2], "status": r[3], "reasons": r[4]} for r in rows],
        }, indent=1))
    else:
        for aid, rfc, section, status, reasons in rows:
            if status == "PASS":
                ui.ok(f"Q{aid} {rfc} §{section}")
            else:
                ui.err(f"Q{aid} {rfc} §{section}: {', '.join(reasons)}")
        print()
        if good == len(rows) and rows:
            ui.ok(f"{good}/{len(rows)} citations verified")
        else:
            ui.warn(f"{good}/{len(rows)} citations verified")
    return EXIT_OK if rows and good == len(rows) else EXIT_INCOMPLETE


def cmd_report(args, ui):
    answer = _read_json(args.answer, "answer")
    rows = list(verify_mod.verify(args.dir, answer))
    good = sum(1 for r in rows if r[3] == "PASS")
    usage = {}
    if os.path.exists(args.response):
        with open(args.response, encoding="utf-8") as f:
            usage = json.load(f).get("usage", {})
    det = usage.get("completion_tokens_details") or {}
    if args.json:
        print(json.dumps({
            "verified": good, "total": len(rows), "usage": usage,
        }, indent=1))
    else:
        ui.info(f"citations: {good}/{len(rows)} verified")
        if usage:
            ui.info(f"prompt tokens: {usage.get('prompt_tokens', 0):,}")
            ui.info(f"completion tokens: {usage.get('completion_tokens', 0):,}")
            if det.get("reasoning_tokens"):
                ui.info(f"reasoning tokens: {det['reasoning_tokens']:,}")
    return EXIT_OK


def cmd_completion(args, ui):
    print(COMPLETIONS[args.shell])
    if not ui.quiet:
        print(f"# install: source <(sift completion {args.shell})", file=sys.stderr)
    return EXIT_OK


def cmd_extract(args, ui):
    key = os.environ.get("SUBQ_KEY")
    if not key:
        raise CliError("SUBQ_KEY is not set", "export SUBQ_KEY=... (create a key at console.subq.ai)")
    _check_corpus(args.dir)
    fields = [f.strip() for f in args.fields.split(",") if f.strip()]
    if not fields:
        raise CliError("no fields given", '--fields "vendor, total, due date"')
    ui.info(f"extracting {len(fields)} fields from {args.dir} in one request")
    spinner = Spinner("waiting for the model", enabled=ui.spinner_enabled())
    try:
        with spinner:
            parsed, usage = extract_mod.extract(args.dir, fields, key, cache=_cache_from(args),
                                               model=args.model)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:300]
        raise CliError(f"API error: HTTP {e.code} {body}",
                       "check SUBQ_KEY" if e.code in (401, 403) else "retry in a moment")
    except ValueError as e:
        raise CliError(str(e), "retry once; the model occasionally wraps its JSON")
    out = extract_mod.to_csv(parsed, fields) if args.csv else json.dumps(parsed, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(out)
        ui.ok(f"written to {args.out}")
    else:
        print(out)
    ui.info(f"{usage.get('prompt_tokens', 0):,} prompt + {usage.get('completion_tokens', 0):,} completion tokens")
    return EXIT_OK


def cmd_redact(args, ui):
    if args.infile:
        with open(args.infile, "rb") as f:
            data = f.read().decode("utf-8", errors="replace")
    else:
        if sys.stdin.isatty():
            raise CliError("no input", "pipe text in, or use --in FILE")
        data = sys.stdin.read()
    clean, counts = redact_mod.redact(data)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(clean)
        ui.ok(f"written to {args.out}")
    elif args.json:
        print(json.dumps({"counts": counts, "text": clean}, indent=1))
    else:
        print(clean, end="")
    total = sum(counts.values())
    ui.info(f"{total} item{'s' if total != 1 else ''} redacted" + (f": {counts}" if counts else ""))
    return EXIT_OK


def cmd_edit(args, ui):
    with open(args.file, "rb") as f:
        data = f.read()
    out_path = args.out or (args.file.rsplit(".", 1)[0] + "-edited." + args.file.rsplit(".", 1)[1])
    try:
        if args.file.lower().endswith(".docx"):
            if not args.find:
                raise CliError("docx edits need --find and --replace", '--find "Net-30" --replace "Net-60"')
            out, report = edit_mod.edit_docx(data, [{"find": args.find, "replace": args.replace or ""}])
            for r in report:
                print(f"{r['hits']} occurrence(s) of {r['find']!r} -> {r['replace']!r} as tracked changes")
        elif args.file.lower().endswith(".xlsx"):
            if not args.set:
                raise CliError("xlsx edits need --set", "--set 'Sheet!A1=42'")
            updates = {}
            for item in args.set:
                cell, value = item.split("=", 1)
                updates[cell.strip()] = value.strip()
            out, diff = edit_mod.edit_xlsx(data, updates)
            print(edit_mod.render_diff(diff))
        else:
            raise CliError("only .docx and .xlsx are edited natively", "pdf editing is read-only for now")
    except ValueError as e:
        raise CliError(str(e), "check the cell or the text you are editing")
    with open(out_path, "wb") as f:
        f.write(out)
    ui.info(f"wrote {out_path}")
    return EXIT_OK


def cmd_audit(args, ui):
    key = os.environ.get("SUBQ_KEY")
    if not key:
        raise CliError("SUBQ_KEY is not set", "export SUBQ_KEY=... (create a key at console.subq.ai)")
    _check_corpus(args.dir)
    docs = []
    for name in sorted(os.listdir(args.dir)):
        if name.endswith(".txt"):
            with open(os.path.join(args.dir, name), encoding="utf-8", errors="replace") as f:
                docs.append((name, f.read()))
    ui.info(f"auditing {len(docs)} documents for omissions")
    spinner = Spinner("scanning structure and reasoning about gaps", enabled=ui.spinner_enabled())
    try:
        with spinner:
            gaps, findings, usage = omissions_mod.audit(docs, key, cache=_cache_from(args),
                                                       model=args.model)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:300]
        raise CliError(f"API error: HTTP {e.code} {body}",
                       "check SUBQ_KEY" if e.code in (401, 403) else "retry in a moment")
    except ValueError as e:
        raise CliError(str(e), "retry once; the model occasionally wraps its JSON")
    print(json.dumps({"gaps": gaps, "findings": findings}, indent=2) if args.json
          else omissions_mod.render(gaps, findings))
    ui.info(f"{usage.get('prompt_tokens', 0):,} prompt + {usage.get('completion_tokens', 0):,} completion tokens")
    return EXIT_OK


def cmd_prove(args, ui):
    key = os.environ.get("SUBQ_KEY")
    if not key:
        raise CliError("SUBQ_KEY is not set", "export SUBQ_KEY=... (create a key at console.subq.ai)")
    try:
        values = json.loads(args.values)
    except json.JSONDecodeError as e:
        raise CliError(f"--values is not JSON: {e}", '--values \'{"subtotal": 100, "tax": 7.5, "total": 107.5}\'')
    if not isinstance(values, dict) or not values:
        raise CliError("--values must be a JSON object of numbers or strings")
    snippets = []
    if args.dir and os.path.isdir(args.dir):
        for name in sorted(os.listdir(args.dir))[:10]:
            if name.endswith(".txt"):
                with open(os.path.join(args.dir, name), encoding="utf-8", errors="replace") as f:
                    snippets.append(f"FILE {name}:\n{f.read()[:4000]}")
    ui.info(f"proving {len(values)} values with executable invariants")
    spinner = Spinner("proposing and running invariants", enabled=ui.spinner_enabled())
    try:
        with spinner:
            outcomes = invariants_mod.prove(values, snippets, key, cache=_cache_from(args),
                                            model=args.model)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:300]
        raise CliError(f"API error: HTTP {e.code} {body}",
                       "check SUBQ_KEY" if e.code in (401, 403) else "retry in a moment")
    print(json.dumps(outcomes, indent=2, default=str) if args.json else invariants_mod.render(outcomes))
    bad = sum(1 for o in outcomes if not o["proved"])
    return EXIT_VERIFY_FAILED if bad else EXIT_OK


def cmd_state(args, ui):
    key = os.environ.get("SUBQ_KEY")
    if not key:
        raise CliError("SUBQ_KEY is not set", "export SUBQ_KEY=... (create a key at console.subq.ai)")
    _check_corpus(args.dir)
    docs = []
    for name in sorted(os.listdir(args.dir)):
        if name.endswith(".txt"):
            with open(os.path.join(args.dir, name), encoding="utf-8", errors="replace") as f:
                docs.append((name, f.read()))
    fields = [f.strip() for f in args.fields.split(",") if f.strip()]
    if not fields:
        raise CliError("no fields given", '--fields "SLA penalty cap, termination notice"')
    ui.info(f"resolving {len(fields)} fields across {len(docs)} documents in one request")
    spinner = Spinner("waiting for the model", enabled=ui.spinner_enabled())
    try:
        with spinner:
            parsed, usage = state_mod.compile_state(docs, fields, key, as_of=args.as_of,
                                                    cache=_cache_from(args), model=args.model)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:300]
        raise CliError(f"API error: HTTP {e.code} {body}",
                       "check SUBQ_KEY" if e.code in (401, 403) else "retry in a moment")
    except ValueError as e:
        raise CliError(str(e), "retry once; the model occasionally wraps its JSON")
    print(json.dumps(parsed, indent=2) if args.json else state_mod.render(parsed))
    ui.info(f"{usage.get('prompt_tokens', 0):,} prompt + {usage.get('completion_tokens', 0):,} completion tokens")
    return EXIT_OK


def cmd_telegram(args, ui):
    cfg = telegram_mod.env_config()
    missing = [name for name, key in (
        ("SUBQ_KEY", "subq_key"), ("SIFT_TG_TOKEN", "tg_token")) if not cfg[key]]
    if missing:
        raise CliError("missing configuration: " + ", ".join(missing),
                       "export " + ", ".join(missing) + " (create a bot with @BotFather for the token)")
    _check_corpus(args.dir)
    ui.ok("polling Telegram for messages" + (" (once)" if args.once else ""))
    ui.detail("send a text, document or image to the bot to get a verified answer")
    try:
        telegram_mod.run(cfg["tg_token"], args.dir, config=cfg, cache=_cache_from(args), once=args.once)
    except urllib.error.HTTPError as e:
        raise CliError(f"Telegram API error: HTTP {e.code}", "check SIFT_TG_TOKEN")
    except urllib.error.URLError as e:
        raise CliError(f"could not reach api.telegram.org: {e.reason}", "check your network connection")
    return EXIT_OK


def build_parser():
    p = argparse.ArgumentParser(
        prog="sift",
        description="One-shot long-context document intelligence over RFCs, with mechanical citation verification.",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"sift {__version__}")
    p.add_argument("--no-color", action="store_true", help="disable colored output (also honors NO_COLOR)")
    p.add_argument("-q", "--quiet", action="store_true", help="only print errors and final results")
    p.add_argument("-v", "--verbose", action="store_true", help="show extra detail")
    # Global flags also work after the subcommand: sift report -q == sift -q report.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS,
                        help="disable colored output (also honors NO_COLOR)")
    common.add_argument("-q", "--quiet", action="store_true", default=argparse.SUPPRESS,
                        help="only print errors and final results")
    common.add_argument("-v", "--verbose", action="store_true", default=argparse.SUPPRESS,
                        help="show extra detail")
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", parents=[common], help="download RFCs into the corpus",
                      description="Download RFC text files into the corpus directory.",
                      epilog="example:\n  sift fetch --rfc 9110 8446 9000",
                      formatter_class=argparse.RawDescriptionHelpFormatter)
    f.add_argument("--rfc", type=int, nargs="+", required=True, metavar="N", help="RFC numbers to download")
    f.add_argument("--dir", default=DEFAULT_CORPUS, help=f"corpus directory (default: {DEFAULT_CORPUS})")
    f.add_argument("--force", action="store_true", help="re-download even if the file exists")
    f.set_defaults(func=cmd_fetch)

    a = sub.add_parser("ask", parents=[common], help="one request with the whole corpus",
                      description="Send the whole corpus and every question to SubQ Savant in ONE request.",
                      epilog="example:\n  SUBQ_KEY=... sift ask --questions questions.json",
                      formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--dir", default=DEFAULT_CORPUS, help=f"corpus directory (default: {DEFAULT_CORPUS})")
    a.add_argument("--questions", default=DEFAULT_QUESTIONS, help=f"questions JSON (default: {DEFAULT_QUESTIONS})")
    a.add_argument("--model", default=ask_mod.DEFAULT_MODEL, help=f"model id (default: {ask_mod.DEFAULT_MODEL})")
    a.add_argument("--out", default="response.json", help="raw API response path (default: response.json)")
    a.add_argument("--answer", default="answer.json", help="model answer path (default: answer.json)")
    a.add_argument("--cache-dir", default=None, help="cache directory (default: $SIFT_CACHE_DIR or ~/.cache/sift)")
    a.add_argument("--cache-ttl", type=int, default=None, metavar="SECONDS", help="cache lifetime (default: 24h)")
    a.add_argument("--no-cache", action="store_true", help="disable caching")
    a.set_defaults(func=cmd_ask)

    v = sub.add_parser("verify", parents=[common], help="check every citation against the corpus",
                       description="Check each citation: RFC in corpus, section heading exists, quote verbatim.",
                       epilog="example:\n  sift verify --json",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    v.add_argument("--dir", default=DEFAULT_CORPUS, help=f"corpus directory (default: {DEFAULT_CORPUS})")
    v.add_argument("--answer", default="answer.json", help="model answer path (default: answer.json)")
    v.add_argument("--json", action="store_true", help="machine-readable output")
    v.set_defaults(func=cmd_verify)

    r = sub.add_parser("report", parents=[common], help="summarize usage and verification",
                       description="Summarize token usage and citation verification for a run.",
                       epilog="example:\n  sift report -q",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    r.add_argument("--dir", default=DEFAULT_CORPUS, help=f"corpus directory (default: {DEFAULT_CORPUS})")
    r.add_argument("--answer", default="answer.json", help="model answer path (default: answer.json)")
    r.add_argument("--response", default="response.json", help="raw API response path (default: response.json)")
    r.add_argument("--json", action="store_true", help="machine-readable output")
    r.set_defaults(func=cmd_report)

    c = sub.add_parser("completion", parents=[common], help="print a shell completion script",
                       description="Print a completion script for bash, zsh or fish.",
                       epilog="example:\n  source <(sift completion bash)",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    c.add_argument("shell", choices=sorted(COMPLETIONS), help="shell to generate for")
    c.set_defaults(func=cmd_completion)

    e = sub.add_parser("extract", parents=[common], help="pull structured fields out of the corpus",
                       description="Extract named fields from the whole corpus in one request, with a source for every value.",
                       epilog="example:\n  SUBQ_KEY=... sift extract --fields \"vendor, total, due date\" --csv",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    e.add_argument("--fields", required=True, help="comma-separated field names")
    e.add_argument("--dir", default=DEFAULT_CORPUS, help=f"corpus directory (default: {DEFAULT_CORPUS})")
    e.add_argument("--model", default=ask_mod.DEFAULT_MODEL, help=f"model id (default: {ask_mod.DEFAULT_MODEL})")
    e.add_argument("--csv", action="store_true", help="print CSV instead of JSON")
    e.add_argument("--out", default=None, help="write to this file instead of stdout")
    e.add_argument("--cache-dir", default=None, help="cache directory (default: $SIFT_CACHE_DIR or ~/.cache/sift)")
    e.add_argument("--cache-ttl", type=int, default=None, metavar="SECONDS", help="cache lifetime (default: 24h)")
    e.add_argument("--no-cache", action="store_true", help="disable caching")
    e.set_defaults(func=cmd_extract)

    d = sub.add_parser("redact", parents=[common], help="mask PII before sharing a document",
                       description="Mask emails, API keys, IBANs, SSNs, phone and card numbers. Card candidates are Luhn-checked.",
                       epilog="example:\n  sift redact --in notes.txt --out notes.clean.txt",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    d.add_argument("--in", dest="infile", default=None, help="read this file instead of stdin")
    d.add_argument("--out", default=None, help="write here instead of stdout")
    d.add_argument("--json", action="store_true", help="report the counts too")
    d.set_defaults(func=cmd_redact)

    st = sub.add_parser("state", parents=[common], help="compile the effective state across documents",
                        description="Resolve conflicting, time-stamped documents into the effective value per field, with a causal chain and verified quotes.",
                        epilog="example:\n  SUBQ_KEY=... sift state --fields \"SLA penalty cap\" --as-of 2026-01-01",
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    st.add_argument("--fields", required=True, help="comma-separated field names")
    st.add_argument("--as-of", default=None, metavar="YYYY-MM-DD", help="effective date (default: today)")
    st.add_argument("--dir", default=DEFAULT_CORPUS, help=f"corpus directory (default: {DEFAULT_CORPUS})")
    st.add_argument("--model", default=ask_mod.DEFAULT_MODEL, help=f"model id (default: {ask_mod.DEFAULT_MODEL})")
    st.add_argument("--json", action="store_true", help="print the raw state graph")
    st.add_argument("--cache-dir", default=None, help="cache directory (default: $SIFT_CACHE_DIR or ~/.cache/sift)")
    st.add_argument("--cache-ttl", type=int, default=None, metavar="SECONDS", help="cache lifetime (default: 24h)")
    st.add_argument("--no-cache", action="store_true", help="disable caching")
    st.set_defaults(func=cmd_state)

    pv = sub.add_parser("prove", parents=[common], help="prove extracted values with executable invariants",
                        description="The model writes deterministic checks; they are executed, and failures drive a repair loop until the math proves out or the data is declared inconsistent.",
                        epilog="example:\n  SUBQ_KEY=... sift prove --values '{\"subtotal\": 100, \"tax\": 7.5, \"total\": 107.5}'",
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    pv.add_argument("--values", required=True, help="JSON object of extracted values")
    pv.add_argument("--dir", default=None, help="corpus directory used as source snippets")
    pv.add_argument("--model", default=ask_mod.DEFAULT_MODEL, help=f"model id (default: {ask_mod.DEFAULT_MODEL})")
    pv.add_argument("--json", action="store_true", help="print the raw outcomes with every attempted expression")
    pv.add_argument("--cache-dir", default=None, help="cache directory (default: $SIFT_CACHE_DIR or ~/.cache/sift)")
    pv.add_argument("--cache-ttl", type=int, default=None, metavar="SECONDS", help="cache lifetime (default: 24h)")
    pv.add_argument("--no-cache", action="store_true", help="disable caching")
    pv.set_defaults(func=cmd_prove)

    au = sub.add_parser("audit", parents=[common], help="find what is missing from a document packet",
                        description="Structural completeness (skipped pages, referenced-but-absent exhibits) plus a semantic audit where every finding quotes the sentence that creates the expectation.",
                        epilog="example:\n  SUBQ_KEY=... sift audit --dir packet/",
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    au.add_argument("--dir", default=DEFAULT_CORPUS, help=f"packet directory (default: {DEFAULT_CORPUS})")
    au.add_argument("--model", default=ask_mod.DEFAULT_MODEL, help=f"model id (default: {ask_mod.DEFAULT_MODEL})")
    au.add_argument("--json", action="store_true", help="print gaps and findings as JSON")
    au.add_argument("--cache-dir", default=None, help="cache directory (default: $SIFT_CACHE_DIR or ~/.cache/sift)")
    au.add_argument("--cache-ttl", type=int, default=None, metavar="SECONDS", help="cache lifetime (default: 24h)")
    au.add_argument("--no-cache", action="store_true", help="disable caching")
    au.set_defaults(func=cmd_audit)

    ed = sub.add_parser("edit", parents=[common], help="edit a docx/xlsx natively, preserving structure",
                        description="Word changes are written as tracked changes; Excel updates only input cells and leaves formulas intact, printing a pre-flight diff of every dependent formula.",
                        epilog="examples:\n  sift edit --file msa.docx --find Net-30 --replace Net-60\n  sift edit --file model.xlsx --set 'Invoice!A1=20'",
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    ed.add_argument("--file", required=True, help="path to a .docx or .xlsx")
    ed.add_argument("--find", default=None, help="docx: text to replace")
    ed.add_argument("--replace", default=None, help="docx: replacement text")
    ed.add_argument("--set", action="append", default=None, metavar="SHEET!CELL=VALUE", help="xlsx: cell to set (repeatable)")
    ed.add_argument("--out", default=None, help="output path (default: <name>-edited.<ext>)")
    ed.set_defaults(func=cmd_edit)

    w = sub.add_parser("telegram", parents=[common], help="poll Telegram and answer messages",
                       description="Long-poll the Telegram Bot API and answer text, document and image messages with verified citations.",
                       epilog="example:\n  SIFT_TG_TOKEN=... SUBQ_KEY=... sift telegram",
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    w.add_argument("--dir", default=DEFAULT_CORPUS, help=f"corpus directory (default: {DEFAULT_CORPUS})")
    w.add_argument("--once", action="store_true", help="process pending updates once and exit")
    w.add_argument("--cache-dir", default=None, help="cache directory (default: $SIFT_CACHE_DIR or ~/.cache/sift)")
    w.add_argument("--cache-ttl", type=int, default=None, metavar="SECONDS", help="cache lifetime (default: 24h)")
    w.add_argument("--no-cache", action="store_true", help="disable caching")
    w.set_defaults(func=cmd_telegram)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    ui = Ui(quiet=args.quiet, verbose=args.verbose, color=False if args.no_color else None)
    try:
        return args.func(args, ui)
    except CliError as e:
        ui.err(e.message)
        if e.hint:
            print(f"  → {e.hint}", file=sys.stderr)
        return e.code
    except KeyboardInterrupt:
        print(file=sys.stderr)
        ui.err("interrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())
